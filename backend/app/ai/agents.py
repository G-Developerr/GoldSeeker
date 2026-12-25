"""Research agents that turn computed facts into readable text.

Agent A (market intelligence) — regime from deterministic metrics, optional LLM narrative.
The deterministic summary is always produced; the LLM only rephrases the same facts.
"""

from __future__ import annotations

import json
from typing import Any

from app.ai.llm import LLMProvider, LLMUnavailable

REGIME_EL = {
    "risk_on": "θετικό (risk-on)",
    "neutral": "ουδέτερο",
    "risk_off": "αρνητικό (risk-off)",
    "unknown": "άγνωστο (λείπουν δεδομένα)",
}


def market_regime(btc: dict[str, Any] | None, breadth_pct: float | None) -> str:
    if not btc or breadth_pct is None:
        return "unknown"
    price, ema50, ema200 = btc.get("price"), btc.get("ema_50"), btc.get("ema_200") or btc.get("ema_100")
    if not price or not ema50 or not ema200:
        return "unknown"
    up = price > ema200 and ema50 > ema200
    down = price < ema200 and ema50 < ema200
    if up and breadth_pct >= 55:
        return "risk_on"
    if down and breadth_pct <= 40:
        return "risk_off"
    return "neutral"


def _fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{v:+.1f}%".replace(".", ",")


def deterministic_summary(
    market: dict[str, Any], candidates: list[dict[str, Any]], counts: dict[str, int]
) -> str:
    dom = market.get("btc_dominance_pct")
    breadth = market.get("breadth_pct")
    dom_s = "—" if dom is None else f"{dom:.1f}%".replace(".", ",")
    breadth_s = "—" if breadth is None else f"{breadth:.0f}%"
    lines = [
        f"Κλίμα αγοράς: {REGIME_EL.get(market.get('regime', 'unknown'), 'άγνωστο')}.",
        f"Συνολική κεφαλαιοποίηση 24ω: {_fmt_pct(market.get('market_cap_change_24h_pct'))} · "
        f"Κυριαρχία BTC: {dom_s} · Νομίσματα πάνω από τον EMA50: {breadth_s}.",
        f"Σαρώθηκαν {counts['universe']} νομίσματα, πέρασαν τα φίλτρα {counts['passed']}, "
        f"αναλύθηκαν σε βάθος {counts['analysed']}.",
    ]
    trend = (market.get("btc_trend") or {}).get("state")
    if trend == "below":
        lines.append(
            "Το Bitcoin έκλεισε κάτω από τον μέσο όρο των 200 ημερών, γι' αυτό δεν βγαίνουν νέα υποψήφια. "
            "Έτσι λειτουργεί ο κανόνας της εφαρμογής: κράτα μετρητά μέχρι να ξανακλείσει πάνω του."
        )
    elif trend == "unknown":
        lines.append("Η τάση του Bitcoin είναι άγνωστη σε αυτή τη σάρωση: δεν βγαίνουν νέα υποψήφια.")
    if counts.get("analysed", 0) == 0:
        lines.append(
            "Η τεχνική ανάλυση δεν μπόρεσε να γίνει (λείπουν δεδομένα τιμών). "
            "Δεν υπάρχει αποτέλεσμα σε αυτή τη σάρωση: δεν σημαίνει ότι η αγορά δεν έχει ευκαιρίες."
        )
        lines.append("Μόνο τεχνική ανάλυση και φίλτρα: δεν είναι πρόταση αγοράς.")
        return "\n".join(lines)
    if candidates:
        names = ", ".join(f"{c['symbol']} ({c['technical_score']})" for c in candidates[:5])
        lines.append(f"Υποψήφια για περαιτέρω έρευνα (τεχνικό σκορ): {names}.")
    elif trend not in ("below", "unknown"):
        lines.append(
            "Κανένα νόμισμα δεν πέρασε όλους τους ελέγχους. Αυτό είναι αποδεκτό αποτέλεσμα: κράτα μετρητά."
        )
    lines.append("Μόνο τεχνική ανάλυση και φίλτρα: δεν είναι πρόταση αγοράς.")
    return "\n".join(lines)


SYSTEM_PROMPT = (
    "Είσαι αναλυτής αγοράς κρυπτονομισμάτων για το GoldSeeker. Γράφεις στα ελληνικά, 4-6 σύντομες προτάσεις. "
    "Χρησιμοποιείς ΜΟΝΟ τα δεδομένα JSON που σου δίνονται. Δεν προσθέτεις αριθμούς, ειδήσεις ή προβλέψεις "
    "που δεν υπάρχουν στα δεδομένα. Δεν δίνεις εντολές αγοράς ή πώλησης και δεν υπόσχεσαι κέρδη. "
    "Αν λείπουν δεδομένα, το λες."
)


def narrate(llm: LLMProvider | None, facts: dict[str, Any]) -> tuple[str | None, str | None]:
    """Optional LLM rephrasing of the computed facts. Returns (text, source) or (None, None)."""
    if llm is None:
        return None, None
    try:
        res = llm.complete(SYSTEM_PROMPT, "Δεδομένα:\n" + json.dumps(facts, ensure_ascii=False, default=str))
    except LLMUnavailable:
        return None, None
    return res.text, f"{res.provider}:{res.model}"
