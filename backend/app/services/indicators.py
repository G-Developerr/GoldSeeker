"""Technical indicators as pure functions over lists of floats (oldest first).

Each function returns a list aligned with the input; positions without enough
history are None. Formulas follow the standard definitions (Wilder smoothing for
RSI and ATR). Covered by tests against published reference values.
"""

from __future__ import annotations

from collections.abc import Sequence
from math import sqrt

Series = list[float | None]


def sma(values: Sequence[float], period: int) -> Series:
    out: Series = [None] * len(values)
    if period <= 0:
        raise ValueError("period must be > 0")
    run = 0.0
    for i, v in enumerate(values):
        run += v
        if i >= period:
            run -= values[i - period]
        if i >= period - 1:
            out[i] = run / period
    return out


def ema(values: Sequence[float], period: int) -> Series:
    """EMA seeded with the SMA of the first `period` values."""
    out: Series = [None] * len(values)
    if len(values) < period:
        return out
    k = 2 / (period + 1)
    prev = sum(values[:period]) / period
    out[period - 1] = prev
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(closes: Sequence[float], period: int = 14) -> Series:
    out: Series = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    avg_g, avg_l = gains / period, losses / period

    def value(g: float, loss: float) -> float:
        if loss == 0:
            return 100.0 if g > 0 else 50.0
        return 100 - 100 / (1 + g / loss)

    out[period] = value(avg_g, avg_l)
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0)) / period
        out[i] = value(avg_g, avg_l)
    return out


def macd(
    closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[Series, Series, Series]:
    ef, es = ema(closes, fast), ema(closes, slow)
    line: Series = [(f - s) if f is not None and s is not None else None for f, s in zip(ef, es, strict=True)]
    start = next((i for i, v in enumerate(line) if v is not None), None)
    sig: Series = [None] * len(closes)
    if start is not None:
        compact = [v for v in line[start:] if v is not None]
        for j, v in enumerate(ema(compact, signal)):
            sig[start + j] = v
    hist: Series = [
        (m - s) if m is not None and s is not None else None for m, s in zip(line, sig, strict=True)
    ]
    return line, sig, hist


def bollinger(closes: Sequence[float], period: int = 20, k: float = 2.0) -> tuple[Series, Series, Series]:
    mid = sma(closes, period)
    upper: Series = [None] * len(closes)
    lower: Series = [None] * len(closes)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1 : i + 1]
        m = mid[i]
        assert m is not None
        sd = sqrt(sum((x - m) ** 2 for x in window) / period)
        upper[i], lower[i] = m + k * sd, m - k * sd
    return lower, mid, upper


def atr(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], period: int = 14) -> Series:
    n = len(closes)
    out: Series = [None] * n
    if n <= period:
        return out
    tr = [highs[0] - lows[0]] + [
        max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        for i in range(1, n)
    ]
    prev = sum(tr[1 : period + 1]) / period
    out[period] = prev
    for i in range(period + 1, n):
        prev = (prev * (period - 1) + tr[i]) / period
        out[i] = prev
    return out


def max_drawdown_pct(closes: Sequence[float]) -> float:
    """Largest peak-to-trough fall, in percent (positive number)."""
    peak, mdd = float("-inf"), 0.0
    for c in closes:
        peak = max(peak, c)
        if peak > 0:
            mdd = max(mdd, (peak - c) / peak * 100)
    return mdd


def volatility_pct(closes: Sequence[float], periods_per_year: int = 365) -> float | None:
    """Annualised standard deviation of simple returns, in percent."""
    if len(closes) < 3:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 2:
        return None
    m = sum(rets) / len(rets)
    sd = sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
    return sd * sqrt(periods_per_year) * 100


def swing_levels(
    highs: Sequence[float], lows: Sequence[float], window: int = 3, tolerance_pct: float = 1.5
) -> list[float]:
    """Support/resistance candidates: swing highs/lows clustered within `tolerance_pct`.

    Returns cluster prices sorted ascending, each confirmed by at least two touches.
    """
    pivots: list[float] = []
    for i in range(window, len(highs) - window):
        if highs[i] == max(highs[i - window : i + window + 1]):
            pivots.append(highs[i])
        if lows[i] == min(lows[i - window : i + window + 1]):
            pivots.append(lows[i])
    pivots.sort()
    clusters: list[list[float]] = []
    for p in pivots:
        if clusters and abs(p - clusters[-1][-1]) / clusters[-1][-1] * 100 <= tolerance_pct:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    return [sum(c) / len(c) for c in clusters if len(c) >= 2]


def pct_change(values: Sequence[float], lookback: int) -> float | None:
    if len(values) <= lookback or values[-1 - lookback] <= 0:
        return None
    return (values[-1] / values[-1 - lookback] - 1) * 100


def last(series: Series) -> float | None:
    return series[-1] if series else None
