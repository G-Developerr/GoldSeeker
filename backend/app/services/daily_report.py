# ruff: noqa: E501
"""The daily report: what the research found, and what changed since the previous report.

Built once per Europe/Athens day (after the chosen hour) from the latest finished research cycle.
Market facts only: the owner's own reminders are computed when the page is opened (`personal`).
Everything comes from stored cycles and headlines: unknown stays unknown, nothing is invented.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.timeutil import athens_local, athens_to_utc
from app.models import AssetAssessment, DailyReport, NewsItem, ResearchCycle, User
from app.providers.rss import FEED_LABEL
from app.services import news as news_svc
from app.services import scoring
from app.services.app_settings import get_setting, set_setting

ENGINE_VERSION = "1.1.0"
HOUR_KEY = "daily_report_hour"
DEFAULT_HOUR = 8
SCORE_CHANGE = 5
STALE_CYCLE = timedelta(hours=26)

STATUS_EL = {
    "WAIT FOR CONFIRMATION": "Αναμονή επιβεβαίωσης",
    "POTENTIAL OPPORTUNITY": "Πιθανή ευκαιρία",
    "STRONG RESEARCH CANDIDATE": "Ισχυρός υποψήφιος",
    "HOLD / MONITOR": "Παρακολούθηση",
    "AVOID": "Αποφυγή",
    "HIGH RISK": "Υψηλό ρίσκο",
    "INSUFFICIENT DATA": "Ανεπαρκή δεδομένα",
}
REGIME_EL = {"risk_on": "θετικό", "neutral": "ουδέτερο", "risk_off": "αρνητικό", "unknown": "άγνωστο"}
UPGRADED = ("POTENTIAL OPPORTUNITY", "STRONG RESEARCH CANDIDATE")


def report_hour(db: Session) -> int:
    v = get_setting(db, HOUR_KEY, DEFAULT_HOUR)
    return v if isinstance(v, int) and 0 <= v <= 23 else DEFAULT_HOUR


def set_report_hour(db: Session, hour: int) -> None:
    if not 0 <= hour <= 23:
        raise ValueError("Η ώρα πρέπει να είναι από 0 έως 23")
    set_setting(db, HOUR_KEY, hour)
    db.flush()


def athens_day(now: datetime) -> date:
    return athens_local(now).date()


def _done():  # type: ignore[no-untyped-def]
    return ResearchCycle.status.in_(("completed", "partial"))


def _iso(dt: datetime | None) -> str | None:
    """Stored in JSON: ISO 8601 UTC, like the rest of the API."""
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z") if dt else None


def _st(s: str | None) -> str:
    return STATUS_EL.get(s or "", s or "άγνωστη")


def _cand(a: AssetAssessment) -> dict[str, Any]:
    t = a.technical or {}
    ev = a.evaluation or {}
    return {
        "coingecko_id": a.coingecko_id,
        "symbol": a.symbol,
        "name": a.name,
        "status": a.status,
        "composite_score": a.composite_score,
        "technical_score": a.technical_score,
        "price_eur": a.price_eur,
        "change_24h_pct": a.change_24h_pct,
        "change_7d_pct": a.change_7d_pct,
        "support_eur": t.get("support_eur"),
        "resistance_eur": t.get("resistance_eur"),
        "invalidation_eur": t.get("invalidation_eur"),
        "coverage": ev.get("coverage"),
        "warnings_el": [scoring.warning_label(w) for w in ev.get("warnings", [])],
    }


def _red_flags(db: Session, since: datetime) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(NewsItem).where(NewsItem.fetched_at >= since).order_by(NewsItem.id.desc()).limit(500)
    ).all()
    out = []
    for n in rows:
        if not n.flags or (n.published_at is not None and n.published_at < since):
            continue
        sev = "critical" if any(news_svc.RISK_SEVERITY.get(f) == "critical" for f in n.flags) else "warning"
        out.append({
            "id": n.id, "title": n.title, "source": n.source, "url": n.url, "published_at": _iso(n.published_at),
            "symbols": n.symbols or [], "flags": n.flags, "flags_el": [news_svc.RISK_LABEL.get(f, f) for f in n.flags],
            "severity": sev,
        })
    out.sort(key=lambda x: (x["severity"] != "critical", not x["symbols"]))
    return out[:15]


def build_data(db: Session, cycle: ResearchCycle, now: datetime) -> dict[str, Any]:
    rows = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id)).all()
    cands = sorted(
        (a for a in rows if a.stage == "candidate"),
        key=lambda a: (-(a.composite_score if a.composite_score is not None else -1), a.rank_in_cycle or 999),
    )
    vetoed = [
        {"symbol": a.symbol, "coingecko_id": a.coingecko_id,
         "vetoes_el": [scoring.veto_label(v) for v in (a.evaluation or {}).get("vetoes", [])]}
        for a in rows if (a.evaluation or {}).get("vetoes")
    ][:10]
    since = now - timedelta(hours=24)
    recent = db.scalars(select(ResearchCycle).where(ResearchCycle.started_at >= since)).all()
    m = cycle.market or {}
    statuses: dict[str, int] = {}
    for a in cands:
        statuses[a.status or "unknown"] = statuses.get(a.status or "unknown", 0) + 1
    return {
        "cycle": {
            "id": cycle.id, "started_at": _iso(cycle.started_at), "finished_at": _iso(cycle.finished_at),
            "status": cycle.status, "venue_key": cycle.venue_key, "universe_size": cycle.universe_size,
            "analysed": cycle.analysed, "candidates": cycle.candidates,
            "regime": m.get("regime"), "breadth_pct": m.get("breadth_pct"),
            "btc_trend": (m.get("btc_trend") or {}).get("state"),
            "data_warnings": cycle.data_warnings or [],
            "stale": cycle.finished_at is not None and now - cycle.finished_at > STALE_CYCLE,
        },
        "cycles_24h": {
            "total": len(recent),
            "completed": sum(c.status == "completed" for c in recent),
            "partial": sum(c.status == "partial" for c in recent),
            "failed": sum(c.status == "failed" for c in recent),
        },
        "candidates": [_cand(a) for a in cands],
        "statuses": statuses,
        "vetoed": vetoed,
        "red_flags": _red_flags(db, since),
        # Latest price of every analysed asset in the cycle: lets the next report check invalidations.
        "prices": {a.coingecko_id: a.price_eur for a in rows if a.price_eur is not None},
        "stage_of": {a.coingecko_id: [a.stage, a.status] for a in rows},
    }


def _pct(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or a == 0:
        return None
    return round((b - a) / a * 100, 2)


def build_diff(prev: dict[str, Any] | None, cur: dict[str, Any]) -> dict[str, Any]:
    if prev is None:
        return {"first": True}
    pc = {c["coingecko_id"]: c for c in prev.get("candidates", [])}
    cc = {c["coingecko_id"]: c for c in cur.get("candidates", [])}
    stage_of = cur.get("stage_of", {})
    prices = cur.get("prices", {})
    new = [{"symbol": c["symbol"], "coingecko_id": k, "status": c["status"], "composite_score": c["composite_score"]}
           for k, c in cc.items() if k not in pc]
    dropped = []
    for k, c in pc.items():
        if k in cc:
            continue
        stage, status = (stage_of.get(k) or [None, None])
        dropped.append({"symbol": c["symbol"], "coingecko_id": k, "last_status": c["status"],
                        "now_stage": stage, "now_status": status})
    status_changes, score_changes, price_moves = [], [], []
    for k, c in cc.items():
        p = pc.get(k)
        if p is None:
            continue
        if p["status"] != c["status"]:
            status_changes.append({"symbol": c["symbol"], "coingecko_id": k, "from": p["status"], "to": c["status"]})
        if p["composite_score"] is not None and c["composite_score"] is not None:
            d = c["composite_score"] - p["composite_score"]
            if abs(d) >= SCORE_CHANGE:
                score_changes.append({"symbol": c["symbol"], "coingecko_id": k, "from": p["composite_score"],
                                      "to": c["composite_score"], "delta": d})
        mv = _pct(p["price_eur"], c["price_eur"])
        if mv is not None:
            price_moves.append({"symbol": c["symbol"], "coingecko_id": k, "from": p["price_eur"], "to": c["price_eur"], "pct": mv})
    invalidated = []
    for k, p in pc.items():
        inv, price = p.get("invalidation_eur"), prices.get(k)
        if inv and price is not None and price <= inv:
            invalidated.append({"symbol": p["symbol"], "coingecko_id": k, "invalidation_eur": inv, "price_eur": price})
    pr, cr = (prev.get("cycle") or {}).get("regime"), (cur.get("cycle") or {}).get("regime")
    old_flags = {f["id"] for f in prev.get("red_flags", [])}
    return {
        "first": False,
        "new": new,
        "dropped": dropped,
        "status_changes": status_changes,
        "score_changes": sorted(score_changes, key=lambda x: -abs(x["delta"])),
        "price_moves": sorted(price_moves, key=lambda x: -abs(x["pct"])),
        "invalidated": invalidated,
        "regime": {"from": pr, "to": cr} if pr != cr else None,
        "new_red_flags": sum(1 for f in cur.get("red_flags", []) if f["id"] not in old_flags),
    }


def headlines(data: dict[str, Any], diff: dict[str, Any]) -> list[str]:
    """Plain Greek sentences, built only from the stored facts."""
    out: list[str] = []
    cyc = data["cycle"]
    if cyc.get("stale"):
        out.append("Προσοχή: η τελευταία σάρωση έγινε πριν από περισσότερες από 26 ώρες. Το GoldSeeker ήταν κλειστό, ή ο υπολογιστής σε αναστολή;")
    cands = data["candidates"]
    up = [c["symbol"] for c in cands if c["status"] in UPGRADED]
    if cands:
        out.append(f"{len(cands)} {'νόμισμα ξεχώρισε' if len(cands) == 1 else 'νομίσματα ξεχώρισαν'}" + (f", και από αυτά πέρασαν όλους τους ελέγχους {len(up)}: {', '.join(up)}." if up else ", κανένα όμως δεν πέρασε ακόμα όλους τους ελέγχους."))
    elif cyc.get("btc_trend") == "below":
        out.append("Κανένα νόμισμα για αγορά: το Bitcoin είναι κάτω από τον μέσο όρο 200 ημερών, δηλαδή σε πτωτική τάση. Η εφαρμογή περιμένει να ξαναπεράσει πάνω.")
    elif cyc.get("btc_trend") == "unknown":
        out.append("Κανένα νόμισμα για αγορά: η τάση του Bitcoin ήταν άγνωστη στην τελευταία σάρωση, και χωρίς αυτήν δεν προτείνω αγορές.")
    else:
        out.append("Κανένα νόμισμα για αγορά σήμερα: κανένα δεν πέρασε όλους τους ελέγχους.")
    if not diff.get("first"):
        if diff["new"]:
            out.append("Νέοι: " + ", ".join(x["symbol"] for x in diff["new"]) + ".")
        if diff["dropped"]:
            out.append("Έφυγαν: " + ", ".join(x["symbol"] for x in diff["dropped"]) + ".")
        for x in diff["status_changes"][:5]:
            out.append(f"{x['symbol']}: από «{_st(x['from'])}» σε «{_st(x['to'])}».")
        if diff["invalidated"]:
            out.append("Έσπασαν το κάτω όριό τους από χθες: " + ", ".join(x["symbol"] for x in diff["invalidated"]) + ".")
        if diff["regime"]:
            r = diff["regime"]
            out.append(f"Το κλίμα της αγοράς άλλαξε από {REGIME_EL.get(r['from'] or 'unknown', r['from'])} σε {REGIME_EL.get(r['to'] or 'unknown', r['to'])}.")
    else:
        out.append("Πρώτη σύνοψη: από αύριο θα βλέπεις και τι άλλαξε.")
    crit = [f for f in data["red_flags"] if f["severity"] == "critical" and f["symbols"]]
    if crit:
        syms = sorted({s for f in crit for s in f["symbols"]})
        out.append(f"Κρίσιμες ειδήσεις το τελευταίο 24ωρο για: {', '.join(syms[:8])} (δες τις κόκκινες σημαίες).")
    c24 = data["cycles_24h"]
    if c24["failed"]:
        out.append(f"{c24['failed']} από {c24['total']} σαρώσεις {'απέτυχε' if c24['failed'] == 1 else 'απέτυχαν'} το τελευταίο 24ωρο.")
    return out


def latest(db: Session, before: date | None = None) -> DailyReport | None:
    q = select(DailyReport)
    if before is not None:
        q = q.where(DailyReport.day < before)
    return db.scalars(q.order_by(DailyReport.day.desc()).limit(1)).first()


def build(db: Session, now: datetime | None = None) -> DailyReport | None:
    """Today's report (Athens day). Returns the existing one if already built; None without any cycle."""
    now = now or utcnow()
    day = athens_day(now)
    existing = db.scalar(select(DailyReport).where(DailyReport.day == day))
    if existing is not None:
        return existing
    cycle = db.scalars(
        select(ResearchCycle).where(_done(), ResearchCycle.started_at <= now)
        .order_by(ResearchCycle.started_at.desc()).limit(1)
    ).first()
    if cycle is None:
        return None
    data = build_data(db, cycle, now)
    prev = latest(db, before=day)
    diff = build_diff(prev.data if prev else None, data)
    data["headlines"] = headlines(data, diff)
    r = DailyReport(day=day, created_at=now, cycle_id=cycle.id, previous_id=prev.id if prev else None,
                    data=data, diff=diff, engine_version=ENGINE_VERSION)
    db.add(r)
    try:
        db.commit()
    except IntegrityError:  # built at the same moment elsewhere
        db.rollback()
        return db.scalar(select(DailyReport).where(DailyReport.day == day))
    return r


