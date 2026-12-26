# ruff: noqa: E501
"""Phase 4 multi-factor scoring with risk vetoes (agent F's numeric core).

Five factors, each 0-100 or None when unknown (never guessed):
  technical    - the Phase 2 technical score
  liquidity    - 24h volume and live order-book spread
  fundamentals - deductions for tokenomics / TVL / code red flags
  news         - deductions for risk headlines of the last 72 hours
  regime       - the market climate (risk-on / neutral / risk-off)

The composite is the weighted mean over the KNOWN factors; `coverage` says how much of the
total weight was known. A veto overrides any score. STRONG RESEARCH CANDIDATE and POTENTIAL
OPPORTUNITY need fundamentals and news to be known: without them an asset stays at WAIT FOR
CONFIRMATION. These statuses are research labels, never buy orders.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.services.app_settings import get_setting, set_setting

FACTORS = ("technical", "liquidity", "fundamentals", "news", "regime")
DEFAULT_WEIGHTS: dict[str, int] = {"technical": 35, "liquidity": 20, "fundamentals": 25, "news": 10, "regime": 10}
WEIGHTS_KEY = "scoring.weights"
MAX_WEIGHT = 60
MIN_TECHNICAL_WEIGHT = 10

STRONG_MIN = 75
POTENTIAL_MIN = 62
STRONG_MIN_COVERAGE = 1.0
POTENTIAL_MIN_COVERAGE = 0.9
MIN_DATA_QUALITY = 50

VOLUME_FLOOR_EUR = 5e6
VOLUME_FULL_EUR = 1e8
SPREAD_FULL_PCT = 0.05
SPREAD_ZERO_PCT = 0.5

FUNDAMENTAL_DEDUCTIONS = {"dilution": 25, "inflation": 20, "unlock_soon": 10, "tvl_drop": 25, "code_stale": 15, "past_hack": 20}
FUNDAMENTAL_VETOES = {"tvl_collapse", "code_archived", "recent_hack"}
NEWS_WARNING_DEDUCTION = 30
REGIME_POINTS = {"risk_on": 100, "neutral": 60, "risk_off": 25}
TECHNICAL_VETO_FLAGS = {"pump", "overextended", "extreme_volatility", "downtrend"}

FACTOR_EL = {
    "technical": "Τεχνική εικόνα",
    "liquidity": "Ρευστότητα",
    "fundamentals": "Θεμελιώδη",
    "news": "Ειδήσεις ρίσκου",
    "regime": "Κλίμα αγοράς",
}

VETO_EL = {
    "technical_high_risk": "Τεχνικό σήμα υψηλού ρίσκου (απότομη άνοδος, υπερέκταση, ακραία μεταβλητότητα ή πτωτική τάση)",
    "not_on_venue": "Δεν διατίθεται στην πλατφόρμα σου",
    "wide_spread": "Μεγάλο spread: η πραγματική τιμή αγοράς θα είναι χειρότερη",
    "low_data_quality": "Χαμηλή ποιότητα δεδομένων",
    "tvl_collapse": "Κατάρρευση κλειδωμένης αξίας (TVL)",
    "code_archived": "Το αποθετήριο κώδικα είναι αρχειοθετημένο",
    "recent_hack": "Σοβαρή παραβίαση ασφάλειας τους τελευταίους 3 μήνες",
}


class WeightsError(ValueError):
    pass


def get_weights(db: Session) -> dict[str, int]:
    stored = get_setting(db, WEIGHTS_KEY)
    if isinstance(stored, dict) and set(stored) == set(FACTORS):
        try:
            return {k: int(stored[k]) for k in FACTORS}
        except (TypeError, ValueError):
            pass
    return dict(DEFAULT_WEIGHTS)


def validate_weights(w: dict[str, Any]) -> dict[str, int]:
    if set(w) != set(FACTORS):
        raise WeightsError("Χρειάζονται βάρη και για τους 5 παράγοντες")
    out: dict[str, int] = {}
    for k in FACTORS:
        v = w[k]
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= MAX_WEIGHT:
            raise WeightsError(f"Κάθε βάρος πρέπει να είναι ακέραιος από 0 έως {MAX_WEIGHT}")
        out[k] = v
    if sum(out.values()) != 100:
        raise WeightsError("Τα βάρη πρέπει να αθροίζουν 100")
    if out["technical"] < MIN_TECHNICAL_WEIGHT:
        raise WeightsError(f"Η τεχνική εικόνα χρειάζεται βάρος τουλάχιστον {MIN_TECHNICAL_WEIGHT}")
    return out


def set_weights(db: Session, w: dict[str, Any]) -> dict[str, int]:
    """Caller audits and commits. Weights can never switch off a veto."""
    clean = validate_weights(w)
    set_setting(db, WEIGHTS_KEY, clean)
    return clean


# ---------------- factors ----------------


def liquidity_score(volume_24h_eur: float | None, spread_pct: float | None) -> int | None:
    if volume_24h_eur is None or spread_pct is None:
        return None
    if volume_24h_eur <= VOLUME_FLOOR_EUR:
        vol = 0.0
    elif volume_24h_eur >= VOLUME_FULL_EUR:
        vol = 100.0
    else:
        vol = 100 * math.log(volume_24h_eur / VOLUME_FLOOR_EUR) / math.log(VOLUME_FULL_EUR / VOLUME_FLOOR_EUR)
    if spread_pct <= SPREAD_FULL_PCT:
        spr = 100.0
    elif spread_pct >= SPREAD_ZERO_PCT:
        spr = 0.0
    else:
        spr = 100 * (SPREAD_ZERO_PCT - spread_pct) / (SPREAD_ZERO_PCT - SPREAD_FULL_PCT)
    return round(0.6 * vol + 0.4 * spr)


def fundamentals_score(red_flags: list[dict[str, str]] | None) -> tuple[int | None, list[str], list[str]]:
    """(score, vetoes, warnings) from the non-news red flags. None flags = fundamentals unknown."""
    if red_flags is None:
        return None, [], []
    score, vetoes, warnings = 100, [], []
    for f in red_flags:
        code = f["code"]
        if code.startswith("news_"):
            continue
        if code in FUNDAMENTAL_VETOES:
            vetoes.append(code)
        elif code in FUNDAMENTAL_DEDUCTIONS:
            score -= FUNDAMENTAL_DEDUCTIONS[code]
            warnings.append(code)
    return (0 if vetoes else max(0, score)), vetoes, warnings


def news_score(news_flags: list[tuple[str, str]] | None) -> tuple[int | None, list[str], list[str]]:
    """news_flags: (code, severity) of recent risk headlines; None = news not fetched recently."""
    if news_flags is None:
        return None, [], []
    vetoes = sorted({c for c, sev in news_flags if sev == "critical"})
    warnings = sorted({c for c, sev in news_flags if sev != "critical"})
    if vetoes:
        return 0, [f"critical_news:{c}" for c in vetoes], warnings
    return max(0, 100 - NEWS_WARNING_DEDUCTION * len(warnings)), [], warnings


# ---------------- evaluation ----------------


@dataclass
class Evaluation:
    factors: dict[str, int | None]
    weights: dict[str, int]
    composite: int | None
    coverage: float
    vetoes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    status: str = "WAIT FOR CONFIRMATION"
    status_reason: str = ""
    thresholds: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate(
    *,
    technical_status: str | None,
    technical_score: int | None,
    technical_flags: list[str],
    volume_24h_eur: float | None,
    spread_pct: float | None,
    data_quality: int | None,
    venue_available: bool | None,
    regime: str | None,
    fundamentals_flags: list[dict[str, str]] | None,
    news_flags: list[tuple[str, str]] | None,
    weights: dict[str, int],
    max_spread_pct: float = SPREAD_ZERO_PCT,
) -> Evaluation:
    f_score, f_vetoes, f_warn = fundamentals_score(fundamentals_flags)
    n_score, n_vetoes, n_warn = news_score(news_flags)
    factors: dict[str, int | None] = {
        "technical": technical_score,
        "liquidity": liquidity_score(volume_24h_eur, spread_pct),
        "fundamentals": f_score,
        "news": n_score,
        "regime": REGIME_POINTS.get(regime or ""),
    }
    total_w = sum(weights.values()) or 1
    known_w = sum(weights[k] for k, v in factors.items() if v is not None)
    composite = (
        round(sum(weights[k] * v for k, v in factors.items() if v is not None) / known_w) if known_w else None
    )
    coverage = round(known_w / total_w, 3)

    vetoes: list[str] = []
    if TECHNICAL_VETO_FLAGS & set(technical_flags):
        vetoes.append("technical_high_risk")
    if venue_available is False:
        vetoes.append("not_on_venue")
    if spread_pct is not None and spread_pct > max_spread_pct:
        vetoes.append("wide_spread")
    if data_quality is not None and data_quality < MIN_DATA_QUALITY:
        vetoes.append("low_data_quality")
    vetoes += f_vetoes + n_vetoes
    warnings = f_warn + [f"news_{c}" for c in n_warn]

    ev = Evaluation(
        factors=factors,
        weights=dict(weights),
        composite=composite,
        coverage=coverage,
        vetoes=vetoes,
        warnings=warnings,
        thresholds={
            "strong_min": STRONG_MIN,
            "potential_min": POTENTIAL_MIN,
            "strong_min_coverage": STRONG_MIN_COVERAGE,
            "potential_min_coverage": POTENTIAL_MIN_COVERAGE,
        },
    )
    base = technical_status or "INSUFFICIENT DATA"
    if vetoes:
        ev.status, ev.status_reason = "HIGH RISK", "veto"
    elif base != "WAIT FOR CONFIRMATION":
        ev.status, ev.status_reason = base, "technical_status"
    elif factors["fundamentals"] is None or factors["news"] is None:
        ev.status, ev.status_reason = base, "needs_fundamentals_and_news"
    elif (
        composite is not None
        and composite >= STRONG_MIN
        and coverage >= STRONG_MIN_COVERAGE
        and regime != "risk_off"
        and len(warnings) <= 1
    ):
        ev.status, ev.status_reason = "STRONG RESEARCH CANDIDATE", "all_factors_strong"
    elif composite is not None and composite >= POTENTIAL_MIN and coverage >= POTENTIAL_MIN_COVERAGE:
        ev.status, ev.status_reason = "POTENTIAL OPPORTUNITY", "multi_factor"
    else:
        ev.status, ev.status_reason = base, "score_below_threshold"
    return ev


STATUS_REASON_EL = {
    "veto": "Βρέθηκε σοβαρό ρίσκο: το αποκλείει όσο ψηλό σκορ κι αν έχει.",
    "technical_status": "Η τεχνική εικόνα δεν επιτρέπει αναβάθμιση.",
    "needs_fundamentals_and_news": "Λείπουν θεμελιώδη ή πρόσφατες ειδήσεις: δεν αναβαθμίζεται χωρίς αυτά.",
    "all_factors_strong": "Όλοι οι παράγοντες είναι γνωστοί και ισχυροί, χωρίς λόγο αποκλεισμού.",
    "multi_factor": "Περνά το όριο του σκορ με επαρκή κάλυψη δεδομένων, χωρίς λόγο αποκλεισμού.",
    "followed": "Υπολογίζεται επειδή είναι δικό σου νόμισμα. Δεν είναι σήμα και δεν αναβαθμίζει την κατάσταση.",
    "score_below_threshold": "Το συνολικό σκορ δεν φτάνει το όριο για αναβάθμιση.",
}


def veto_label(code: str) -> str:
    if code.startswith("critical_news:"):
        from app.services import news

        c = code.split(":", 1)[1]
        return f"Κρίσιμη είδηση: {news.RISK_LABEL.get(c, c)}"
    return VETO_EL.get(code, code)


WARNING_EL = {
    "dilution": "Μεγάλο μέρος της προσφοράς δεν κυκλοφορεί ακόμα (μελλοντική αραίωση)",
    "inflation": "Γρήγορη αύξηση κυκλοφορούσας προσφοράς",
    "unlock_soon": "Σε λίγες ημέρες συνήθως μπαίνουν νέα νομίσματα στην κυκλοφορία",
    "tvl_drop": "Πτώση κλειδωμένης αξίας (TVL)",
    "code_stale": "Ο κώδικας δεν έχει αλλάξει για μήνες",
    "past_hack": "Παραβίαση ασφάλειας τον τελευταίο χρόνο",
}


def warning_label(code: str) -> str:
    if code.startswith("news_"):
        from app.services import news

        c = code[5:]
        return f"Είδηση: {news.RISK_LABEL.get(c, c)}"
    return WARNING_EL.get(code, code)


def explain(ev: dict[str, Any] | None) -> dict[str, Any] | None:
    """Evaluation as stored + Greek labels for the UI."""
    if not ev:
        return None
    return {
        **ev,
        "factor_labels": FACTOR_EL,
        "vetoes_el": [veto_label(v) for v in ev.get("vetoes", [])],
        "warnings_el": [warning_label(w) for w in ev.get("warnings", [])],
        "status_reason_el": STATUS_REASON_EL.get(ev.get("status_reason", ""), ""),
    }
