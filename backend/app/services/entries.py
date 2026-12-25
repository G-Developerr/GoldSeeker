# ruff: noqa: E501
"""«Σε ποιο να μπω;»: the answer of the research for today, with names, also when the answer is «σε κανένα».

Everything here comes from the last scan. A coin that waits for Bitcoin has gone through every other check, when it was
among the best of the scan (research.py), and each check is shown with its answer. It is still not a proposal: the rule
does not enter while Bitcoin is below its EMA200.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AssetAssessment, AssetFundamentals, ResearchCycle
from app.services import daily_report, news, rule, scoring
from app.services.research import MAX_SPREAD_PCT, TREND_REASON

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
    """A good technical picture, held back by Bitcoin's trend. First those that pass everything else."""
    held = [a for a in _best(assets) if a.status != "HIGH RISK" and TREND & set(a.reasons or []) and not in_danger(db, a)]
    return sorted(held, key=lambda a: (not passes(a), not checked(a)))


def checked(a: AssetAssessment) -> bool:
    """The full check ran: a coin that is only followed gets a score without it."""
    ev = a.evaluation or {}
    return bool(ev) and ev.get("status_reason") != "followed" and (a.technical or {}).get("spread_pct") is not None


def passes(a: AssetAssessment) -> bool:
    """Every criterion except Bitcoin's trend."""
    return checked(a) and (a.evaluation or {}).get("status") in daily_report.UPGRADED


def _row(key: str, label: str, ok: bool | None, value: str) -> dict[str, Any]:
    return {"key": key, "label": label, "ok": ok, "value": value}


def checks(a: AssetAssessment, state: str | None) -> list[dict[str, Any]]:
    """Our criteria one by one. `ok` None: not known, and what is not known does not pass."""
    ev, t = a.evaluation or {}, a.technical or {}
    least = rule.LIVE_RULE["min_score"]
    out = [_row("technical", "Εικόνα της τιμής", a.technical_score is not None and a.technical_score >= least, f"{a.technical_score if a.technical_score is not None else '—'} στα 100, θέλει {least}")]
    if checked(a):
        spread, f = t["spread_pct"], ev.get("factors") or {}
        out.append(_row("liquidity", "Εύκολη αγορά και πώληση", spread <= MAX_SPREAD_PCT, f"διαφορά τιμής {spread:.2f}%".replace(".", ",")))
        # 100 means that nothing bad was found, not that the project is good: it is said with words
        silent = ", ".join(ev.get("fundamentals_errors") or [])
        for k, label, unknown in (("fundamentals", "Το έργο πίσω από το νόμισμα", f"δεν απάντησε: {silent}" if silent else "άγνωστο"), ("news", "Ειδήσεις", "άγνωστες")):
            v = f.get(k)
            out.append(_row(k, label, None if v is None else True, unknown if v is None else "καμία προειδοποίηση" if v == 100 else f"με προειδοποίηση, {v}/100"))
        least = scoring.POTENTIAL_MIN
        out.append(_row("composite", "Συνολικός βαθμός", a.composite_score is not None and a.composite_score >= least, f"{a.composite_score if a.composite_score is not None else '—'} στα 100, θέλει {least}"))
    else:
        out.append(_row("rest", "Ευκολία αγοράς, έργο, ειδήσεις", None, "δεν ελέγχθηκαν"))
    out.append(_row("bitcoin", "Το Bitcoin σε ανοδική τάση", None if state not in ("above", "below") else state == "above", {"above": "ναι", "below": "όχι"}.get(state or "", "άγνωστο")))
    return out


MEME_EL = "Memecoin: η τιμή του στηρίζεται στη διάθεση του κόσμου, όχι σε κάποια χρήση"


def _memes(db: Session, coins: list[AssetAssessment]) -> set[str]:
    """It passes the checks because there is nothing to check: no locked value, no code. That has to be seen."""
    rows = db.scalars(select(AssetFundamentals).where(AssetFundamentals.coingecko_id.in_([a.coingecko_id for a in coins])))
    return {r.coingecko_id for r in rows if any("meme" in str(c).lower() for c in ((r.data or {}).get("detail") or {}).get("categories") or [])}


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
    behind = [a for a in held if passes(a)]
    memes = _memes(db, [*coins[:MOST], *behind[:MOST]])
    if old:
        kind, coins, answer, why = "old", [], "Δεν ξέρω τώρα.", "Η τελευταία σάρωση είναι παλιά. Κάνε μία καινούργια από το Κέντρο Έρευνας."
    elif ready:
        answer = f"Πέρασαν όλους τους ελέγχους: {', '.join(a.symbol for a in ready)}."
        why = "Είναι αποτέλεσμα έρευνας, όχι σίγουρο κέρδος. Πριν μπεις, δες ποσό, stop και χρεώσεις στο «Πριν αγοράσεις»."
    elif state == "below":
        answer = "Τώρα σε κανένα."
        why = ((f"Το Bitcoin είναι {_pct(gap)} κάτω από τον μέσο όρο 200 ημερών." if gap is not None else "Το Bitcoin είναι κάτω από τον μέσο όρο 200 ημερών.")
               + " Αυτό είναι πτωτική τάση, και τότε η εφαρμογή δεν προτείνει αγορά σε κανένα νόμισμα."
               + (f" Θα προτείνει ξανά όταν το Bitcoin ανέβει πάνω του: τώρα θέλει περίπου +{_pct(need)}." if need is not None else "")
               + (f" {'Περνά' if len(behind) == 1 else 'Περνούν'} όλα τα άλλα κριτήρια: {', '.join(a.symbol + (' (memecoin)' if a.coingecko_id in memes else '') for a in behind[:MOST])}." if behind
                  else " Από όσα έλεγξα και στα υπόλοιπα κριτήρια, κανένα δεν τα περνά όλα." if any(checked(a) for a in held) else ""))
    elif state != "above":
        answer, why = "Τώρα σε κανένα.", "Η τάση του Bitcoin ήταν άγνωστη στην τελευταία σάρωση, και χωρίς αυτήν δεν προτείνω αγορές."
    elif candidates:
        answer, why = "Σε κανένα ακόμα.", "Κάποια έχουν καλή εικόνα στην τιμή, αλλά δεν έχουν περάσει ακόμα τους υπόλοιπους ελέγχους (έργο, ειδήσεις, συνολικός βαθμός)."
    else:
        answer, why = "Τώρα σε κανένα.", "Κανένα δεν πέρασε όλους τους ελέγχους στην τελευταία σάρωση. Καλύτερα αναμονή παρά μια μέτρια αγορά."
    return {
        "at": cycle.finished_at or cycle.started_at, "behind": [a.symbol for a in behind] if kind == "waiting" else [],
        "kind": kind, "answer": answer, "why": why, "state": state, "need_pct": need, "min_score": rule.LIVE_RULE["min_score"], "more": max(0, len(coins) - MOST),
        "avoid": sum(a.status == "AVOID" for a in assets if a.stage == "analysed"), "analysed": sum(a.stage == "analysed" or a.stage == "candidate" for a in assets),
        "coins": [{"coingecko_id": a.coingecko_id, "symbol": a.symbol, "name": a.name, "status": a.status, "technical_score": a.technical_score,
                   "composite_score": a.composite_score, "change_7d_pct": a.change_7d_pct,
                   "passes": passes(a), "warnings_el": [*([MEME_EL] if a.coingecko_id in memes else []), *(scoring.warning_label(w) for w in (a.evaluation or {}).get("warnings", []))], "checks": checks(a, state) if kind != "nearest" else []} for a in coins[:MOST]],
    }  # fmt: skip
