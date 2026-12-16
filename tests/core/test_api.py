import pytest

from mollusk_geocoder.core.api import (
    ApiError,
    Cancelled,
    Client,
    RateInfo,
    Response,
    TransportError,
    error_from_response,
    estimate,
    parse_retry_after,
)
from tests.fakes import FakeApi, FakeClock, error_body, json_response


def make_client(api, clock, **kw):
    return Client("mgk_live_abc", api, base_url="https://example.test", sleep=clock.sleep, clock=clock, **kw)


def test_auth_header_and_json_body():
    clock = FakeClock()
    api = FakeApi(clock=clock)
    c = make_client(api, clock)
    res = c.geocode({"address": "10 Main St, Springfield, ZZ 00001"})
    assert res["code"] == "OK"
    call = api.calls[0]
    assert call["method"] == "POST" and call["path"] == "/v1/geocode"
    assert call["headers"]["Authorization"] == "Bearer mgk_live_abc"
    assert call["headers"]["Content-Type"] == "application/json"
    assert "mollusk-qgis" in call["headers"]["User-Agent"]
    assert "mgk_live_abc" not in str(call["path"])  # never in the URL
    assert c.last_rate.rate_limit == 10
    assert c.last_rate.quota_remaining == 199000
    assert c.attribution == ["Public parcel, building footprint and address data"]
    assert c.data_version == "2026m12d"


def test_empty_key_refused():
    with pytest.raises(ValueError):
        Client("", lambda *a: None)


def test_429_waits_retry_after_then_succeeds():
    clock = FakeClock()
    n = {"k": 0}

    def handler(method, path, payload):
        n["k"] += 1
        if n["k"] <= 2:
            return json_response(429, error_body("rate_limited"), {"Retry-After": "3", "X-RateLimit-Limit": "10"})
        return None

    c = make_client(FakeApi(clock=clock, handler=handler), clock)
    assert c.geocode({"address": "x"})["code"] == "OK"
    assert clock.total_slept == pytest.approx(6.0)


def test_429_gives_up_after_max_retries():
    clock = FakeClock()
    api = FakeApi(clock=clock, handler=lambda *a: json_response(429, error_body("rate_limited"), {"Retry-After": "1"}))
    c = make_client(api, clock, max_429_retries=3)
    with pytest.raises(ApiError) as ei:
        c.geocode({"address": "x"})
    assert ei.value.status == 429 and ei.value.code == "rate_limited"
    assert len(api.calls) == 4


def test_5xx_retried_once_then_raises():
    clock = FakeClock()
    api = FakeApi(clock=clock, handler=lambda *a: json_response(500, error_body("internal")))
    c = make_client(api, clock)
    with pytest.raises(ApiError) as ei:
        c.geocode({"address": "x"})
    assert ei.value.code == "internal"
    assert len(api.calls) == 2


def test_503_not_ready_waits_retry_after():
    clock = FakeClock()
    n = {"k": 0}

    def handler(method, path, payload):
        n["k"] += 1
        return json_response(503, error_body("not_ready"), {"Retry-After": "60"}) if n["k"] == 1 else None

    c = make_client(FakeApi(clock=clock, handler=handler), clock)
    assert c.geocode({"address": "x"})["code"] == "OK"
    assert clock.total_slept == pytest.approx(60.0)


def test_502_from_load_balancer_not_json():
    clock = FakeClock()
    n = {"k": 0}

    def handler(method, path, payload):
        n["k"] += 1
        if n["k"] == 1:
            return Response(502, {}, b"<html>Bad Gateway</html>")
        return None

    c = make_client(FakeApi(clock=clock, handler=handler), clock)
    assert c.geocode({"address": "x"})["code"] == "OK"


def test_network_error_retried_once():
    clock = FakeClock()
    n = {"k": 0}
    api = FakeApi(clock=clock)

    def flaky(method, url, headers, body):
        n["k"] += 1
        if n["k"] == 1:
            raise TransportError("timeout")
        return api(method, url, headers, body)

    c = make_client(flaky, clock)
    assert c.geocode({"address": "x"})["code"] == "OK"

    def down(*a):
        raise TransportError("down")

    with pytest.raises(TransportError):
        make_client(down, clock).geocode({"address": "x"})


@pytest.mark.parametrize("status,code", [(401, "invalid_key"), (402, "quota_exceeded"), (403, "key_revoked")])
def test_fatal_errors_not_retried(status, code):
    clock = FakeClock()
    api = FakeApi(clock=clock, handler=lambda *a: json_response(status, error_body(code)))
    with pytest.raises(ApiError) as ei:
        make_client(api, clock).geocode({"address": "x"})
    assert ei.value.fatal and ei.value.code == code
    assert len(api.calls) == 1


def test_400_not_retried_not_fatal():
    clock = FakeClock()
    api = FakeApi(clock=clock, handler=lambda *a: json_response(400, error_body("bad_request", "nope")))
    with pytest.raises(ApiError) as ei:
        make_client(api, clock).geocode({"address": "x"})
    assert not ei.value.fatal and "nope" in str(ei.value)
    assert len(api.calls) == 1


def test_cancel_during_wait():
    clock = FakeClock()
    cancelled = {"v": False}

    def sleep(s):
        clock.sleep(s)
        cancelled["v"] = True

    api = FakeApi(clock=clock, handler=lambda *a: json_response(429, error_body("rate_limited"), {"Retry-After": "30"}))
    c = Client("mgk_live_x", api, sleep=sleep, clock=clock, is_cancelled=lambda: cancelled["v"])
    with pytest.raises(Cancelled):
        c.geocode({"address": "x"})
    assert clock.total_slept <= 0.25  # sees the cancel within one step


def test_parse_retry_after():
    assert parse_retry_after("5") == 5.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("garbage") is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:10 GMT", now=1445412480.0) == pytest.approx(10.0)


def test_error_from_response_defaults():
    e = error_from_response(Response(429, {"retry-after": "2"}, b""))
    assert e.code == "rate_limited" and e.retry_after == 2.0
    e = error_from_response(Response(504, {}, b"gateway"))
    assert e.code == "internal"


def test_rate_info_from_headers():
    r = Response(
        200, {"x-ratelimit-limit": "50", "x-quota-remaining": "7", "x-quota-reset": "2027-01-01T00:00:00Z"}, b""
    )
    info = RateInfo.from_response(r)
    assert (info.rate_limit, info.quota_remaining, info.quota_reset) == (50, 7, "2027-01-01T00:00:00Z")


def test_estimate_messages():
    e = estimate(500, "mgk_live_x", {"plan": "free", "records_remaining": 1000})
    assert e.enough and "500" in e.messages[0] and "1,000" in e.messages[1]
    e = estimate(5000, "mgk_live_x", {"plan": "free", "records_remaining": 1000})
    assert not e.enough and "NOT enough" in e.messages[1]
    e = estimate(5000, "mgk_test_x", {"plan": "free", "records_remaining": 0})
    assert e.enough and "never counted" in e.messages[1]
    e = estimate(10, "mgk_live_x", None)
    assert e.enough and "unknown" in e.messages[1]
