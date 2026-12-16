"""HTTP client logic for the Mollusk Geocoder API.

Pure Python: no QGIS import here, so this module is unit tested without QGIS. The HTTP call itself is a
*transport*, a function that the plugin implements with QgsBlockingNetworkRequest and the tests with fakes:

    transport(method, url, headers, body) -> Response

It raises TransportError when no HTTP answer came back (DNS, TLS, timeout) and Cancelled when the user cancelled.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

DEFAULT_BASE_URL = "https://geocoder.mollusk.io"

# Codes of a whole-call error that will not get better by waiting: stop the run and tell the user.
FATAL_CODES = {
    "missing_key",
    "invalid_key",
    "expired_key",
    "key_revoked",
    "quota_exceeded",
    "free_network_exhausted",
    "payment_required",
}


@dataclass
class Response:
    status: int
    headers: Dict[str, str]  # names in lower case
    body: bytes

    def header(self, name: str) -> Optional[str]:
        return self.headers.get(name.lower())


Transport = Callable[[str, str, Dict[str, str], Optional[bytes]], Response]


class TransportError(Exception):
    """No HTTP answer (network down, DNS, TLS, timeout)."""


class Cancelled(Exception):
    """The user cancelled."""


class ApiError(Exception):
    """An HTTP error answer of the API (or of the load balancer in front of it)."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        request_id: str = "",
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(f"{message} (HTTP {status}, {code}" + (f", request {request_id})" if request_id else ")"))
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.retry_after = retry_after

    @property
    def fatal(self) -> bool:
        return self.code in FATAL_CODES or self.status in (401, 402, 403)


def parse_retry_after(value: Optional[str], now: Optional[float] = None) -> Optional[float]:
    """Retry-After in seconds. The API sends whole seconds; an HTTP date is also read."""
    if value is None or not str(value).strip():
        return None
    value = str(value).strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError, IndexError):
        return None
    return max(0.0, when - (time.time() if now is None else now))


def _int_or_none(value: Optional[str]) -> Optional[int]:
    try:
        return int(str(value).strip()) if value is not None else None
    except ValueError:
        return None


@dataclass
class RateInfo:
    """The X-RateLimit-* and X-Quota-* headers of an answer."""

    rate_limit: Optional[int] = None  # calls a second; a bulk call spends one per item
    quota_limit: Optional[int] = None
    quota_remaining: Optional[int] = None
    quota_reset: Optional[str] = None

    @classmethod
    def from_response(cls, r: Response) -> RateInfo:
        return cls(
            rate_limit=_int_or_none(r.header("X-RateLimit-Limit")),
            quota_limit=_int_or_none(r.header("X-Quota-Limit")),
            quota_remaining=_int_or_none(r.header("X-Quota-Remaining")),
            quota_reset=r.header("X-Quota-Reset"),
        )


def error_from_response(r: Response, now: Optional[float] = None) -> ApiError:
    code, message, request_id = "", "", r.header("X-Request-Id") or ""
    try:
        err = json.loads(r.body.decode("utf-8")).get("error") or {}
        code = str(err.get("code") or "")
        message = str(err.get("message") or "")
        request_id = str(err.get("request_id") or request_id)
    except (ValueError, AttributeError, UnicodeDecodeError):
        pass  # a 502/504 of the load balancer is not JSON
    if not code:
        code = {
            400: "bad_request",
            401: "invalid_key",
            402: "quota_exceeded",
            403: "key_revoked",
            404: "not_found",
            413: "request_too_large",
            429: "rate_limited",
            503: "not_ready",
        }.get(r.status, "internal" if r.status >= 500 else "http_error")
    if not message:
        message = f"HTTP {r.status}"
    return ApiError(r.status, code, message, request_id, parse_retry_after(r.header("Retry-After"), now))


def is_test_key(api_key: str) -> bool:
    return (api_key or "").startswith("mgk_test_")


