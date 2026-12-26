"""Common machinery for external data providers.

Every adapter:
- stamps what it returns with the retrieval time (UTC);
- respects a per-provider request rate (client-side throttle) and HTTP 429 Retry-After;
- retries transient failures (timeouts, 5xx, 429) with exponential backoff;
- validates payload shape and raises ProviderDataError instead of returning junk;
- reports success/failure so the dashboard can show outages and data freshness.

External payloads are untrusted data. Nothing from them is ever executed or used
as an instruction for the AI agents.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from app.core.db import utcnow
from app.core.device import on_phone

log = logging.getLogger("goldseeker.providers")


class ProviderError(Exception):
    """Base class; message is safe to show in the dashboard."""


class ProviderUnavailable(ProviderError):
    """Network failure, timeout, 5xx or rate limit after all retries."""


class ProviderRefused(ProviderUnavailable):
    """It answered that this request is wrong (4xx), for example a pair that was removed."""


class ProviderDataError(ProviderError):
    """The provider answered but the payload is not what we expect."""


@dataclass(frozen=True)
class Fetched:
    data: Any
    retrieved_at: datetime
    provider: str
    url: str


StatusCallback = Callable[[str, bool, str | None, float], None]


# ---- somebody is waiting -----------------------------------------------------------------------
# The research cycle can afford to wait for a source and try four times. A person looking at a page cannot:
# there, one more try comes at once, and a source that did not answer a moment ago is not asked again.

OUTAGE_SECONDS = 15.0
HURRY_TIMEOUT = httpx.Timeout(8.0, connect=4.0)
HURRY_WAIT_MAX = 3.0
# A phone does one thing at a time: its pages wait for whatever a source holds up. So a slow one is not
# asked twice there. What the app asks by itself every minute waits less, and leaves a silent source alone
# for longer.
PHONE_AGAIN_WITHIN = 1.0
GLANCE_TIMEOUT = httpx.Timeout(4.0)
GLANCE_OUTAGE_SECONDS = 120.0
_hurry: ContextVar[bool] = ContextVar("somebody_is_waiting", default=False)
_glance: ContextVar[bool] = ContextVar("nobody_asked_for_it", default=False)
_silent_until: dict[tuple[str, str], float] = {}


def hurry(on: bool = True) -> None:
    """For the rest of this request (or of this thread's work)."""
    _hurry.set(on)


@contextmanager
def in_a_hurry(glance: bool = False) -> Iterator[None]:
    before, was = _hurry.set(True), _glance.set(glance)
    try:
        yield
    finally:
        _glance.reset(was)
        _hurry.reset(before)


def _silent(source: tuple[str, str]) -> bool:
    until = _silent_until.get(source)
    more = GLANCE_OUTAGE_SECONDS - OUTAGE_SECONDS if _glance.get() else 0
    return until is not None and time.monotonic() < until + more


_copies: ContextVar[list[datetime] | None] = ContextVar("copies_that_were_read", default=None)


def _read_at(resp: httpx.Response) -> datetime:
    """Now. On the phone some sources come from a copy (phone/mirror.py): then, when that was made."""
    at = resp.headers.get("x-goldseeker-read-at") if on_phone() else None
    if not at:
        return utcnow()
    made = datetime.fromisoformat(at)
    if (read := _copies.get()) is not None:
        read.append(made)
    return made


@contextmanager
def time_of_reading() -> Iterator[Callable[[datetime], datetime]]:
    """What is read inside belongs to the time given later, or to the time of the oldest copy among it."""
    read: list[datetime] = []
    before = _copies.set(read)
    try:
        yield lambda now: min([now, *read])
    finally:
        _copies.reset(before)


class Throttle:
    """Minimum interval between requests (thread-safe)."""

    def __init__(self, per_second: float) -> None:
        self.interval = 1.0 / per_second if per_second > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            time.sleep(delay)


class HttpProvider:
    key: str = "base"
    base_url: str = ""
    requests_per_second: float = 5.0
    max_retries: int = 3
    # Wait after a rate-limit answer without Retry-After: base * 2**attempt seconds (max 60).
    rate_limit_backoff_s: float = 2.0
    timeout_s: float = 15.0
    # Follow a "moved" answer, only within the same host (GitHub, when a repository is renamed).
    follow_moves: bool = False
    user_agent = "GoldSeeker/0.10 (self-hosted research tool)"

    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        on_status: StatusCallback | None = None,
        sleep: Callable[[float], None] = time.sleep,
        base_url: str | None = None,
        requests_per_second: float | None = None,
    ) -> None:
        self.base_url = base_url or self.base_url
        if requests_per_second is not None:
            self.requests_per_second = requests_per_second
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_s,
            transport=transport,
            headers={"User-Agent": self.user_agent, **self.extra_headers()},
            follow_redirects=False,
        )
        self._throttle = Throttle(self.requests_per_second)
        self._on_status = on_status
        self._sleep = sleep
        self.heeds_outages = transport is None  # a stand-in used by a test has no outages of its own

    def extra_headers(self) -> dict[str, str]:
        return {}

    def close(self) -> None:
        self._client.close()

    def _report(self, ok: bool, error: str | None, started: float) -> None:
        if not self._on_status:
            return
        try:
            self._on_status(self.key, ok, error, (time.monotonic() - started) * 1000)
        except Exception:  # noqa: BLE001 - health bookkeeping must never break data fetching
            log.warning("Could not record status for %s", self.key, exc_info=True)

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Fetched:
        started = time.monotonic()
        resp = self._get_ok(path, params, started)
        try:
            data = resp.json()
        except ValueError:
            self._report(False, "invalid JSON", started)
            raise ProviderDataError(f"{self.key}: invalid JSON") from None
        self._report(True, None, started)
        return Fetched(data, _read_at(resp), self.key, str(resp.request.url))

    def post_json(self, path: str, body: dict[str, Any]) -> Fetched:
        """A question sent as a JSON body (JSON-RPC). It is retried, so it must change nothing there."""
        started = time.monotonic()
        resp = self._get_ok(path, None, started, body)
        try:
            data = resp.json()
        except ValueError:
            self._report(False, "invalid JSON", started)
            raise ProviderDataError(f"{self.key}: invalid JSON") from None
        self._report(True, None, started)
        return Fetched(data, _read_at(resp), self.key, str(resp.request.url))

    def get_bytes(
        self, path: str, params: dict[str, Any] | None = None, max_bytes: int = 5_000_000
    ) -> Fetched:
        """Raw body (e.g. an RSS feed). Bodies larger than max_bytes are refused, not truncated."""
        started = time.monotonic()
        resp = self._get_ok(path, params, started)
        if len(resp.content) > max_bytes:
            self._report(False, "response too large", started)
            raise ProviderDataError(f"{self.key}: response larger than {max_bytes} bytes")
        self._report(True, None, started)
        return Fetched(resp.content, _read_at(resp), self.key, str(resp.request.url))

    def _get_ok(
        self, path: str, params: dict[str, Any] | None, started: float, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        """GET (POST with a body), throttled and retried; returns only a 200 response, otherwise raises."""
        last_error = "unknown error"
        waiting, me = _hurry.get(), (self.key, self.base_url)
        if waiting and self.heeds_outages and _silent(me):
            raise ProviderUnavailable(f"{self.key}: did not answer a moment ago")
        retries = min(self.max_retries, 1) if waiting else self.max_retries
        quick = GLANCE_TIMEOUT if _glance.get() else HURRY_TIMEOUT
        timeout = quick if waiting else httpx.Timeout(self.timeout_s)
        moves = 3 if self.follow_moves else 0
        for attempt in range(retries + 1):
            rate_limited = False
            self._throttle.wait()
            try:
                if body is None:
                    resp = self._client.get(path, params=params, timeout=timeout)
                else:
                    resp = self._client.post(path, json=body, timeout=timeout)
                while moves and (to := resp.next_request) is not None:
                    here = resp.request.url
                    if (to.url.scheme, to.url.host, to.url.port) != (here.scheme, here.host, here.port):
                        break
                    moves -= 1
                    resp = self._client.get(to.url, timeout=timeout)
            except httpx.HTTPError as exc:
                last_error = f"network error: {type(exc).__name__}"
            else:
                if resp.status_code == 200:
                    _silent_until.pop(me, None)
                    return resp
                if resp.status_code in (429, 418) or resp.status_code >= 500:
                    last_error = f"HTTP {resp.status_code}"
                    rate_limited = resp.status_code in (429, 418)
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit() and attempt < retries:
                        if waiting and float(retry_after) > HURRY_WAIT_MAX:
                            break
                        self._sleep(min(float(retry_after), 60.0))
                        continue
                else:
                    # 4xx other than rate limits: our request is wrong; retrying won't help.
                    msg = f"{self.key}: HTTP {resp.status_code}"
                    self._report(False, msg, started)
                    raise ProviderRefused(msg)
            if attempt < retries:
                if waiting and on_phone() and time.monotonic() - started > PHONE_AGAIN_WITHIN:
                    break
                if waiting:
                    self._sleep(1.0 if rate_limited else 0.3)
                elif rate_limited:
                    self._sleep(min(self.rate_limit_backoff_s * 2**attempt, 60.0))
                else:
                    self._sleep(min(2**attempt, 10))
        if self.heeds_outages:
            _silent_until[me] = time.monotonic() + OUTAGE_SECONDS
        msg = f"{self.key}: {last_error} after {attempt + 1} attempts"
        self._report(False, msg, started)
        raise ProviderUnavailable(msg)


def require(cond: bool, provider: str, what: str) -> None:
    if not cond:
        raise ProviderDataError(f"{provider}: unexpected payload ({what})")


def to_float(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None
