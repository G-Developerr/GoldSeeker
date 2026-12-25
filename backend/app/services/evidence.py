# ruff: noqa: E501
"""What happened in similar cases: how often the target came before the stop, with the number of cases.

Not a forecast. The numbers come from one study on past prices, made once and kept here as it came out
(docs/SIGNAL_STUDY.md, "Target or stop first"; repeat it with tools/evidence_study.py). They change no score,
signal or limit. A group is shown only with at least MIN_CASES cases in MIN_MONTHS different months; otherwise
the answer is that the evidence is not enough, and how many cases there were.

"Similar" means: the same status and score as the app's own signals, the same distance to the target compared
with the distance to the stop, and Bitcoin on the same side of its EMA200.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models import AssetAssessment

MIN_CASES, MIN_MONTHS = 100, 12
MIN_SCORE = 65
HORIZON_DAYS = 30
PERIOD = "01/2024 – 11/2026"
COINS = 45
STATUSES = {"WAIT FOR CONFIRMATION", "POTENTIAL OPPORTUNITY", "STRONG RESEARCH CANDIDATE"}


@dataclass(frozen=True)
class Group:
    cases: int
    months: int
    target_pct: float
    low_pct: float  # 95 % range over whole months: the coins move together
    high_pct: float
    stop_pct: float
    avg_pct: float  # after costs
    avg_low: float
    avg_high: float


# (Bitcoin above its EMA200, reward compared with risk) -> what happened.
GROUPS: dict[tuple[bool, str], Group] = {
    (True, "low"): Group(717, 26, 72.5, 65.6, 78.9, 25.1, -0.76, -1.8, 0.3),
    (True, "mid"): Group(93, 24, 29.0, 16.7, 42.1, 68.8, -3.86, -6.7, -0.9),
    (True, "high"): Group(108, 22, 25.0, 7.4, 43.3, 71.3, -1.9, -6.9, 3.2),
    (False, "low"): Group(58, 15, 74.1, 61.1, 90.2, 22.4, -0.26, -1.9, 1.6),
    (False, "mid"): Group(10, 7, 50.0, 18.2, 81.8, 50.0, 2.95, -4.5, 10.2),
    (False, "high"): Group(14, 9, 28.6, 7.1, 54.5, 57.1, 1.48, -6.5, 10.4),
}
BAND_EL = {
    "low": "ο στόχος πιο κοντά από το stop",
    "mid": "ο στόχος έως 1,5 φορά πιο μακριά από το stop",
    "high": "ο στόχος τουλάχιστον 1,5 φορά πιο μακριά από το stop",
}


def band(reward_risk: float) -> str:
    return "low" if reward_risk < 1 else "mid" if reward_risk < 1.5 else "high"


def similar(a: AssetAssessment, btc_state: str | None) -> dict[str, Any] | None:
    """None when the coin has no plan of the kind that was studied (nothing to compare with)."""
    t = a.technical or {}
    price, stop, target = a.price_eur, t.get("invalidation_eur"), t.get("resistance_eur")
    if a.status not in STATUSES or (a.technical_score or 0) < MIN_SCORE or not price or not stop or not target:
        return None
    if not stop < price < target or btc_state not in ("above", "below"):
        return None
    up = btc_state == "above"
    key = band((target - price) / (price - stop))
    g = GROUPS[(up, key)]
    like = f"{BAND_EL[key]}, Bitcoin {'πάνω' if up else 'κάτω'} από τον μέσο όρο των 200 ημερών"
    enough = g.cases >= MIN_CASES and g.months >= MIN_MONTHS
    out: dict[str, Any] = {
        "enough": enough, "cases": g.cases, "months": g.months, "min_cases": MIN_CASES, "like": like,
        "days": HORIZON_DAYS, "period": PERIOD, "coins": COINS,
    }  # fmt: skip
    if enough:
        out |= {
            "target_pct": g.target_pct, "low_pct": g.low_pct, "high_pct": g.high_pct, "stop_pct": g.stop_pct,
            "avg_pct": g.avg_pct, "avg_low": g.avg_low, "avg_high": g.avg_high,
        }  # fmt: skip
    return out


def _n(v: float, digits: int = 0) -> str:
    return f"{v:.{digits}f}".replace(".", ",")


def sentence(e: dict[str, Any]) -> str:
    if not e["enough"]:
        return f"Σε παρόμοιες περιπτώσεις ({e['like']}) έχω μόνο {e['cases']} παραδείγματα από το {e['period']}. Δεν φτάνουν για να πω ποσοστό."
    return (
        f"Σε {e['cases']} παρόμοιες περιπτώσεις ({e['like']}, {e['period']}), ο στόχος ήρθε πριν από το stop στο {_n(e['target_pct'])}% μέσα σε {e['days']} ημέρες "
        f"(πιθανό εύρος {_n(e['low_pct'])}–{_n(e['high_pct'])}%). Μέσο αποτέλεσμα μετά τα κόστη: {'+' if e['avg_pct'] > 0 else ''}{_n(e['avg_pct'], 1)}%. Είναι τι έγινε, όχι πρόβλεψη."
    )
