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
from typing import Any

from app.providers.binance import Binance, Candle
from app.services import chart_studies as studies
from app.services.indicators import ema

# Candles per request, at most 1000: what the ranges of the chart show, and enough before it for the EMA200.
# In weeks that is all the exchange has (Binance opened in August 2017).
INTERVALS = {"4h": 800, "1d": 700, "1w": 1000}
CACHE_TTL_S = 300.0
_cache: dict[tuple[str, str], tuple[float, list[Candle]]] = {}
_lock = threading.Lock()


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def fetch_candles(binance: Binance, pair: str, interval: str) -> list[Candle]:
    key = (pair, interval)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_S:
            return hit[1]
    candles = binance.klines(pair, interval=interval, limit=INTERVALS[interval])
    with _lock:
        _cache[key] = (now, candles)
    return candles


def _r(v: float | None) -> float | None:
    if v is None:
        return None
    return round(v, 8 if abs(v) < 1 else 4)


def build_chart(candles: list[Candle], rate: float) -> dict[str, Any]:
    """Candles and EMAs in euro, timestamps in UTC seconds (the chart shows Athens time)."""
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
        "fibonacci": studies.scaled(studies.fibonacci(candles), rate),
        "volume_profile": studies.scaled(studies.volume_profile(candles), rate),
    }
