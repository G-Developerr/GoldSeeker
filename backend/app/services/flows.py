# ruff: noqa: E501
"""Who is in a hurry: buyers or sellers, and are the trades bigger than usual?

Every trade has a buyer and a seller. Binance's candles also say which of the two did not wait and took the
price on offer (the "taker"), and how many trades there were. From that:

* pressure: the takers' buys as a share of the week's volume
* trade size: the average trade of the week

Both are compared with the same coin's own past half year. It is what happened on Binance in one pair, not who
did it: a wallet is never named, and a big trade is not called "smart". On 40 coins from 2019 to 2026 neither
number told anything reliable about the next week or month, so they change no score, signal or limit.
"""

from __future__ import annotations

import statistics
from typing import Any

from app.providers.binance import Candle

WEEK = 7
PAST = 180  # days the week is compared with
MIN_PAST = 120
UNUSUAL = 10  # the lowest or highest tenth of the past weeks
DAYS_SHOWN = 30


def _weeks(top: list[float], bottom: list[float]) -> list[float | None]:
    """top/bottom over every seven days; None where the bottom is empty."""
    out: list[float | None] = []
    for i in range(WEEK, len(top) + 1):
        b = sum(bottom[i - WEEK : i])
        out.append(sum(top[i - WEEK : i]) / b if b > 0 else None)
    return out


def _against_past(weeks: list[float | None]) -> tuple[float, float, int] | None:
    """The last week, the usual one, and in which percentile of the past the last one falls."""
    now = weeks[-1]
    # Weeks that share no day with the last one.
    past = [w for w in weeks[-1 - PAST : -WEEK] if w is not None]
    if now is None or len(past) < MIN_PAST:
        return None
    below = sum(1.0 if w < now else 0.5 if w == now else 0.0 for w in past)
    return now, statistics.median(past), round(below / len(past) * 100)


def measure(days: list[Candle]) -> dict[str, Any] | None:
    """`days`: completed daily candles, oldest first. None when the source did not say, or the past is too short."""
    days = days[-(PAST + 2 * WEEK) :]
    if len(days) < MIN_PAST + 2 * WEEK:
        return None
    known = [d for d in days if d.taker_quote is not None and d.trades is not None]
    if len(known) != len(days):
        return None
    volume = [d.quote_volume for d in days]
    bought = [d.taker_quote or 0.0 for d in days]
    share = _against_past(_weeks(bought, volume))
    size = _against_past(_weeks(volume, [float(d.trades or 0) for d in days]))
    if share is None or size is None or not 0 < share[0] < 1 or size[1] <= 0:
        return None
    return {
        "as_of": days[-1].open_time.date().isoformat(),
        "buyers_pct": round(share[0] * 100, 1),
        "usual_pct": round(share[1] * 100, 1),
        "pressure_rank": share[2],
        "pressure": "buyers" if share[2] >= 100 - UNUSUAL else "sellers" if share[2] <= UNUSUAL else "usual",
        "volume_7d": sum(volume[-WEEK:]),
        "net_7d": 2 * sum(bought[-WEEK:]) - sum(volume[-WEEK:]),
        "trade": size[0],
        "trade_ratio": round(size[0] / size[1], 2),
        "trade_rank": size[2],
        "trades": "bigger" if size[2] >= 100 - UNUSUAL else "smaller" if size[2] <= UNUSUAL else "usual",
        "days": [round(b / v * 100, 1) if v > 0 else None for b, v in zip(bought[-DAYS_SHOWN:], volume[-DAYS_SHOWN:], strict=True)],
    }


def in_eur(flow: dict[str, Any] | None, rate: float | None) -> dict[str, Any] | None:
    """The amounts in euro, at today's rate. Without a rate they are unknown, not dollars."""
    if flow is None:
        return None
    out = {k: v for k, v in flow.items() if k not in ("volume_7d", "net_7d", "trade")}
    for k in ("volume_7d", "net_7d", "trade"):
        out[f"{k}_eur"] = round(flow[k] * rate, 2) if rate is not None else None
    return out


def together(flows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """All coins as one market, each with the weight of its volume."""
    rows = [f for f in flows if f.get("volume_7d_eur") and f.get("net_7d_eur") is not None]
    if not rows:
        return None
    volume, net = sum(f["volume_7d_eur"] for f in rows), sum(f["net_7d_eur"] for f in rows)
    return {
        "coins": len(rows),
        "buyers_pct": round((volume + net) / (2 * volume) * 100, 1),
        "net_7d_eur": round(net, 2),
        "volume_7d_eur": round(volume, 2),
        "buyers": sum(1 for f in rows if f["pressure"] == "buyers"),
        "sellers": sum(1 for f in rows if f["pressure"] == "sellers"),
        "bigger": sum(1 for f in rows if f["trades"] == "bigger"),
    }


# The study behind the page: the return of the next 7 days minus the average coin of the same week, in percent.
# 40 coins, one reading a week, 13,529 readings; the difference from zero was within chance in both periods.
STUDY = {
    "coins": 40,
    "readings": 13529,
    "rows": [
        {"key": "buyers", "before": 0.6, "after": -0.3},
        {"key": "sellers", "before": -0.5, "after": -0.5},
        {"key": "bigger", "before": 1.0, "after": 0.3},
    ],
}
