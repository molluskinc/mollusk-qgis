"""Fake transport and clock for the pure-Python tests."""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from mollusk_geocoder.core.api import Response


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: List[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.now += s

    @property
    def total_slept(self) -> float:
        return sum(self.slept)


def json_response(status: int, body: Any, headers: Optional[Dict[str, str]] = None) -> Response:
    h = {k.lower(): str(v) for k, v in (headers or {}).items()}
    return Response(status=status, headers=h, body=json.dumps(body).encode("utf-8"))


def error_body(code: str, message: str = "msg") -> Dict[str, Any]:
    return {"error": {"code": code, "message": message, "request_id": "req1"}}


def answer_ok(lat: float = 30.0, lon: float = -97.0, **kw: Any) -> Dict[str, Any]:
    a = {
        "code": "OK",
        "accuracy": "rooftop",
        "lat": lat,
        "lon": lon,
        "confidence": 0.95,
        "county_fips": "99001",
        # The H3 cell of (30, -97); a stand-in for other points (only its form matters here).
        "h3": "8f489e464c15925",
        "address": {
            "house_number": "10",
            "street": "Main St",
            "city": "Springfield",
            "state": "ZZ",
            "zip": "00001",
            "formatted": "10 Main St, Springfield, ZZ 00001",
        },
        "corrections": [],
    }
    a.update(kw)
    return a


class FakeApi:
    """A transport that answers like the API. handler(method, path, payload) -> Response, or the default."""

    def __init__(
        self,
        rate: int = 10,
        clock: Optional[FakeClock] = None,
        handler: Optional[Callable[[str, str, Any], Optional[Response]]] = None,
    ) -> None:
        self.rate = rate
        self.clock = clock
        self.handler = handler
        self.calls: List[Dict[str, Any]] = []

    def headers(self) -> Dict[str, str]:
        return {
            "X-RateLimit-Limit": str(self.rate),
            "X-Quota-Limit": "200000",
            "X-Quota-Remaining": "199000",
            "X-Request-Id": "r",
        }

    def __call__(self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes]) -> Response:
        path = url.split("://", 1)[-1].split("/", 1)[-1]
        path = "/" + path
        payload = json.loads(body.decode("utf-8")) if body else None
        self.calls.append(
            {
                "method": method,
                "path": path,
                "payload": payload,
                "headers": dict(headers),
                "t": self.clock() if self.clock else None,
            }
        )
        if self.handler:
            r = self.handler(method, path, payload)
            if r is not None:
                return r
        return self.default(method, path, payload)

    def default(self, method: str, path: str, payload: Any) -> Response:
        meta = {
            "request_id": "r",
            "data_version": "2026m12d",
            "code_version": "0.1.0",
            "attribution": ["Public parcel, building footprint and address data"],
        }
        if path == "/v1/usage":
            return json_response(
                200,
                {
                    "plan": "free",
                    "records_used": 1000,
                    "records_limit": 200000,
                    "records_remaining": 199000,
                    "resets": "2027-01-01T00:00:00Z",
                },
            )
        if path == "/v1/geocode":
            return json_response(200, dict(meta, result=answer_ok()), self.headers())
        if path == "/v1/geocode/bulk":
            res = [
                dict(answer_ok(lat=30 + i / 1000.0), index=i, id=it.get("id"))
                for i, it in enumerate(payload["addresses"])
            ]
            return json_response(200, dict(meta, results=res), self.headers())
        if path == "/v1/reverse/bulk":
            res = [
                dict(
                    answer_ok(lat=p["lat"], lon=p["lon"], accuracy="nearest_address", distance_m=3.5),
                    index=i,
                    id=p.get("id"),
                )
                for i, p in enumerate(payload["points"])
            ]
            return json_response(200, dict(meta, results=res), self.headers())
        return json_response(404, error_body("not_found"))
