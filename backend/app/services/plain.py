# ruff: noqa: E501
"""«Με μια ματιά»: what the research numbers of one coin mean, in everyday words.

Only sentences about what was measured, never a forecast and never an instruction. A number that is
missing gives no sentence.
"""

from __future__ import annotations

from math import sqrt
from typing import Any

from app.models import AssetAssessment
from app.services.filters import REASON_EL

STATUS_MEANS = {
    "AVOID": ("bad", "Η έρευνα λέει «Αποφυγή»: η εικόνα της τιμής είναι αδύναμη τώρα."),
    "HIGH RISK": ("bad", "Η έρευνα λέει «Υψηλό ρίσκο»: κάτι σοβαρό μπορεί να πάει στραβά, όσο καλό κι αν δείχνει το σκορ."),
    "WAIT FOR CONFIRMATION": ("mid", "Η έρευνα λέει «Αναμονή»: η τιμή δείχνει δύναμη, αλλά δεν υπάρχουν αρκετά στοιχεία."),
    "HOLD / MONITOR": ("mid", "Η έρευνα λέει «Παρακολούθηση»: ούτε αρκετά καλό ούτε αρκετά κακό για να ξεχωρίσει."),
    "POTENTIAL OPPORTUNITY": ("good", "Η έρευνα το ξεχωρίζει ως «Πιθανή ευκαιρία». Είναι ένδειξη, όχι σιγουριά."),
    "STRONG RESEARCH CANDIDATE": ("good", "Η έρευνα το βρίσκει ισχυρό σε όλους τους παράγοντες. Είναι ένδειξη, όχι σιγουριά."),
}
QUIET, WILD = 2.5, 6.0  # usual daily move, in percent


def _n(v: float, digits: int = 0) -> str:
    return f"{v:.{digits}f}".replace(".", ",")


def glance(a: AssetAssessment) -> list[dict[str, str]]:
    t: dict[str, Any] = a.technical or {}
    out: list[dict[str, str]] = []

    def say(tone: str, text: str) -> None:
        out.append({"tone": tone, "text": text})

    if a.stage == "filtered" and t.get("sufficient_data"):
        why = "; ".join(REASON_EL.get(r, r) for r in a.reasons or [] if r != "own_coin" and r not in (t.get("flags") or []))
        say("bad" if why else "mid", "Αναλύεται σε κάθε σάρωση επειδή είναι δικό σου νόμισμα." + (f" Δεν πέρασε τα φίλτρα: {why}." if why else " Ο όγκος του είναι μικρός για τα σήματα της εφαρμογής."))
    elif a.stage == "filtered":
        why = "; ".join(REASON_EL.get(r, r) for r in a.reasons or [])
        say("mid" if a.reasons == ["below_analysis_cap"] else "bad", f"Η έρευνα δεν το ανέλυσε. Λόγος: {why or 'άγνωστος'}.")
        return out
    if a.status in STATUS_MEANS:
        say(*STATUS_MEANS[a.status])
    if not t.get("sufficient_data"):
        say("mid", "Έχει λίγο ιστορικό τιμών, οπότε δεν μπορεί να κριθεί σωστά ακόμα.")
        return out

    price, long, mid = t.get("price"), t.get("ema_200"), t.get("ema_50")
    if price and long:
        gap = abs(price / long - 1) * 100
        if price > long:
            say("good", f"Μεγάλη εικόνα: ανοδική. Η τιμή είναι {_n(gap)}% πάνω από τον μέσο όρο των 200 ημερών.")
        else:
            say("bad", f"Μεγάλη εικόνα: πτωτική. Η τιμή είναι {_n(gap)}% κάτω από τον μέσο όρο των 200 ημερών.")
        if mid and (price > mid) != (price > long):
            say("mid", "Τις τελευταίες εβδομάδες κάνει το αντίθετο: " + ("ανεβαίνει, χωρίς να έχει αλλάξει ακόμα η μεγάλη εικόνα." if price > mid else "πέφτει μέσα σε ανοδική τάση."))
    year = t.get("volatility_annual_pct")
    move = t.get("atr_pct") or (year / sqrt(365) if year else None)
    if move:
        say("good" if move <= QUIET else "bad" if move >= WILD else "mid",
            f"Πόσο κουνιέται: περίπου {_n(move, 1)}% μέσα σε μια συνηθισμένη ημέρα. Τα 100 € μπορεί να γίνουν {_n(100 - move)} ή {_n(100 + move)} ως το βράδυ.")
    fall = t.get("max_drawdown_90d_pct")
    if fall and fall >= 10:
        say("bad" if fall >= 30 else "mid", f"Τους τελευταίους 3 μήνες όποιος αγόρασε στην κορυφή είδε το ποσό του να πέφτει έως {_n(fall)}%.")
    rsi = t.get("rsi_14")
    if rsi is not None and (rsi >= 70 or rsi <= 30):
        say("mid", "Ανέβηκε πολύ γρήγορα τις τελευταίες ημέρες, και συχνά ακολουθεί ανάσα." if rsi >= 70 else "Έπεσε πολύ γρήγορα τις τελευταίες ημέρες. Αυτό δεν σημαίνει ότι σταμάτησε να πέφτει.")
    if a.venue_available is False:
        say("bad", "Δεν υπάρχει στην πλατφόρμα αγοράς σου.")
    return out
