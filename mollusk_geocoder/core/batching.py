"""Batching rows through the bulk endpoints at the key's rate. Pure Python, unit tested without QGIS.

The API's rules (openapi.yaml, POST /v1/geocode/bulk):
- at most 1,000 items and 1 MB a call;
- the rate counts items: a call of n items spends n of the key's calls a second (X-RateLimit-Limit);
- a call larger than two seconds of the rate makes the key wait (429 with Retry-After) until it is paid back;
- an item with error not_answered or internal was not counted: send it again;
- an item with error bad_request is the caller's and is not counted.

So a call holds at most 2 x rate items (and 1,000), and the Pacer keeps the average at the rate.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Generic, Iterable, Iterator, List, Optional, Tuple, TypeVar

from .api import ApiError, Client

MAX_ITEMS = 1000
MAX_BODY_BYTES = 900_000  # the API's cap is 1 MB; keep a margin for the envelope
DEFAULT_RATE = 10  # the free plan's rate (GET /v1/plans); used until the first answer gives X-RateLimit-Limit
RESEND_CODES = {"not_answered", "internal"}

T = TypeVar("T")  # the caller's context of a row (a QGIS feature, in the plugin)


def chunk_size_for_rate(rate: Optional[int]) -> int:
    """Items in one bulk call: two seconds of the rate, at most 1,000."""
    r = rate if rate and rate > 0 else DEFAULT_RATE
    return max(1, min(MAX_ITEMS, 2 * r))


class Pacer:
    """A token bucket of the key's rate: it holds two seconds of calls and refills at the rate."""

    def __init__(
        self,
        rate: Optional[int] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._clock = clock or time.monotonic
        self.rate = rate if rate and rate > 0 else DEFAULT_RATE
        self.tokens = float(2 * self.rate)
        self._t = self._clock()

    @property
    def capacity(self) -> float:
        return float(2 * self.rate)

    def set_rate(self, rate: Optional[int]) -> None:
        if rate and rate > 0 and rate != self.rate:
            self._refill()
            self.rate = rate
            self.tokens = min(self.tokens, self.capacity)

    def _refill(self) -> None:
        now = self._clock()
        self.tokens = min(self.capacity, self.tokens + (now - self._t) * self.rate)
        self._t = now

    def wait_time(self, n: int) -> float:
        """Seconds to wait before a call of n items."""
        self._refill()
        need = min(float(n), self.capacity)
        return 0.0 if self.tokens >= need else (need - self.tokens) / self.rate

    def spend(self, n: int) -> None:
        self._refill()
        self.tokens -= n  # may go below zero for a call larger than the bucket

    def empty(self) -> None:
        """After a 429: the server says we are over; start from nothing."""
        self._refill()
        self.tokens = min(self.tokens, 0.0)


@dataclass
class Outcome(Generic[T]):
    """One row's result. answer is the API's answer object (its fields), or None with error set."""

    context: T
    answer: Optional[Dict[str, Any]] = None
    error: str = ""  # bad_request, not_answered, internal, empty_input, not_sent, ...
    message: str = ""

    @property
    def counted(self) -> bool:
        return self.answer is not None


@dataclass
class RunStats:
    rows: int = 0
    sent: int = 0
    answered: int = 0
    errors: int = 0
    empty: int = 0
    calls: int = 0
    resent: int = 0


class BulkRunner(Generic[T]):
    """Sends rows through a bulk endpoint in calls sized to the key's rate and yields one Outcome per row,
    in input order.

    kind: "geocode" or "reverse". rows: (payload or None, context); a None payload (nothing to look up) is
    not sent and comes back with error "empty_input".
    """

    def __init__(
        self,
        client: Client,
        kind: str,
        inside_parcel: bool = False,
        clock: Optional[Callable[[], float]] = None,
        on_call: Optional[Callable[[int, float], None]] = None,
    ) -> None:
        if kind not in ("geocode", "reverse"):
            raise ValueError(kind)
        self.client = client
        self.kind = kind
        self.inside_parcel = inside_parcel
        self.pacer = Pacer(client.last_rate.rate_limit, clock=clock)
        self.stats = RunStats()
        self.on_call = on_call  # (items, waited seconds), for logging

    @property
    def chunk_size(self) -> int:
        return chunk_size_for_rate(self.pacer.rate)

    def run(self, rows: Iterable[Tuple[Optional[Dict[str, Any]], T]]) -> Iterator[Outcome[T]]:
        pending: List[Tuple[Optional[Dict[str, Any]], T]] = []
        n_items = 0
        n_bytes = 0
        for payload, ctx in rows:
            self.stats.rows += 1
            if payload is not None:
                size = len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 16
                if n_items and (n_items + 1 > self.chunk_size or n_bytes + size > MAX_BODY_BYTES):
                    yield from self._flush(pending)
                    pending, n_items, n_bytes = [], 0, 0
                n_items += 1
                n_bytes += size
            pending.append((payload, ctx))
            if payload is None and n_items == 0:
                # nothing waiting to be sent: hand back the empty row at once
                yield from self._flush(pending)
                pending = []
        if pending:
            yield from self._flush(pending)

    # -- internals ----------------------------------------------------------------------------------------

    def _call(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        wait = self.pacer.wait_time(len(items))
        if wait > 0:
            self.client.sleep(wait)
        self.pacer.spend(len(items))
        try:
            results = (
                self.client.geocode_bulk(items)
                if self.kind == "geocode"
                else self.client.reverse_bulk(items, self.inside_parcel)
            )
        except ApiError as e:
            if e.status == 429:
                self.pacer.empty()
            raise
        finally:
            self.stats.calls += 1
            self.pacer.set_rate(self.client.last_rate.rate_limit)
        if self.on_call:
            self.on_call(len(items), wait)
        return results

    def _send(self, items: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
        """Sends the items (each has id = its position) and returns results by position, resending once the
        items the API asks to send again."""
        by_pos: Dict[int, Dict[str, Any]] = {}
        todo = items
        for attempt in range(2):
            results = self._call(todo)
            again: List[Dict[str, Any]] = []
            for k, res in enumerate(results):
                pos = _pos_of(res, todo, k)
                if pos is None:
                    continue
                err = res.get("error")
                if err and err.get("code") in RESEND_CODES and attempt == 0:
                    again.append(next(it for it in todo if it["id"] == str(pos)))
                    continue
                by_pos[pos] = res
            if not again:
                break
            self.stats.resent += len(again)
            todo = again
        return by_pos

    def _flush(self, pending: List[Tuple[Optional[Dict[str, Any]], T]]) -> Iterator[Outcome[T]]:
        items = []
        for pos, (payload, _ctx) in enumerate(pending):
            if payload is not None:
                item = dict(payload)
                item["id"] = str(pos)
                items.append(item)
        by_pos = self._send(items) if items else {}
        self.stats.sent += len(items)
        for pos, (payload, ctx) in enumerate(pending):
            if payload is None:
                self.stats.empty += 1
                yield Outcome(ctx, error="empty_input", message="Nothing to look up in this row.")
                continue
            res = by_pos.get(pos)
            if res is None:
                self.stats.errors += 1
                yield Outcome(ctx, error="not_answered", message="No result came back for this row.")
            elif res.get("error"):
                self.stats.errors += 1
                yield Outcome(
                    ctx, error=str(res["error"].get("code") or "error"), message=str(res["error"].get("message") or "")
                )
            else:
                self.stats.answered += 1
                answer = {k: v for k, v in res.items() if k not in ("index", "id")}
                yield Outcome(ctx, answer=answer)


def _pos_of(res: Dict[str, Any], sent: List[Dict[str, Any]], k: int) -> Optional[int]:
    """The row position of a result: from the id we sent, else from index into the call."""
    rid = res.get("id")
    if rid is not None:
        try:
            return int(rid)
        except (TypeError, ValueError):
            pass
    idx = res.get("index", k)
    if isinstance(idx, int) and 0 <= idx < len(sent):
        return int(sent[idx]["id"])
    return None