def hour_passed(db: Session, now: datetime) -> bool:
    return athens_local(now).hour >= report_hour(db)


def is_due(db: Session, now: datetime) -> bool:
    return hour_passed(db, now) and db.scalar(select(DailyReport.id).where(DailyReport.day == athens_day(now))) is None


def next_due_at(db: Session, now: datetime) -> datetime:
    local = athens_local(now)
    target = local.replace(hour=report_hour(db), minute=0, second=0, microsecond=0)
    if local >= target:
        target += timedelta(days=1)
    return athens_to_utc(target)


def days(db: Session, limit: int = 60) -> list[date]:
    return list(db.scalars(select(DailyReport.day).order_by(DailyReport.day.desc()).limit(limit)).all())


def out(r: DailyReport) -> dict[str, Any]:
    data = {k: v for k, v in r.data.items() if k not in ("prices", "stage_of")}
    data["red_flags"] = [{**f, "source": FEED_LABEL.get(f["source"], f["source"])} for f in data.get("red_flags", [])]
    return {
        "id": r.id,
        "day": r.day,
        "created_at": r.created_at,
        "cycle_id": r.cycle_id,
        "engine_version": r.engine_version,
        **data,
        "diff": r.diff,
        "status_labels": STATUS_EL,
    }


def personal(db: Session, user: User) -> dict[str, Any] | None:
    """The owner's reminders, computed now from the approved profile (never stored in the report)."""
    from app.services import risk  # local: risk imports a lot

    ov = risk.overview(db, user)
    if not ov["has_profile"]:
        return None
    from app.services.finance_engine import compute_summary
    from app.services.profile import get_active_profile

    p = get_active_profile(db, user)
    s = compute_summary(p) if p else None
    lines = []
    if s is not None and not s.real_money_allowed:
        lines.append("Φάση αποθεματικού: πρώτα γεμίζει το αποθεματικό έκτακτης ανάγκης. Μόνο paper trading.")
    if s is not None and s.emergency_gap and s.emergency_gap > 0:
        lines.append(f"Λείπουν {eur(s.emergency_gap)} για το αποθεματικό" + (f" (περίπου {s.months_to_full_reserve} μήνες)." if s.months_to_full_reserve else "."))
    if ov["real_money_allowed"]:
        lines.append(f"Μπορείς να βάλεις ακόμα έως {eur(ov['budget_left_eur'])} αυτόν τον μήνα.")
        lines.append(f"Περιθώριο ζημιάς του μήνα: {eur(ov['monthly_loss_left_eur'])}.")
    for c in ov["checks"]:
        if c["state"] == "blocked":
            lines.append(f"Στο όριο: {c['label']}.")
    return {"lines": lines, "phase": ov["phase"], "real_money_allowed": ov["real_money_allowed"],
            "checks": [c for c in ov["checks"] if c["state"] in ("warn", "blocked")]}
