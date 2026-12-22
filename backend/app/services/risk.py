# ruff: noqa: E501
"""Risk overview: every protection limit on one screen and how close the owner is to each."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.models import User
from app.services import correlation as corr_svc
from app.services import scoring, sizing

ZERO = Decimal("0")
WARN_AT = 0.75  # 75% of a limit used -> warning


def _state(used: float | None, limit: float | None) -> str:
    if used is None or limit is None:
        return "unknown"
    if limit <= 0:
        return "blocked"
    r = used / limit
    return "blocked" if r >= 1 else "warn" if r >= WARN_AT else "ok"


def _check(code: str, label: str, used: float | None, limit: float | None, unit: str, text: str) -> dict[str, Any]:
    return {
        "code": code,
        "label": label,
        "used": None if used is None else round(used, 2),
        "limit": None if limit is None else round(limit, 2),
        "unit": unit,
        "state": _state(used, limit),
        "text": text,
    }


def overview(db: Session, user: User) -> dict[str, Any]:
    ctx = sizing.build_context(db, user)
    s = ctx.summary
    port = ctx.portfolio
    raw = port["_raw"]
    positions = raw["positions"]
    out: dict[str, Any] = {
        "has_profile": s is not None,
        "phase": s.phase if s else None,
        "real_money_allowed": bool(s and s.real_money_allowed),
        "limits": s.limits.model_dump(mode="json") if s else None,
        "checks": [],
        "correlations": [],
        "fund": ctx.fund,
        "weights": scoring.get_weights(db),
        "default_weights": scoring.DEFAULT_WEIGHTS,
        "factor_labels": scoring.FACTOR_EL,
        "drawdown": port["drawdown"],
        "open_positions": len(positions),
    }
    if s is None:
        return out
    L = s.limits
    checks = out["checks"]
    cap = float(s.crypto_monthly_cap)
    checks.append(
        _check("monthly_budget", "Μηνιαίος προϋπολογισμός κρυπτό", float(raw["regular_month"]), cap, "eur",
               "Πόσα έχεις ήδη βάλει αυτόν τον μήνα (χωρίς το Ταμείο Ευκαιριών).")
    )
    loss = float(-min(ZERO, raw["realized_this_month"]))
    checks.append(
        _check("monthly_loss", "Μέγιστη μηνιαία ζημιά", loss, float(s.max_monthly_loss), "eur",
               "Πραγματοποιημένες ζημιές του μήνα, μετά τις χρεώσεις. Στο όριο σταματούν οι νέες αγορές.")
    )
    dd = port["drawdown"]
    checks.append(
        _check("drawdown", "Πτώση χαρτοφυλακίου (drawdown)", dd["pct"], float(L.drawdown_freeze_pct * 100), "pct",
               "Από το καλύτερο σημείο ή από όσα έβαλες. Στο όριο παγώνουν οι νέες αγορές.")
    )
    checks.append(
        _check("open_positions", "Ανοιχτές θέσεις", float(len(positions)), float(L.max_open_positions), "count",
               "Λιγότερες, καλύτερες θέσεις: οι μικροί λογαριασμοί πληρώνουν πολλά σε χρεώσεις.")
    )
    checks.append(
        _check("exposure", "Έκθεση σε κρυπτό", float(s.crypto_exposure_pct), float(s.max_crypto_exposure_pct), "pct",
               "Κρυπτό ως ποσοστό των ρευστών σου: από το Οικονομικό Προφίλ ή από τις κινήσεις που κατέγραψες, όποιο είναι μεγαλύτερο.")
    )
    weights = {p.symbol: p.cost for p in positions}
    # Shares of crypto capital (holdings + this month's budget left), exactly as agent G sizes.
    capital = sizing.crypto_capital(ctx)
    largest = max(weights.items(), key=lambda kv: kv[1]) if weights else None
    checks.append(
        _check("concentration", "Μεγαλύτερη θέση", float(largest[1] / capital * 100) if largest and capital else 0.0,
               float(sizing.MAX_ASSET_SHARE * 100), "pct",
               (f"Το {largest[0]} ως ποσοστό του κεφαλαίου σου για κρυπτό (θέσεις + υπόλοιπο μήνα), με βάση το κόστος."
                if largest else "Δεν υπάρχουν θέσεις."))
    )

    hist = corr_svc.histories(db, [p.coingecko_id for p in positions if p.coingecko_id])
    pairs = []
    for i, a in enumerate(positions):
        for b in positions[i + 1 :]:
            r = corr_svc.correlation(hist.get(a.coingecko_id or ""), hist.get(b.coingecko_id or ""))
            pairs.append({"a": a.symbol, "b": b.symbol, "correlation": r})
    out["correlations"] = pairs
    # Largest group of holdings that move together (correlation >= 0.8 or unknown) with any member.
    best = ZERO
    for p in positions:
        group = {p.symbol} | {
            q["b"] if q["a"] == p.symbol else q["a"]
            for q in pairs
            if p.symbol in (q["a"], q["b"]) and (q["correlation"] is None or q["correlation"] >= corr_svc.HIGH_CORRELATION)
        }
        best = max(best, sum((weights[x] for x in group), ZERO))
    checks.append(
        _check("correlation", "Νομίσματα που κινούνται μαζί", float(best / capital * 100) if capital else 0.0,
               float(sizing.MAX_CORRELATED_SHARE * 100), "pct",
               "Η μεγαλύτερη ομάδα θέσεων με συσχέτιση ≥ 0,8 (ή άγνωστη) ως ποσοστό του κεφαλαίου. Η πτώση του BTC τα παίρνει όλα μαζί.")
    )
    out["budget_left_eur"] = str(sizing.budget_left(ctx))
    out["monthly_loss_left_eur"] = str(sizing.monthly_loss_left(ctx))
    out["capital_eur"] = str(sizing._m(capital))
    out["max_risk_per_position_eur"] = str(
        sizing._m(min(capital * L.max_risk_per_position_pct, sizing.monthly_loss_left(ctx)))
    )
    return out
