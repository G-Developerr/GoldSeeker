# ruff: noqa: E501
"""New coins entering circulation: what happened, and when it usually happens again.

There is no free calendar of token unlocks. What is free is a year of daily prices and market values
(CoinGecko), and value / price = coins in circulation. From that:

- how much the supply grew in 7, 30 and 365 days;
- the days it jumped;
- whether the jumps come at a steady pace. Then the next one is *estimated* from the pace. It is never
  presented as an announcement: a project may change its plan.

The source corrects its own numbers now and then: a jump that is taken back within days is not a sale, and
one above 30 % in a day is a recount. Nothing before a recount is compared with anything after it.
"""

from __future__ import annotations

import statistics
from datetime import date, timedelta
from typing import Any

EVENT_PCT = 0.3  # in one day
BACK_DAYS = 6
RECOUNT_PCT = 30.0
STEADY_DAYS = 6  # how far a jump may fall from the usual pace
STEADY_JUMPS = 4
OVERDUE_DAYS = 10
SUDDEN_PCT = 2.0  # in 7 days
GROWTH_PCT = 3.0  # in 30 days
SOON_DAYS = 7
SOON_PCT = 1.0
KEPT = 6
CODES = ("inflation", "unlock_soon")

Point = tuple[date, float]


def daily(points: list[Point]) -> list[Point]:
    """One reading for each day, the last one, oldest first."""
    return sorted({d: v for d, v in points if v and v > 0}.items())


def _clean(points: list[Point]) -> tuple[list[Point], bool]:
    """Without jumps that were taken back, and only what follows the last recount."""
    out = [points[0]]
    recount = False
    i = 1
    while i < len(points):
        d, v = points[i]
        base = out[-1][1]
        step = v / base - 1
        if abs(step) * 100 >= EVENT_PCT:
            back = next((j for j in range(i + 1, len(points)) if (points[j][0] - d).days <= BACK_DAYS and abs(points[j][1] / base - 1) <= abs(step) * 0.25), None)
            if back is not None:
                i = back
                continue
            if abs(step) * 100 > RECOUNT_PCT:
                out, recount = [(d, v)], True
                i += 1
                continue
        out.append((d, v))
        i += 1
    return out, recount


def _growth(points: list[Point], days: int) -> float | None:
    """Against the reading of that many days ago (two days of slack for a hole in the data)."""
    last = points[-1]
    want = last[0] - timedelta(days=days)
    near = [p for p in points if abs((p[0] - want).days) <= 2]
    if not near:
        return None
    base = min(near, key=lambda p: abs((p[0] - want).days))
    return round((last[1] / base[1] - 1) * 100, 2)


def read(points: list[Point]) -> dict[str, Any] | None:
    """None = the source gives no supply for this coin."""
    points = daily(points)
    if len(points) < 2:
        return None
    clean, recount = _clean(points)
    jumps = [(b[0], round((b[1] / a[1] - 1) * 100, 2)) for a, b in zip(clean, clean[1:], strict=False)]
    jumps = [j for j in jumps if j[1] >= EVENT_PCT]
    every, following, usual = None, None, None
    if len(jumps) >= STEADY_JUMPS:
        last = jumps[-STEADY_JUMPS:]
        gaps = [(b[0] - a[0]).days for a, b in zip(last, last[1:], strict=False)]
        middle = statistics.median(gaps)
        if middle >= 5 and all(abs(g - middle) <= min(STEADY_DAYS, middle / 3) for g in gaps):
            due = last[-1][0] + timedelta(days=round(middle))
            if (points[-1][0] - due).days <= OVERDUE_DAYS:
                every, following, usual = round(middle), due, round(statistics.median(p for _, p in last[-3:]), 2)
    return {
        "day": clean[-1][0].isoformat(), "days": (clean[-1][0] - clean[0][0]).days, "recount": recount,
        "change_7d_pct": _growth(clean, 7), "change_30d_pct": _growth(clean, 30), "change_1y_pct": _growth(clean, 364),
        "jumps": [{"day": d.isoformat(), "pct": p} for d, p in jumps[-KEPT:]],
        "every_days": every, "next_day": following.isoformat() if following else None, "next_pct": usual,
    }  # fmt: skip


def _n(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def _d(iso: str) -> str:
    return f"{date.fromisoformat(iso):%d/%m}"


def grew(month: float) -> str:
    return f"Η κυκλοφορούσα προσφορά αυξήθηκε {_n(month)}% σε 30 ημέρες"


def flags(s: dict[str, Any], today: date) -> list[dict[str, str]]:
    """At most two: what happened, and what probably follows."""
    out = []
    week, month = s["change_7d_pct"], s["change_30d_pct"]
    fresh = (today - date.fromisoformat(s["day"])).days <= 7
    if week is not None and fresh and week >= SUDDEN_PCT:
        jump = max((j for j in s["jumps"] if (today - date.fromisoformat(j["day"])).days <= 9), key=lambda j: j["pct"], default=None)
        when = f"στις {_d(jump['day'])}" if jump else "σε 7 ημέρες"
        out.append({"code": "inflation", "severity": "warning", "label": f"Μπήκαν στην κυκλοφορία {_n(week)}% νέα νομίσματα {when}: όποιος τα πήρε μπορεί να τα πουλήσει"})
    elif month is not None and month >= GROWTH_PCT:
        out.append({"code": "inflation", "severity": "warning", "label": grew(month)})
    if s["next_day"] and s["next_pct"] >= SOON_PCT:
        left = (date.fromisoformat(s["next_day"]) - today).days
        if -2 <= left <= SOON_DAYS:
            out.append({"code": "unlock_soon", "severity": "warning",
                        "label": f"Γύρω στις {_d(s['next_day'])} συνήθως μπαίνουν νέα νομίσματα (περίπου {_n(s['next_pct'])}%, κάθε {s['every_days']} ημέρες). Εκτίμηση από τον ρυθμό, όχι ανακοίνωση"})  # fmt: skip
    return out
