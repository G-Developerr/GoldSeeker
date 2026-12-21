"""Deterministic technical assessment of one asset (agent D's numeric core).

Produces a transparent 0-100 technical score made of named components, red flags,
and research reference levels (support, resistance, invalidation). These levels
are reference points for a human, not orders.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from app.providers.binance import Candle
from app.services import indicators as ind

MIN_DAILY_CANDLES = 120


@dataclass
class TechnicalAssessment:
    sufficient_data: bool
    candles_daily: int
    price: float | None = None
    rsi_14: float | None = None
    macd: float | None = None
    macd_hist: float | None = None
    ema_20: float | None = None
    ema_50: float | None = None
    ema_100: float | None = None
    ema_200: float | None = None
    bb_position: float | None = None  # 0 = lower band, 1 = upper band
    atr_pct: float | None = None
    volatility_annual_pct: float | None = None
    max_drawdown_90d_pct: float | None = None
    change_7d_pct: float | None = None
    change_30d_pct: float | None = None
    change_90d_pct: float | None = None
    volume_trend: float | None = None  # last 7d avg quote volume / previous 30d avg
    trend_4h_up: bool | None = None
    support: float | None = None
    resistance: float | None = None
    invalidation: float | None = None
    score: int = 0
    components: dict[str, int] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 8 if abs(v) < 1 else 4)
        return d


def _between(x: float | None, lo: float, hi: float) -> bool:
    return x is not None and lo <= x <= hi


def analyse(daily: list[Candle], h4: list[Candle] | None = None) -> TechnicalAssessment:
    n = len(daily)
    if n < MIN_DAILY_CANDLES:
        return TechnicalAssessment(
            sufficient_data=False,
            candles_daily=n,
            notes=[f"Only {n} daily candles; need {MIN_DAILY_CANDLES}."],
        )

    closes = [c.close for c in daily]
    highs = [c.high for c in daily]
    lows = [c.low for c in daily]
    qvol = [c.quote_volume for c in daily]
    price = closes[-1]

    a = TechnicalAssessment(sufficient_data=True, candles_daily=n, price=price)
    a.rsi_14 = ind.last(ind.rsi(closes))
    line, _, hist = ind.macd(closes)
    a.macd, a.macd_hist = ind.last(line), ind.last(hist)
    a.ema_20, a.ema_50 = ind.last(ind.ema(closes, 20)), ind.last(ind.ema(closes, 50))
    a.ema_100 = ind.last(ind.ema(closes, 100))
    a.ema_200 = ind.last(ind.ema(closes, 200)) if n >= 200 else None
    lo, _, up = ind.bollinger(closes)
    if lo[-1] is not None and up[-1] is not None and up[-1] > lo[-1]:
        a.bb_position = (price - lo[-1]) / (up[-1] - lo[-1])
    atr = ind.last(ind.atr(highs, lows, closes))
    a.atr_pct = atr / price * 100 if atr else None
    a.volatility_annual_pct = ind.volatility_pct(closes[-90:])
    a.max_drawdown_90d_pct = ind.max_drawdown_pct(closes[-90:])
    a.change_7d_pct = ind.pct_change(closes, 7)
    a.change_30d_pct = ind.pct_change(closes, 30)
    a.change_90d_pct = ind.pct_change(closes, 90)
    # Completed days only: today's candle is still filling up and would read low.
    last7, prev30 = qvol[-8:-1], qvol[-38:-8]
    if len(prev30) == 30 and sum(prev30) > 0:
        a.volume_trend = (sum(last7) / 7) / (sum(prev30) / 30)

    if h4 and len(h4) >= 60:
        c4 = [c.close for c in h4]
        e20, e50 = ind.last(ind.ema(c4, 20)), ind.last(ind.ema(c4, 50))
        a.trend_4h_up = e20 is not None and e50 is not None and e20 > e50

    levels = ind.swing_levels(highs[-180:], lows[-180:])
    below = [lv for lv in levels if lv < price]
    above = [lv for lv in levels if lv > price]
    a.support = max(below) if below else None
    a.resistance = min(above) if above else None
    if atr:
        base = a.support if a.support and (price - a.support) / price < 0.15 else price
        a.invalidation = max(base - atr, price * 0.5)

    # ---- score components (max 100) ----
    comp: dict[str, int] = {}
    t = 0
    t += 8 if a.ema_50 and price > a.ema_50 else 0
    t += 7 if a.ema_20 and a.ema_50 and a.ema_20 > a.ema_50 else 0
    t += 5 if a.ema_50 and a.ema_100 and a.ema_50 > a.ema_100 else 0
    if a.ema_200 is not None:
        t += 10 if price > a.ema_200 else 0
    else:
        t = round(t * 30 / 20)
        a.notes.append("EMA200 unavailable (<200 days of history); trend score rescaled.")
    comp["trend"] = t

    m = 0
    if _between(a.rsi_14, 45, 65):
        m += 12
    elif _between(a.rsi_14, 65, 72) or _between(a.rsi_14, 38, 45):
        m += 6
    m += 8 if a.macd_hist is not None and a.macd_hist > 0 else 0
    m += 5 if a.macd is not None and a.macd > 0 else 0
    comp["momentum"] = m

    s = 0
    if a.support and 0 <= (price - a.support) / price <= 0.08:
        s += 10
    if a.ema_20 and price <= a.ema_20 * 1.08:
        s += 5
    s += 5 if a.trend_4h_up else 0
    comp["structure"] = s

    r = 0
    if a.volatility_annual_pct is not None:
        r += 10 if a.volatility_annual_pct < 80 else 5 if a.volatility_annual_pct < 120 else 0
    r += 8 if a.max_drawdown_90d_pct is not None and a.max_drawdown_90d_pct < 30 else 0
    r += 7 if a.atr_pct is not None and a.atr_pct < 6 else 0
    comp["risk"] = r

    a.components = comp
    a.score = max(0, min(100, sum(comp.values())))

    # ---- red flags ----
    if a.rsi_14 is not None and a.rsi_14 > 75:
        a.flags.append("overbought")
    if (a.change_7d_pct or 0) > 40 or (daily[-1].close / daily[-2].close - 1) * 100 > 25:
        a.flags.append("pump")
    if a.ema_50 and price > a.ema_50 * 1.25:
        a.flags.append("overextended")
    if a.ema_200 and price < a.ema_200 and a.ema_50 and a.ema_50 < a.ema_200:
        a.flags.append("downtrend")
    if a.volatility_annual_pct and a.volatility_annual_pct > 150:
        a.flags.append("extreme_volatility")
    return a


def technical_status(a: TechnicalAssessment) -> str:
    """Phase-2 classification from technicals only.

    STRONG RESEARCH CANDIDATE and POTENTIAL OPPORTUNITY need the multi-factor
    scoring of Phase 4 (fundamentals, on-chain, risk, validator), so they are
    never assigned here.
    """
    if not a.sufficient_data:
        return "INSUFFICIENT DATA"
    if {"pump", "overextended", "extreme_volatility"} & set(a.flags):
        return "HIGH RISK"
    if "downtrend" in a.flags or a.score < 45:
        return "AVOID"
    if a.score >= 65 and "overbought" not in a.flags:
        return "WAIT FOR CONFIRMATION"
    return "HOLD / MONITOR"
