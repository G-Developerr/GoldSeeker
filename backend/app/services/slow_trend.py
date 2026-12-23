# ruff: noqa: E501
"""The slow trend: a second rule that runs beside ours, with virtual money only.

Bitcoin and Ethereum, half each. For nine lengths (5 to 360 days) it is "in" from the day the close is the
highest of that many days, until the close falls under the middle of the same channel (that line only moves
up). It holds as large a part as the share of the nine that are in, made smaller when the coin's own last
90 days were wilder than 25 % a year; never more than the money there is. It trades at the next open, and
only for a change above a fifth of the target or to leave altogether.

Written down and tested before it was added (docs/SIGNAL_STUDY.md, "Slow trend"). Nothing here is tuned
later, and nothing here gives a signal, a size or a message: `race.py` only shows how it does from now on.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

LENGTHS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
COINS = ("BTC", "ETH")
VOL_DAYS = 90
TARGET_VOL = 0.25  # a year
MIN_CHANGE = 0.20  # of the target
COST = 0.0019  # fee and spread, each side: as in the study


@dataclass(frozen=True)
class Bar:
    day: date
    open: float
    close: float


def positions(closes: Sequence[float]) -> list[float]:
    """After each daily close: the part of this coin's money that should be in the coin (0 to 1)."""
    out: list[float] = []
    stop: dict[int, float | None] = dict.fromkeys(LENGTHS)
    for i, close in enumerate(closes):
        inside = 0
        for n in LENGTHS:
            if i < n - 1:
                continue
            window = closes[i - n + 1 : i + 1]
            high, middle = max(window), (max(window) + min(window)) / 2
            line = stop[n]
            if line is None:
                stop[n] = middle if close >= high else None
            else:
                line = max(line, middle)
                stop[n] = None if close < line else line
            inside += stop[n] is not None
        size = 0.0
        if i >= VOL_DAYS:
            vol = statistics.pstdev([closes[j] / closes[j - 1] - 1 for j in range(i - VOL_DAYS + 1, i + 1)]) * 365**0.5
            size = min(1.0, TARGET_VOL / vol) if vol else 0.0
        out.append(inside / len(LENGTHS) * size)
    return out


@dataclass
class Walk:
    curve: dict[date, float]  # value after each close, 1.0 = the money put in
    held: dict[str, float]  # share of the money in each coin after the last close
    target: dict[str, float]  # what the last close asks for
    trades: int = 0
    exposure: list[float] = field(default_factory=list)


def walk(signal: Mapping[str, Sequence[Bar]], value: Mapping[str, Mapping[date, Bar]], start: date, end: date) -> Walk:
    """`signal`: daily bars the rule reads (in dollars, from long before `start`). `value`: the same days in the
    currency the money is counted in. Starts with cash only and buys at the open of `start`."""
    asked = {c: dict(zip((b.day for b in bars), positions([b.close for b in bars]), strict=True)) for c, bars in signal.items()}
    share = 1 / len(signal)
    held: dict[str, float] = {}
    worth, out, d = 1.0, Walk({}, {}, {}), start
    while d <= end:
        gap = {c: value[c][d].open / value[c][d - timedelta(days=1)].close - 1 for c in held}
        grown = 1 + sum(w * gap[c] for c, w in held.items())
        held = {c: w * (1 + gap[c]) / grown for c, w in held.items()}
        cost = 0.0
        for c in signal:
            want, have = share * asked[c][d - timedelta(days=1)], held.get(c, 0.0)
            if (want == 0 and have > 0) or (want > 0 and abs(want - have) > MIN_CHANGE * want):
                cost += abs(want - have) * COST
                out.trades += 1
                held[c] = want
                if want == 0:
                    held.pop(c)
        out.exposure.append(sum(held.values()))
        day = {c: value[c][d].close / value[c][d].open - 1 for c in held}
        later = 1 + sum(w * day[c] for c, w in held.items())
        worth *= grown * (1 - cost) * later
        held = {c: w * (1 + day[c]) / later for c, w in held.items()}
        out.curve[d] = worth
        d += timedelta(days=1)
    out.held, out.target = held, {c: share * asked[c][end] for c in signal}
    return out
