import pytest

from mollusk_geocoder.core.api import ApiError, Cancelled, Client
from mollusk_geocoder.core.batching import (
    MAX_BODY_BYTES,
    BulkRunner,
    Pacer,
    chunk_size_for_rate,
)
from tests.fakes import FakeApi, FakeClock, error_body, json_response


def setup(rate=10, handler=None):
    clock = FakeClock()
    api = FakeApi(rate=rate, clock=clock, handler=handler)
    client = Client("mgk_live_x", api, sleep=clock.sleep, clock=clock)
    return clock, api, client


def rows(n, empty_every=0):
    for i in range(n):
        if empty_every and i % empty_every == 0:
            yield None, i
        else:
            yield {"address": f"{i} Main St, Springfield, ZZ"}, i


def bulk_calls(api):
    return [c for c in api.calls if c["path"].endswith("/bulk")]


def test_chunk_size_for_rate():
    assert chunk_size_for_rate(None) == 20
    assert chunk_size_for_rate(10) == 20
    assert chunk_size_for_rate(100) == 200
    assert chunk_size_for_rate(5000) == 1000
    assert chunk_size_for_rate(0) == 20


def test_pacer_token_bucket():
    clock = FakeClock()
    p = Pacer(10, clock=clock)
    assert p.wait_time(20) == 0  # a full bucket holds two seconds
    p.spend(20)
    assert p.wait_time(20) == pytest.approx(2.0)
    clock.now += 1.0
    assert p.wait_time(20) == pytest.approx(1.0)
    p.set_rate(100)
    assert p.capacity == 200


def test_order_ids_and_all_rows_returned():
    clock, api, client = setup(rate=10)
    out = list(BulkRunner(client, "geocode", clock=clock).run(rows(55)))
    assert [o.context for o in out] == list(range(55))
    assert all(o.answer and o.answer["code"] == "OK" for o in out)
    assert "index" not in out[0].answer and "id" not in out[0].answer
    sizes = [len(c["payload"]["addresses"]) for c in bulk_calls(api)]
    assert sizes == [20, 20, 15]
    ids = [it["id"] for it in bulk_calls(api)[0]["payload"]["addresses"]]
    assert ids == [str(i) for i in range(20)]


def test_chunks_grow_to_the_keys_rate_and_pace():
    clock, api, client = setup(rate=100)
    runner = BulkRunner(client, "geocode", clock=clock)
    list(runner.run(rows(1000)))
    sizes = [len(c["payload"]["addresses"]) for c in bulk_calls(api)]
    # starts at the free plan's 2 x 10, then two seconds of the key's 100/s
    assert sizes[0] == 20 and set(sizes[1:-1]) == {200}
    assert sum(sizes) == 1000
    # never faster than the rate on average (one bucket of burst allowed)
    times = [c["t"] for c in bulk_calls(api)]
    elapsed = times[-1] - times[0]
    assert elapsed >= (1000 - 200 - sizes[-1]) / 100 - 0.01
    assert runner.stats.sent == 1000 and runner.stats.answered == 1000


def test_never_more_than_1000_items():
    clock, api, client = setup(rate=10000)
    client.last_rate.rate_limit = 10000
    list(BulkRunner(client, "geocode", clock=clock).run(rows(2500)))
    assert max(len(c["payload"]["addresses"]) for c in bulk_calls(api)) == 1000


def test_body_size_limit_splits_calls():
    clock, api, client = setup(rate=1000)
    client.last_rate.rate_limit = 1000
    big = "x" * 5000
    rs = (({"address": big + str(i)}, i) for i in range(400))
    list(BulkRunner(client, "geocode", clock=clock).run(rs))
    for c in bulk_calls(api):
        assert len(str(c["payload"]).encode()) < MAX_BODY_BYTES + 50_000
    assert len(bulk_calls(api)) >= 3


def test_empty_rows_not_sent_and_kept_in_order():
    clock, api, client = setup()
    out = list(BulkRunner(client, "geocode", clock=clock).run(rows(30, empty_every=3)))
    assert [o.context for o in out] == list(range(30))
    empties = [o for o in out if o.error == "empty_input"]
    assert len(empties) == 10 and all(not o.counted for o in empties)
    assert sum(len(c["payload"]["addresses"]) for c in bulk_calls(api)) == 20


def test_all_empty_sends_nothing():
    clock, api, client = setup()
    out = list(BulkRunner(client, "geocode", clock=clock).run([(None, 1), (None, 2)]))
    assert [o.error for o in out] == ["empty_input", "empty_input"]
    assert api.calls == []


