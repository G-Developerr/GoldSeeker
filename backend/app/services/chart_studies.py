# ruff: noqa: E501
"""Fibonacci levels and volume by price, from the candles the chart already shows.

Reading aids, asked for by the owner. No study here has shown that either predicts a price, so neither enters a
score, a signal or a limit, and the page says so.
"""

from __future__ import annotations

from typing import Any

from app.providers.binance import Candle

LOOKBACK = 120  # candles
RATIOS = (0.236, 0.382, 0.5, 0.618, 0.786)
MIN_CANDLES = 30
MIN_SWING = 0.05  # a range under 5 % has no levels worth drawing
BINS = 24
VALUE_AREA = 0.70  # of the volume, around the busiest price


def fibonacci(candles: list[Candle]) -> dict[str, Any] | None:
    """Retracements of the largest swing in view: from its start to its end, whichever way it went."""
    c = candles[-LOOKBACK:]
    if len(c) < MIN_CANDLES:
        return None
    hi = max(range(len(c)), key=lambda i: c[i].high)
    lo = min(range(len(c)), key=lambda i: c[i].low)
    high, low = c[hi].high, c[lo].low
    if hi == lo or high / low - 1 < MIN_SWING:
        return None
    up = lo < hi
    # How much of the move was given back: down from the top after a rise, up from the bottom after a fall.
    levels = [
        {"ratio": r, "price": high - (high - low) * r if up else low + (high - low) * r} for r in RATIOS
    ]
    return {
        "direction": "up" if up else "down", "high": high, "low": low, "levels": levels,
        "high_at": int(c[hi].open_time.timestamp()), "low_at": int(c[lo].open_time.timestamp()),
    }  # fmt: skip


def volume_profile(candles: list[Candle]) -> dict[str, Any] | None:
    """Where the trading happened. A candle does not say at which of its prices, so its volume is spread evenly
    between its low and its high: an estimate, and shown as one."""
    c = candles[-LOOKBACK:]
    if len(c) < MIN_CANDLES:
        return None
    low, high = min(x.low for x in c), max(x.high for x in c)
    total = sum(x.quote_volume for x in c)
    if high <= low or total <= 0:
        return None
    step = (high - low) / BINS
    bins = [0.0] * BINS
    for x in c:
        a, b = (x.low - low) / step, (x.high - low) / step
        first, last = min(int(a), BINS - 1), min(int(b), BINS - 1)
        if b - a < 1e-9 or first == last:
            bins[first] += x.quote_volume
            continue
        for i in range(first, last + 1):
            bins[i] += x.quote_volume * max(0.0, min(b, i + 1) - max(a, i)) / (b - a)
    top = max(range(BINS), key=lambda i: bins[i])
    # The value area grows from the busiest price towards the busier neighbour, until it holds 70 % of the volume.
    start = end = top
    held = bins[top]
    while held < VALUE_AREA * sum(bins):
        below = bins[start - 1] if start > 0 else -1.0
        above = bins[end + 1] if end < BINS - 1 else -1.0
        if above >= below:
            end += 1
            held += bins[end]
        else:
            start -= 1
            held += bins[start]
    return {
        "bins": [
            {"from": low + i * step, "to": low + (i + 1) * step, "share_pct": round(100 * v / total, 2),
             "in_value_area": start <= i <= end}
            for i, v in enumerate(bins)
        ],
        "busiest": low + (top + 0.5) * step, "area_low": low + start * step, "area_high": low + (end + 1) * step,
        "candles": len(c),
    }  # fmt: skip


def scaled(study: Any, rate: float) -> Any:
    """The same study in euro: every price times the chart's own rate."""
    prices = {"price", "high", "low", "from", "to", "busiest", "area_low", "area_high"}
    if isinstance(study, dict):
        return {k: _r(v * rate) if k in prices and isinstance(v, float) else scaled(v, rate) for k, v in study.items()}
    return [scaled(v, rate) for v in study] if isinstance(study, list) else study


def _r(v: float) -> float:
    return round(v, 10 if abs(v) < 1 else 4)
