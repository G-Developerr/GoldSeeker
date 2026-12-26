# ruff: noqa: E501
"""Agent H: the validator. It can only say no.

Runs at the moment the owner looks at an opportunity, on top of the cycle's multi-factor
evaluation and agent G's sizing. Verdicts:
  veto     - something is wrong with the idea itself (stale price, poor reward/risk, stop too far)
  blocked  - the idea may be fine, but the owner's limits do not allow a buy now
  wait     - not enough evidence yet (status below POTENTIAL OPPORTUNITY)
  pass     - passes every check. Still research: the decision and the buy are the owner's.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.core.db import utcnow
from app.core.format import eur
from app.models import AssetAssessment
from app.services import live_prices, scoring

PRICE_MAX_AGE = timedelta(hours=6)
MIN_REWARD_RISK = 1.5
MAX_STOP_PCT = 25.0
UPGRADED = {"POTENTIAL OPPORTUNITY", "STRONG RESEARCH CANDIDATE"}


def _el(v: float, digits: int) -> str:
    return f"{v:.{digits}f}".replace(".", ",")


def _check(code: str, ok: bool | None, label: str, kind: str = "veto") -> dict[str, Any]:
    return {"code": code, "ok": ok, "label": label, "kind": kind}


def validate(a: AssetAssessment, sizing: dict[str, Any]) -> dict[str, Any]:
    t = a.technical or {}
    ev = a.evaluation or {}
    checks: list[dict[str, Any]] = []

    vetoes = ev.get("vetoes") or []
    checks.append(
        _check(
            "risk_vetoes",
            not vetoes,
            "Κανένα σοβαρό ρίσκο στον έλεγχο πολλών παραγόντων"
            if not vetoes
            else "Σοβαρό ρίσκο: " + "; ".join(scoring.veto_label(v) for v in vetoes),
        )
    )

    entry, at = live_prices.of(a)
    age = utcnow() - at if at else None
    fresh = age is not None and age <= PRICE_MAX_AGE
    checks.append(
        _check(
            "fresh_price",
            fresh,
            "Η τιμή είναι πρόσφατη (έως 6 ώρες)" if fresh else "Η τιμή είναι παλιά: τρέξε νέα σάρωση πριν από οποιαδήποτε απόφαση",
        )
    )

    stop, target = t.get("invalidation_eur"), t.get("resistance_eur")
    # For the suggested amount when there is one: a minimum fee weighs more on a small order.
    fee = sizing.get("effective_fee_pct") or sizing.get("round_trip_fee_pct")
    fee_pct = float(fee) if fee is not None else None
    stop_pct = (entry - stop) / entry * 100 if entry and stop and stop < entry else None
    if stop_pct is None:
        checks.append(_check("stop_distance", False, "Η τιμή είναι ήδη κάτω από το επίπεδο που ακυρώνει την ιδέα" if stop and entry and entry <= stop else "Δεν υπάρχει επίπεδο ακύρωσης κάτω από την τιμή"))
    else:
        ok = stop_pct <= MAX_STOP_PCT
        checks.append(
            _check(
                "stop_distance",
                ok,
                f"Απόσταση stop {_el(stop_pct, 1)}%" + ("" if ok else f": πάνω από {MAX_STOP_PCT:.0f}%, πολύ μεγάλο ρίσκο ανά μονάδα"),
            )
        )

    rr = None
    if entry and stop and target and stop < entry < target and fee_pct is not None:
        gain = (target - entry) / entry * 100 - fee_pct
        loss = (entry - stop) / entry * 100 + fee_pct
        rr = round(gain / loss, 2) if loss > 0 else None
    if rr is None:
        checks.append(
            _check(
                "reward_risk",
                None,
                "Άγνωστη σχέση κέρδους/ρίσκου (λείπει αντίσταση ή χρεώσεις): δεν μετράει υπέρ",
                "warning",
            )
        )
    else:
        ok = rr >= MIN_REWARD_RISK
        checks.append(
            _check(
                "reward_risk",
                ok,
                f"Κέρδος/ρίσκο μέχρι την αντίσταση, μετά τις χρεώσεις: {_el(rr, 2)}"
                + ("" if ok else f" (χρειάζεται τουλάχιστον {_el(MIN_REWARD_RISK, 1)})"),
            )
        )

    limits_ok = not sizing["blockers"]
    checks.append(
        _check(
            "owner_limits",
            limits_ok,
            "Τα όριά σου επιτρέπουν έως " + eur(sizing["amount_eur"])
            if limits_ok
            else "Τα όριά σου δεν επιτρέπουν αγορά τώρα: " + "; ".join(sizing["blockers_el"]),
            "limit",
        )
    )

    status = a.status or ""
    evidence = status in UPGRADED
    checks.append(
        _check(
            "evidence",
            evidence,
            "Αρκετά στοιχεία από πολλούς παράγοντες" if evidence else "Ακόμη χωρίς αρκετά στοιχεία (χρειάζεται «Πιθανή ευκαιρία» ή καλύτερο)",
            "evidence",
        )
    )

    if any(c["kind"] == "veto" and c["ok"] is False for c in checks):
        verdict = "veto"
    elif not limits_ok:
        verdict = "blocked"
    elif not evidence:
        verdict = "wait"
    else:
        verdict = "pass"
    return {
        "verdict": verdict,
        "verdict_el": VERDICT_EL[verdict],
        "reward_risk": rr,
        "checks": checks,
        "note": "Κανένα AI δεν μπορεί να αλλάξει αυτά τα όρια. Η αγορά γίνεται μόνο από εσένα, ποτέ αυτόματα.",
    }


VERDICT_EL = {
    "veto": "Ο ελεγκτής λέει όχι αγορά",
    "blocked": "Μπλοκαρισμένο από τα όριά σου",
    "wait": "Αναμονή: χρειάζονται περισσότερα στοιχεία",
    "pass": "Περνά όλους τους ελέγχους. Η απόφαση και η αγορά είναι δικές σου",
}


