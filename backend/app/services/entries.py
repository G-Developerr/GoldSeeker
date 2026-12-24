# ruff: noqa: E501
"""«Σε ποιο να μπω;»: the answer of the research for today, with names, also when the answer is «σε κανένα».

Everything here comes from the last scan. A coin that waits is not a proposal: its liquidity and its
fundamentals are asked only when Bitcoin's trend lets the research go on.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import AssetAssessment, ResearchCycle
from app.services import daily_report, news, rule
from app.services.research import TREND_REASON

MOST = 5
TREND = set(TREND_REASON.values())


def in_danger(db: Session, a: AssetAssessment) -> bool:
    """A headline about a theft, a fraud or the like that names this coin."""
    alias = news.CoinAlias(a.symbol, a.name)
    found = {f for _, n in news.recent_risk(db, a.symbol, a.name) for f in news.about_coin(n, alias)}
    return any(news.RISK_SEVERITY.get(f) == "critical" for f in found)


def _best(assets: list[AssetAssessment]) -> list[AssetAssessment]:
    return sorted((a for a in assets if a.stage == "analysed"), key=lambda a: -(a.technical_score or 0))


def waiting(db: Session, assets: list[AssetAssessment]) -> list[AssetAssessment]:
    """A good technical picture, held back by Bitcoin's trend before anything else was asked."""
    return [a for a in _best(assets) if TREND & set(a.reasons or []) and not in_danger(db, a)]


def _nearest(db: Session, assets: list[AssetAssessment]) -> list[AssetAssessment]:
    """Not there yet: the highest scores among those the research neither avoids nor calls dangerous."""
    out: list[AssetAssessment] = []
    for a in _best(assets):
        if a.status == "HOLD / MONITOR" and a.technical_score is not None and a.venue_available is not False and not in_danger(db, a):
            out.append(a)
            if len(out) == MOST:
                break
    return out


def _pct(v: float) -> str:
    return f"{abs(v):.1f}%".replace(".", ",")


def view(db: Session, cycle: ResearchCycle, assets: list[AssetAssessment], now: datetime) -> dict[str, Any]:
    trend = (cycle.market or {}).get("btc_trend") or {}
    state, gap = trend.get("state"), trend.get("gap_pct")
    candidates = sorted((a for a in assets if a.stage == "candidate"), key=lambda a: a.rank_in_cycle or 0)
    ready = [a for a in candidates if a.status in daily_report.UPGRADED]
    need = round((100 / (100 + gap) - 1) * 100, 1) if state == "below" and gap is not None and gap > -100 else None
    held = waiting(db, assets)
    old = now - (cycle.finished_at or cycle.started_at) > daily_report.STALE_CYCLE
    kind, coins = ("ready", ready) if ready else ("confirm", candidates) if candidates else ("waiting", held) if held else ("nearest", _nearest(db, assets))
    if old:
        kind, coins, answer, why = "old", [], "Δεν ξέρω τώρα.", "Η τελευταία σάρωση είναι παλιά. Κάνε μία καινούργια από το Κέντρο Έρευνας."
    elif ready:
        answer = f"Πέρασαν όλα τα φίλτρα: {', '.join(a.symbol for a in ready)}."
        why = "Είναι αποτέλεσμα έρευνας, όχι σίγουρο κέρδος. Πριν μπεις, δες ποσό, stop και χρεώσεις στο «Πριν αγοράσεις»."
    elif state == "below":
        answer = "Τώρα σε κανένα."
        why = ((f"Το Bitcoin είναι {_pct(gap)} κάτω από τον μέσο όρο 200 ημερών (EMA200)." if gap is not None else "Το Bitcoin είναι κάτω από τον μέσο όρο 200 ημερών (EMA200).")
               + " Σε τέτοια πτώση ο κανόνας δεν μπαίνει σε κανένα νόμισμα."
               + (f" Ανοίγει ξανά όταν το Bitcoin κλείσει πάνω του: με τον σημερινό μέσο όρο θέλει +{_pct(need)}." if need is not None else ""))
    elif state != "above":
        answer, why = "Τώρα σε κανένα.", "Η τάση του Bitcoin ήταν άγνωστη στην τελευταία σάρωση, και χωρίς αυτήν δεν βγαίνουν σήματα."
    elif candidates:
        answer, why = "Σε κανένα ακόμα.", "Κάποια έδωσαν τεχνικό σήμα, αλλά δεν έχουν περάσει ακόμα τον πλήρη έλεγχο (θεμελιώδη, ειδήσεις, συνολικό σκορ)."
    else:
        answer, why = "Τώρα σε κανένα.", "Τίποτα δεν πέρασε όλα τα φίλτρα στην τελευταία σάρωση. Καλύτερα αναμονή παρά μια μέτρια αγορά."
    return {
        "kind": kind, "answer": answer, "why": why, "state": state, "need_pct": need, "min_score": rule.LIVE_RULE["min_score"], "more": max(0, len(coins) - MOST),
        "avoid": sum(a.status == "AVOID" for a in assets if a.stage == "analysed"), "analysed": sum(a.stage == "analysed" or a.stage == "candidate" for a in assets),
        "coins": [{"coingecko_id": a.coingecko_id, "symbol": a.symbol, "name": a.name, "status": a.status, "technical_score": a.technical_score,
                   "composite_score": a.composite_score, "change_7d_pct": a.change_7d_pct} for a in coins[:MOST]],
    }  # fmt: skip
