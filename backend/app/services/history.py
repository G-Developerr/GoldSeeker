# ruff: noqa: E501
"""Historical candles for Phase 6 (signal outcomes, paper trading, backtests).

Source: Binance public market data (free, no key). A `CandleSource` returns the candles that open
inside [start, end), oldest first; tests pass a fake. Prices are in the pair's quote currency;
`to_eur` converts USD-stablecoin pairs with Binance's own EURUSDT candles (EUR per USDT = 1/close).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from app.providers.base import ProviderError
from app.providers.binance import Binance, Candle

INTERVALS = {"15m": timedelta(minutes=15), "1h": timedelta(hours=1), "4h": timedelta(hours=4), "1d": timedelta(days=1)}
PAGE = 1000
MAX_PAGES = 6
EURUSDT = "EURUSDT"
USD_QUOTES = ("USDT", "USDC", "FDUSD")


class CandleSource(Protocol):
    def __call__(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Candle]: ...


def binance_source(binance: Binance) -> CandleSource:
    """Paginated Binance candles (up to MAX_PAGES x 1000) with a per-instance cache."""
    cache: dict[tuple[str, str, datetime, datetime], list[Candle]] = {}

    def fetch(pair: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        key = (pair, interval, start, end)
        if key in cache:
            return cache[key]
        step = INTERVALS[interval]
        out: list[Candle] = []
        cur = start
        for _ in range(MAX_PAGES):
            if cur >= end:
                break
            page = binance.klines(pair, interval, PAGE, start=cur, end=end)
            page = [c for c in page if cur <= c.open_time < end]
            if not page:
                break
            out.extend(page)
            cur = page[-1].open_time + step
            # A short page is not the end of the history: unusable candles are dropped from it.
            if cur > datetime.now(UTC):
                break
        cache[key] = out
        return out

    return fetch


def quote_of(pair: str) -> str | None:
    for q in ("EUR", *USD_QUOTES):
        if pair.endswith(q) and len(pair) > len(q):
            return q
    return None


def ceil_to(dt: datetime, interval: str) -> datetime:
    """First interval boundary at or after `dt` (UTC; Binance candles open on these)."""
    step = INTERVALS[interval]
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    n = -(-(dt.astimezone(UTC) - epoch) // step)
    return epoch + n * step


def closed_in(candles: list[Candle], interval: str, start: datetime, end: datetime) -> list[Candle]:
    """Candles that open at/after `start` and close at/before `end`, oldest first, no duplicates."""
    step = INTERVALS[interval]
    seen: set[datetime] = set()
    out = []
    for c in sorted(candles, key=lambda c: c.open_time):
        if c.open_time in seen or c.open_time < start or c.open_time + step > end:
            continue
        seen.add(c.open_time)
        out.append(c)
    return out


def expected_count(interval: str, start: datetime, end: datetime) -> int:
    return max(0, int((end - start) // INTERVALS[interval]))


def safe(fetch: Callable[[], list[Candle]]) -> list[Candle] | None:
    try:
        return fetch()
    except ProviderError:
        return None
