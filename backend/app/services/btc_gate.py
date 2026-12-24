# ruff: noqa: E501
"""The door of the rule: Bitcoin against its EMA200, day by day, and how such waits went before.

The state comes from `rule.btc_trend`, the same function that decides in the research, on completed daily
closes only (UTC, in dollars as the rule reads them). What it says about earlier waits is a count of what
happened since the exchange has prices. It is not a forecast: nobody knows when the next one ends.
"""

from __future__ import annotations

import statistics
import threading
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.core.db import utcnow
from app.services import paper, rule

PAIR = "BTCUSDT"
FIRST = datetime(2017, 8, 17, tzinfo=UTC)  # Binance's first day
DRAWN = 365
SEEN = rule.WINDOW - 1  # completed days that the research has when it decides: the same average to the cent
LONG = 30  # days: shorter waits are mostly the price crossing back and forth

_kept: dict[tuple, dict[str, Any]] = {}
_lock = threading.Lock()


def waits(states: list[tuple[date, bool]]) -> list[dict[str, Any]]:
    """Every run of days that closed below, oldest first. The last one is open when it reaches the end."""
    out: list[dict[str, Any]] = []
    for i, (day, up) in enumerate(states):
        if up:
            continue
        if i and not states[i - 1][1]:
            out[-1]["days"] += 1
            out[-1]["last"] = day
        else:
            out.append({"since": day, "last": day, "days": 1})
        out[-1]["open"] = i == len(states) - 1
        out[-1]["whole"] = out[-1]["since"] != states[0][0]  # the first may have begun before we have prices
    return out


def compute(candles: list[Any]) -> dict[str, Any] | None:
    """From completed daily candles, oldest first."""
    closes, days = [c.close for c in candles], [c.open_time.astimezone(UTC).date() for c in candles]
    read = [rule.btc_trend(closes[max(0, i + 1 - SEEN) : i + 1]) for i in range(rule.REGIME_EMA - 1, len(closes))]
    days = days[rule.REGIME_EMA - 1 :]
    if not read or read[-1]["state"] == "unknown":
        return None
    t = read[-1]
    runs = waits([(d, r["state"] == "above") for d, r in zip(days, read, strict=True)])
    now = runs[-1] if runs and runs[-1]["open"] else None
    past = [w for w in runs if not w["open"] and w["whole"]]
    long = [w["days"] for w in past if w["days"] >= LONG]
    since_up = None
    if now is None:
        last = runs[-1]["last"] if runs else None
        since_up = (last + timedelta(days=1) if last else days[0]).isoformat()
    return {
        "state": t["state"], "day": days[-1].isoformat(), "close": t["close"], "ema_200": t["ema_200"], "gap_pct": t["gap_pct"],
        "need_pct": round((t["ema_200"] / t["close"] - 1) * 100, 1) if t["state"] == "below" else None,
        "since": now["since"].isoformat() if now else since_up, "days": now["days"] if now else (days[-1] - date.fromisoformat(since_up or "")).days + 1,
        "points": [{"day": d.isoformat(), "close": r["close"], "ema": r["ema_200"]} for d, r in zip(days[-DRAWN:], read[-DRAWN:], strict=True)],
        "before": {
            "from": days[0].isoformat(), "all": len(past), "long_days": LONG, "long": len(long),
            "median": round(statistics.median(long)) if long else None, "longest": max(long, default=None),
            "as_long": sum(w["days"] >= now["days"] for w in past) if now else None,
        },
    }  # fmt: skip


def view(src: paper.PriceSource, now: datetime | None = None) -> dict[str, Any] | None:
    """None when the exchange did not answer or has too few days: nothing is shown instead of a guess."""
    now = now or utcnow()
    today = now.astimezone(UTC).date()
    done = [c for c in src.candles(PAIR, "1d", FIRST, now) if c.open_time.astimezone(UTC).date() < today]
    if not done or (today - done[-1].open_time.astimezone(UTC).date()).days > 2:
        return None
    key = (len(done), done[-1].open_time, done[-1].close)
    with _lock:
        if key not in _kept:
            got = compute(done)
            _kept.clear()
            if got is None:
                return None
            _kept[key] = got
        return _kept[key]
