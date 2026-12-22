# ruff: noqa: E501
"""The app's trading rule, in one place (used by research, backtest and paper trading).

Adopted in 0.9.0 after a pre-registered study (docs/SIGNAL_STUDY.md):

- entry: status WAIT FOR CONFIRMATION, score >= 65, and Bitcoin's last daily close above its EMA200;
- stop: the engine's invalidation level, then a trailing stop 3 x ATR(14) under the highest high
  since the entry. It only ever moves up, once a day, after the daily close;
- exit: the stop, or the next open after Bitcoin closes below its EMA200, or 120 days.

"Unknown" Bitcoin data is never treated as a good market: no new entries. It is not a reason to
sell either: only a known close below the EMA200 is.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.providers.binance import Candle
from app.services import indicators as ind

TRAIL_ATR = 3.0
REGIME_EMA = 200
WINDOW = 365  # candles the engine sees, live and in backtests

LIVE_RULE: dict[str, Any] = {"min_score": 65, "max_hold": 120, "use_target": False, "trail_atr": TRAIL_ATR, "btc_regime": True}
PREVIOUS_RULE: dict[str, Any] = {"min_score": 65, "max_hold": 30, "use_target": True, "trail_atr": None, "btc_regime": False}


def btc_trend(closes: list[float]) -> dict[str, Any]:
    """Bitcoin against its EMA200, from completed daily closes. state: above | below | unknown."""
    ema = ind.last(ind.ema(closes[-WINDOW:], REGIME_EMA)) if closes else None
    if ema is None:
        return {"state": "unknown", "close": None, "ema_200": None, "gap_pct": None}
    close = closes[-1]
    return {
        "state": "above" if close > ema else "below",
        "close": round(close, 2),
        "ema_200": round(ema, 2),
        "gap_pct": round((close / ema - 1) * 100, 2),
    }


def regime_by_day(btc: list[Candle]) -> dict[date, bool]:
    """Day -> did Bitcoin close above its EMA200. Days without enough history are left out (unknown)."""
    closes = [c.close for c in btc]
    out: dict[date, bool] = {}
    for i in range(REGIME_EMA - 1, len(btc)):
        state = btc_trend(closes[max(0, i + 1 - WINDOW) : i + 1])["state"]
        if state != "unknown":
            out[btc[i].open_time.astimezone(UTC).date()] = state == "above"
    return out


def regime_exit(btc: list[Candle], entry: datetime) -> datetime | None:
    """When the rule leaves the market: the open after the first Bitcoin close below its EMA200
    that comes after `entry`. None while Bitcoin holds (or is unknown)."""
    for day, up in sorted(regime_by_day(btc).items()):
        close_at = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)
        if not up and close_at > entry:
            return close_at
    return None


def trail_schedule(daily: list[Candle], entry: datetime, entry_price: float, stop: float) -> list[tuple[datetime, float]]:
    """[(from when, stop)] since the entry, oldest first, from completed daily candles.

    The high of the entry day may be older than the purchase, so that day counts only its close.
    """
    atrs = ind.atr([c.high for c in daily], [c.low for c in daily], [c.close for c in daily])
    out, high = [(entry, stop)], entry_price
    for c, atr in zip(daily, atrs, strict=True):
        closes_at = c.open_time + timedelta(days=1)
        if closes_at <= entry:
            continue
        high = max(high, c.close if c.open_time < entry else c.high)
        stop = raise_stop(stop, high, atr)
        out.append((closes_at, stop))
    return out


def raise_stop(stop: float, high: float, atr: float | None, mult: float = TRAIL_ATR) -> float:
    """The trailing stop after a daily close. It never moves down; an unknown ATR leaves it alone."""
    return max(stop, high - mult * atr) if atr else stop
