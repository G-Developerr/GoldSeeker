"""Price charts for one asset: Binance public candles shown in euro.

Candles come in the pair's quote currency (usually USDT). They are converted to euro with the
FX rate the research cycle measured (`eur_per_quote`), the same rate used for the support,
resistance and invalidation levels, so the lines and the candles line up. Older candles use
today's rate too: the chart says so instead of pretending to hold historical EUR prices.

Free, keyless data only (Rule #1). Results are cached in memory for a few minutes so that
opening the page repeatedly does not hammer the provider.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from app.providers.binance import Binance, Candle
from app.services import chart_studies as studies
from app.services.indicators import ema


@dataclass(frozen=True)
class Range:
    """One chart: how far back it goes, and the candles that can be told apart over that time."""

    span: timedelta | None  # None: from the first price there is
    interval: str
    fresh_s: float = 300.0  # how long the same answer serves

    @property
    def limit(self) -> int:
        """Candles to ask for: what is shown, and enough before it for the EMA200 (at most 1000)."""
        return 1000 if self.span is None else self.span // STEP[self.interval] + 220


STEP = {
    "5m": timedelta(minutes=5), "15m": timedelta(minutes=15), "1h": timedelta(hours=1),
    "4h": timedelta(hours=4), "1d": timedelta(days=1), "1w": timedelta(weeks=1),
}  # fmt: skip
RANGES = {
    "4h": Range(timedelta(hours=4), "5m", 50),
    "1d": Range(timedelta(days=1), "15m", 50),
    "1w": Range(timedelta(days=7), "1h"),
    "1m": Range(timedelta(days=30), "4h"),
    "3m": Range(timedelta(days=91), "1d"),
    "6m": Range(timedelta(days=182), "1d"),
    "1y": Range(timedelta(days=365), "1d"),
    "all": Range(None, "1w"),  # all the exchange has: it opened in August 2017
}
SMALL_SWING = 0.01  # within a day or a few hours, a smaller move is still the one to measure
_cache: dict[tuple[str, str], tuple[float, list[Candle]]] = {}
_lock = threading.Lock()


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def fetch_candles(binance: Binance, pair: str, name: str) -> list[Candle]:
    r = RANGES[name]
    key = (pair, name)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < r.fresh_s:
            return hit[1]
    candles = binance.klines(pair, interval=r.interval, limit=r.limit)
    with _lock:
        _cache[key] = (now, candles)
    return candles


def _r(v: float | None) -> float | None:
    if v is None:
        return None
    return float(f"{v:.8g}")  # digits, not decimals: some coins cost 0.000003 €


def shown(candles: list[Candle], span: timedelta | None) -> list[Candle]:
    """Those of the range itself, without the earlier ones that only the averages need."""
    if span is None or not candles:
        return candles
    since = candles[-1].open_time - span
    return [c for c in candles if c.open_time > since]


def _summary(part: list[Candle], rate: float, whole: bool) -> dict[str, Any] | None:
    """What the price did in the range: from the first opening to the newest price."""
    if not part:
        return None
    first, last = part[0], part[-1]
    return {
        "change_pct": round((last.close / first.open - 1) * 100, 2) if first.open > 0 else None,
        "low": _r(min(c.low for c in part) * rate), "high": _r(max(c.high for c in part) * rate),
        "from": int(first.open_time.timestamp()), "whole": whole,
    }  # fmt: skip


def build_chart(candles: list[Candle], rate: float, name: str) -> dict[str, Any]:
    """Candles and EMAs in euro, timestamps in UTC seconds (the chart shows Athens time)."""
    r = RANGES[name]
    part = shown(candles, r.span)
    # Younger than the range: it starts at the coin's first price, and the page says so.
    whole = r.span is not None and len(candles) > len(part)
    swing = SMALL_SWING if r.interval in ("5m", "15m") else studies.MIN_SWING
    closes = [c.close for c in candles]
    emas = {p: ema(closes, p) for p in (20, 50, 200)}
    out = []
    for i, c in enumerate(candles):
        out.append(
            {
                "t": int(c.open_time.timestamp()),
                "o": _r(c.open * rate),
                "h": _r(c.high * rate),
                "l": _r(c.low * rate),
                "c": _r(c.close * rate),
                "v": round(c.quote_volume * rate, 2),
                **{f"ema{p}": _r(s[i] * rate) if s[i] is not None else None for p, s in emas.items()},
            }
        )
    return {
        "candles": out,
        "summary": _summary(part, rate, whole),
        "fibonacci": studies.scaled(studies.fibonacci(part, swing), rate),
        "volume_profile": studies.scaled(studies.volume_profile(part), rate),
    }