class Client:
    """A small client of the Mollusk Geocoder API over an injected transport.

    Retries: 429 waits Retry-After (up to max_429_retries times); 5xx, 502/504 of the load balancer and a
    network error are retried once after a short wait, as the API documentation asks.
    """

    def __init__(
        self,
        api_key: str,
        transport: Transport,
        base_url: str = DEFAULT_BASE_URL,
        user_agent: str = "mollusk-qgis",
        sleep: Optional[Callable[[float], None]] = None,
        clock: Optional[Callable[[], float]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        max_429_retries: int = 20,
        max_retry_after: float = 600.0,
        server_error_wait: float = 2.0,
    ) -> None:
        if not api_key:
            raise ValueError("No API key. Set one in Mollusk Geocoder settings.")
        self.api_key = api_key.strip()
        self.transport = transport
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        self.is_cancelled = is_cancelled or (lambda: False)
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self.max_429_retries = max_429_retries
        self.max_retry_after = max_retry_after
        self.server_error_wait = server_error_wait
        self.last_rate: RateInfo = RateInfo()
        self.attribution: List[str] = []
        self.data_version: str = ""

    # -- plumbing ---------------------------------------------------------------------------------------

    def sleep(self, seconds: float) -> None:
        """Sleep in steps of at most a quarter second, so that a cancel is seen quickly."""
        end = self._clock() + seconds
        while True:
            if self.is_cancelled():
                raise Cancelled()
            left = end - self._clock()
            if left <= 0:
                return
            self._sleep(min(0.25, left))

    def request(self, method: str, path: str, payload: Any = None) -> Tuple[Dict[str, Any], RateInfo]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }
        body = None
        if payload is not None:
            body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        url = self.base_url + path
        tries_429 = 0
        server_retry_done = False
        while True:
            if self.is_cancelled():
                raise Cancelled()
            try:
                r = self.transport(method, url, headers, body)
            except TransportError:
                if server_retry_done:
                    raise
                server_retry_done = True
                self.sleep(self.server_error_wait)
                continue
            rate = RateInfo.from_response(r)
            if rate.rate_limit is not None:
                self.last_rate = rate
            if 200 <= r.status < 300:
                try:
                    data = json.loads(r.body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as e:
                    raise ApiError(r.status, "internal", f"The answer was not JSON: {e}") from None
                if isinstance(data, dict):
                    if data.get("attribution"):
                        self.attribution = list(data["attribution"])
                    if data.get("data_version"):
                        self.data_version = str(data["data_version"])
                return data, rate
            err = error_from_response(r)
            if r.status == 429:
                tries_429 += 1
                wait = err.retry_after if err.retry_after is not None else 1.0
                if tries_429 > self.max_429_retries or wait > self.max_retry_after:
                    raise err
                self.sleep(wait)
                continue
            if r.status >= 500 and not server_retry_done:
                server_retry_done = True
                wait = err.retry_after if err.retry_after is not None else self.server_error_wait
                if wait > self.max_retry_after:
                    raise err
                self.sleep(wait)
                continue
            raise err

    # -- operations -------------------------------------------------------------------------------------

    def geocode(self, query: Mapping[str, Any]) -> Dict[str, Any]:
        """One address (POST /v1/geocode). Returns the answer object (the result)."""
        data, _ = self.request("POST", "/v1/geocode", dict(query))
        return data.get("result") or {}

    def reverse(self, lat: float, lon: float, inside_parcel: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"lat": lat, "lon": lon}
        if inside_parcel:
            payload["inside_parcel"] = True
        data, _ = self.request("POST", "/v1/reverse", payload)
        return data.get("result") or {}

    def geocode_bulk(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        data, _ = self.request("POST", "/v1/geocode/bulk", {"addresses": items})
        return list(data.get("results") or [])

    def reverse_bulk(self, points: List[Dict[str, Any]], inside_parcel: bool = False) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {"points": points}
        if inside_parcel:
            payload["inside_parcel"] = True
        data, _ = self.request("POST", "/v1/reverse/bulk", payload)
        return list(data.get("results") or [])

    def usage(self) -> Dict[str, Any]:
        """GET /v1/usage: not counted and not rate limited."""
        data, _ = self.request("GET", "/v1/usage")
        return data


@dataclass
class UsageCheck:
    """What the run is expected to cost, logged before it starts."""

    records: int
    test_key: bool
    remaining: Optional[int] = None
    plan: str = ""
    messages: List[str] = field(default_factory=list)

    @property
    def enough(self) -> bool:
        return self.test_key or self.remaining is None or self.remaining >= self.records


def estimate(records: int, api_key: str, usage: Optional[Mapping[str, Any]]) -> UsageCheck:
    """Build the credit estimate. records: the items that will be sent (rows with something to look up)."""
    test = is_test_key(api_key)
    check = UsageCheck(records=records, test_key=test)
    if usage:
        rem = usage.get("records_remaining")
        check.remaining = int(rem) if isinstance(rem, (int, float)) else None
        check.plan = str(usage.get("plan") or "")
    check.messages.append(
        f"Estimate: up to {records:,} records will be used, one for each row sent "
        "(every answer counts, NO_MATCH too; refused items and errors do not)."
    )
    if test:
        check.messages.append("This is a test key (mgk_test_...): it answers from sample data and is never counted.")
    elif check.remaining is not None:
        check.messages.append(
            f"Records left this month on plan {check.plan or '?'}: {check.remaining:,}"
            + ("." if check.enough else " - NOT enough for this run.")
        )
    else:
        check.messages.append("Records left this month: unknown (the usage call failed).")
    return check