def test_not_answered_items_resent_once():
    state = {"n": 0}

    def handler(method, path, payload):
        if not path.endswith("/bulk"):
            return None
        state["n"] += 1
        items = payload["addresses"]
        res = []
        for i, it in enumerate(items):
            if state["n"] == 1 and i % 2 == 0:
                res.append({"index": i, "id": it["id"], "error": {"code": "not_answered", "message": "late"}})
            elif it["id"] == "4":
                res.append({"index": i, "id": it["id"], "error": {"code": "internal", "message": "x"}})
            else:
                res.append({"index": i, "id": it["id"], "code": "NO_MATCH", "confidence": 0})
        return json_response(
            200,
            {"request_id": "r", "results": res, "data_version": "d", "code_version": "c", "attribution": ["a"]},
            {"X-RateLimit-Limit": "10"},
        )

    clock, api, client = setup(handler=handler)
    runner = BulkRunner(client, "geocode", clock=clock)
    out = list(runner.run(rows(6)))
    assert [o.context for o in out] == list(range(6))
    assert len(bulk_calls(api)) == 2
    assert [it["id"] for it in bulk_calls(api)[1]["payload"]["addresses"]] == ["0", "2", "4"]
    assert out[4].error == "internal"  # failed twice: reported, not counted
    assert all(o.answer["code"] == "NO_MATCH" for i, o in enumerate(out) if i != 4)
    assert runner.stats.resent == 3


def test_bad_request_item_reported():
    def handler(method, path, payload):
        if not path.endswith("/bulk"):
            return None
        res = [{"index": 0, "id": "0", "error": {"code": "bad_request", "message": "Send either address or street"}}]
        return json_response(
            200, {"request_id": "r", "results": res, "data_version": "d", "code_version": "c", "attribution": ["a"]}
        )

    clock, api, client = setup(handler=handler)
    out = list(BulkRunner(client, "geocode", clock=clock).run([({"street": "1 A St"}, "row")]))
    assert out[0].error == "bad_request" and "address or street" in out[0].message


def test_429_on_bulk_waits_and_retries():
    state = {"n": 0}

    def handler(method, path, payload):
        state["n"] += 1
        if state["n"] == 2:
            return json_response(429, error_body("rate_limited"), {"Retry-After": "4", "X-RateLimit-Limit": "10"})
        return None

    clock, api, client = setup(handler=handler)
    out = list(BulkRunner(client, "geocode", clock=clock).run(rows(40)))
    assert len(out) == 40 and all(o.answer for o in out)
    assert clock.total_slept >= 2.0 + 4.0  # the pacing wait, then Retry-After


def test_quota_exceeded_stops_with_error_after_first_chunk():
    state = {"n": 0}

    def handler(method, path, payload):
        state["n"] += 1
        if state["n"] == 2:
            return json_response(402, error_body("quota_exceeded", "The month's records are used"))
        return None

    clock, api, client = setup(handler=handler)
    got = []
    with pytest.raises(ApiError) as ei:
        for o in BulkRunner(client, "geocode", clock=clock).run(rows(60)):
            got.append(o)
    assert ei.value.code == "quota_exceeded" and ei.value.fatal
    assert len(got) == 20  # the first call's rows were handed back before the stop


def test_cancel_between_chunks():
    clock, api, client = setup()
    flag = {"v": False}
    client.is_cancelled = lambda: flag["v"]
    got = []
    with pytest.raises(Cancelled):
        for o in BulkRunner(client, "geocode", clock=clock).run(rows(100)):
            got.append(o)
            if len(got) == 20:
                flag["v"] = True
    assert len(got) == 20 and len(bulk_calls(api)) == 1


def test_reverse_bulk_with_inside_parcel():
    clock, api, client = setup()
    pts = [({"lat": 30.0 + i / 100, "lon": -97.0}, i) for i in range(5)]
    out = list(BulkRunner(client, "reverse", inside_parcel=True, clock=clock).run(pts))
    call = bulk_calls(api)[0]
    assert call["path"] == "/v1/reverse/bulk" and call["payload"]["inside_parcel"] is True
    assert out[0].answer["accuracy"] == "nearest_address" and out[0].answer["distance_m"] == 3.5


def test_results_matched_by_id_even_if_reordered():
    def handler(method, path, payload):
        if not path.endswith("/bulk"):
            return None
        items = payload["addresses"]
        res = [
            {"index": i, "id": it["id"], "code": "OK", "confidence": 1, "lat": float(it["id"]), "lon": 0.0}
            for i, it in enumerate(items)
        ][::-1]
        return json_response(
            200, {"request_id": "r", "results": res, "data_version": "d", "code_version": "c", "attribution": ["a"]}
        )

    clock, api, client = setup(handler=handler)
    out = list(BulkRunner(client, "geocode", clock=clock).run(rows(5)))
    assert [o.answer["lat"] for o in out] == [0.0, 1.0, 2.0, 3.0, 4.0]


def test_unknown_kind():
    clock, api, client = setup()
    with pytest.raises(ValueError):
        BulkRunner(client, "forward")
