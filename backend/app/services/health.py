# ruff: noqa: E501
"""Phase 7: System Health. Is everything working, and since when not?

Each check: key, title, status (ok | warning | critical | unknown), a Greek detail line and
the time it refers to. The page's overall status is the worst of them. Nothing here calls an
external service: it reads what the app already recorded (cycles, provider status, jobs,
backups), plus the local disk and database size.
"""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import sqlite_file, utcnow
from app.core.device import on_phone
from app.models import (
    Notification,
    ProviderBudget,
    ProviderStatus,
    ResearchCycle,
    SignalOutcome,
    SpendRequest,
    Venue,
)
from app.providers.futures import closed_here
from app.services import backups, jobs, outcomes, spend_guard

ORDER = {"ok": 0, "unknown": 1, "warning": 2, "critical": 3}
WEEK = timedelta(days=7)
STARTED_AT = utcnow()  # process start (uptime)
GB = 1024**3


def _check(key: str, title: str, status: str, detail: str, at: datetime | None = None, link: str | None = None) -> dict[str, Any]:
    return {"key": key, "title": title, "status": status, "detail": detail, "at": at, "link": link}


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _ago(now: datetime, t: datetime) -> str:
    s = max(0, int((now - t).total_seconds()))
    if s < 90:
        return "μόλις τώρα"
    if s < 5400:
        n, one, many = s // 60, "λεπτό", "λεπτά"
    elif s < 2 * 86400:
        n, one, many = s // 3600, "ώρα", "ώρες"
    else:
        n, one, many = s // 86400, "ημέρα", "ημέρες"
    return f"πριν από {n} {one if n == 1 else many}"


def _size(n: int | None) -> str:
    if n is None:
        return "άγνωστο"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024  # type: ignore[assignment]
    return f"{n} B"


def db_size(db: Session) -> int | None:
    try:
        p = sqlite_file(get_settings().database_url)
        if p is not None:
            return sum(f.stat().st_size for f in (p, Path(f"{p}-wal")) if f.exists())
        if db.get_bind().dialect.name == "postgresql":
            return int(db.scalar(text("SELECT pg_database_size(current_database())")) or 0)
    except Exception:  # noqa: BLE001
        db.rollback()
    return None


def check_database(db: Session) -> dict[str, Any]:
    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db.rollback()
        return _check("database", "Βάση δεδομένων", "critical", "Η βάση δεν απαντά.")
    name = db.get_bind().dialect.name
    kind = f"SQLite (αρχείο σε {'αυτό το κινητό' if on_phone() else 'αυτόν τον υπολογιστή'})" if name == "sqlite" else "PostgreSQL" if name == "postgresql" else name
    return _check("database", "Βάση δεδομένων", "ok", f"{kind} · μέγεθος {_size(db_size(db))}")


def check_disk(folder: str) -> dict[str, Any]:
    p = Path(folder)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        u = shutil.disk_usage(p)
    except OSError:
        return _check("disk", "Ελεύθερος χώρος", "unknown", "Δεν διαβάστηκε ο χώρος του δίσκου.")
    free_gb = u.free / GB
    status = "critical" if u.free < 0.2 * GB else "warning" if u.free < 1 * GB else "ok"
    return _check("disk", "Ελεύθερος χώρος", status, f"{free_gb:.1f}".replace(".", ",") + f" GB ελεύθερα από {u.total / GB:.0f} GB (δίσκος των backups)")


def check_research(db: Session, now: datetime) -> list[dict[str, Any]]:
    s = get_settings()
    every = timedelta(hours=s.research_interval_hours)
    last_ok = db.scalars(select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial")))
                         .order_by(ResearchCycle.started_at.desc()).limit(1)).first()
    running = db.scalars(select(ResearchCycle).where(ResearchCycle.status == "running").limit(1)).first()
    out = []
    if not s.research_scheduler_enabled and not on_phone():
        out.append(_check("research", "Κύκλος έρευνας", "warning", "Ο αυτόματος κύκλος είναι κλειστός σε αυτή την εγκατάσταση.", link="/research"))
    elif last_ok is None:
        out.append(_check("research", "Κύκλος έρευνας", "unknown" if running else "warning",
                          "Ο πρώτος κύκλος τρέχει τώρα." if running else "Δεν έχει ολοκληρωθεί ακόμα κανένας κύκλος.", link="/research"))
    else:
        age = now - (last_ok.finished_at or last_ok.started_at)
        status = "critical" if age > every * 6 and not on_phone() else "warning" if age > every * 2 + timedelta(minutes=30) else "ok"
        extra, link = " · μερικά δεδομένα" if last_ok.status == "partial" else "", "/research"
        only = (last_ok.data_warnings or [None])[0] if len(last_ok.data_warnings or []) == 1 else None
        if only and only.startswith("venue_listing_unknown:"):
            # Nothing is broken: some platforms do not publish what they sell, so the owner gives the list once.
            names = db.scalars(select(Venue.name).where(Venue.key.in_(only.split(":", 1)[1].split(",")))).all()
            extra, link = f" · δεν ξέρω ποια νομίσματα έχει: {', '.join(names) or 'η πλατφόρμα σου'}. Βάλε τη λίστα μία φορά στις Πλατφόρμες Αγοράς", "/venues"
        out.append(_check("research", "Κύκλος έρευνας", status,
                          f"Τελευταίος επιτυχημένος {_ago(now, last_ok.finished_at or last_ok.started_at)}{extra}" + (" · τρέχει νέος τώρα" if running else ""),
                          last_ok.finished_at or last_ok.started_at, link))
    rows = db.execute(select(ResearchCycle.status, func.count()).where(ResearchCycle.started_at >= now - WEEK)
                      .group_by(ResearchCycle.status)).all()
    by = {k: v for k, v in rows}
    total = sum(by.values())
    failed = by.get("failed", 0)
    status = "ok" if total == 0 or failed == 0 else "critical" if failed / total > 0.5 else "warning"
    out.append(_check("research_week", "Κύκλοι 7 ημερών", status if total else "unknown",
                      f"{_count(total, 'κύκλος', 'κύκλοι')}: {_count(by.get('completed', 0), 'πλήρης', 'πλήρεις')}, {by.get('partial', 0)} με μερικά δεδομένα, {_count(failed, 'απέτυχε', 'απέτυχαν')}" if total else "Κανένας κύκλος τις τελευταίες 7 ημέρες.",
                      link="/research"))
    return out


def check_providers(db: Session, now: datetime) -> dict[str, Any]:
    rows = db.scalars(select(ProviderStatus)).all()
    if not rows:
        return _check("providers", "Πηγές δεδομένων", "unknown", "Καμία κλήση ακόμα.", link="/data-sources")
    rows = [r for r in rows if not closed_here(r.provider_key, r.last_error if r.consecutive_failures else None)]
    failing = [r for r in rows if (r.consecutive_failures or 0) >= 3]
    # Several sources are called only on demand: old but unasked is not a problem. A source needs
    # attention when its latest call failed and it has not answered for two days.
    stale = [r for r in rows if r.consecutive_failures and (r.last_success_at is None or now - r.last_success_at > timedelta(days=2))]
    if failing:
        names = ", ".join(r.provider_key for r in failing[:4])
        return _check("providers", "Πηγές δεδομένων", "warning", f"Αποτυγχάνουν συνεχόμενα: {names}", link="/data-sources")
    if stale:
        names = ", ".join(r.provider_key for r in stale[:4])
        return _check("providers", "Πηγές δεδομένων", "warning", f"Χωρίς επιτυχία πάνω από 2 ημέρες: {names}", link="/data-sources")
    return _check("providers", "Πηγές δεδομένων", "ok", f"{len(rows)} πηγές χωρίς πρόβλημα στην τελευταία τους κλήση." if not any(r.consecutive_failures for r in rows)
                  else f"{len(rows)} πηγές, καμία με συνεχόμενες αποτυχίες.", link="/data-sources")


def check_jobs(db: Session) -> dict[str, Any]:
    bad = [j for j in jobs.status_list(db) if j["consecutive_failures"]]
    if not bad:
        return _check("jobs", "Εργασίες στο παρασκήνιο", "ok", "Καμία εργασία δεν αποτυγχάνει.")
    worst = max(bad, key=lambda j: j["consecutive_failures"])
    status = "critical" if worst["consecutive_failures"] >= 5 else "warning"
    names = ", ".join(j["title"] for j in bad[:3])
    return _check("jobs", "Εργασίες στο παρασκήνιο", status, f"Αποτυγχάνουν: {names}", worst["last_failure_at"])


def check_backups(db: Session, now: datetime) -> list[dict[str, Any]]:
    cfg = backups.config(db)
    every = backups.SCHEDULES[cfg["schedule"]]
    ov = backups.overview(db, now)
    last, drill = ov["last_backup"], ov["last_drill"]
    out = []
    if last is None:
        out.append(_check("backup", "Backups", "warning" if every is None else "unknown",
                          "Τα αυτόματα backups είναι κλειστά και δεν υπάρχει κανένα." if every is None else "Το πρώτο backup γίνεται μέσα στο επόμενο λεπτό.",
                          link="/security#backups"))
    else:
        age = now - last["started_at"]
        limit = (every or timedelta(days=7)) * 1.5 + timedelta(hours=1)
        status = "critical" if age > limit * 4 else "warning" if age > limit or every is None else "ok"
        detail = f"Τελευταίο {_ago(now, last['started_at'])} · {_size(last['size_bytes'])} · κρατάμε {cfg['keep']}"
        if every is None:
            detail += " · τα αυτόματα backups είναι κλειστά"
        out.append(_check("backup", "Backups", status, detail, last["started_at"], "/security#backups"))
    if drill is None:
        out.append(_check("drill", "Δοκιμή επαναφοράς", "unknown", "Γίνεται αυτόματα μετά το πρώτο backup.", link="/security#backups"))
    elif drill["status"] == "running":
        out.append(_check("drill", "Δοκιμή επαναφοράς", "unknown", f"Ξεκίνησε {_ago(now, drill['started_at'])} και δεν έχει τελειώσει.", drill["started_at"], "/security#backups"))
    elif drill["status"] != "ok":
        out.append(_check("drill", "Δοκιμή επαναφοράς", "critical", f"Απέτυχε {_ago(now, drill['started_at'])}: {drill['error']}", drill["started_at"], "/security#backups"))
    else:
        age = now - drill["started_at"]
        status = "warning" if age > backups.DRILL_EVERY * 2 else "ok"
        d = drill.get("detail") or {}
        out.append(_check("drill", "Δοκιμή επαναφοράς", status,
                          f"Πέτυχε {_ago(now, drill['started_at'])}: {drill['rows']} γραμμές σε {d.get('tables', '?')} πίνακες, τα κρυπτογραφημένα ανοίγουν",
                          drill["started_at"], "/security#backups"))
    return out


def check_notifications(db: Session, now: datetime) -> dict[str, Any]:
    rows = db.execute(select(Notification.deliveries, Notification.delivery_error).where(Notification.created_at >= now - WEEK)).all()
    # Held with an error: quiet hours are over but the channel does not answer (still retried).
    failed = sum(1 for d, err in rows if isinstance(d, dict) and ("failed" in d.values() or (err and "held" in d.values())))
    if failed:
        return _check("notifications", "Αποστολή ειδοποιήσεων", "warning", f"{_count(failed, 'ειδοποίηση δεν έφτασε', 'ειδοποιήσεις δεν έφτασαν')} σε κανάλι (κινητό, Telegram, email) τις 7 ημέρες.", link="/notifications")
    return _check("notifications", "Αποστολή ειδοποιήσεων", "ok", f"{_count(len(rows), 'ειδοποίηση', 'ειδοποιήσεις')} τις 7 ημέρες, καμία αποτυχία αποστολής.", link="/notifications")


def check_outcomes(db: Session, now: datetime) -> dict[str, Any]:
    pending = outcomes.pending_count(db, now)
    unavailable = db.scalar(select(func.count()).select_from(SignalOutcome).where(SignalOutcome.status != "done")) or 0
    done = db.scalar(select(func.count()).select_from(SignalOutcome).where(SignalOutcome.status == "done")) or 0
    status = "warning" if pending > 200 else "ok"
    return _check("outcomes", "Μετρήσεις σημάτων", status, f"{_count(done, 'μέτρηση έγινε', 'μετρήσεις έγιναν')} · {pending} σε αναμονή · {unavailable} χωρίς δεδομένα", link="/learning")


def spend(db: Session) -> dict[str, Any]:
    budgets = db.scalars(select(ProviderBudget).where(ProviderBudget.status == "active")).all()
    pending = db.scalar(select(func.count()).select_from(SpendRequest).where(SpendRequest.status == "pending")) or 0
    s = get_settings()
    return {
        "spent_this_month_eur": str(spend_guard.total_spent_this_month(db)),
        "active_budgets": len(budgets),
        "pending_requests": pending,
        "local_ai": "ενεργό (Ollama, δωρεάν)" if s.ollama_model else "κλειστό",
    }


def report(db: Session, now: datetime | None = None) -> dict[str, Any]:
    from app.api.system import APP_VERSION

    now = now or utcnow()
    cfg = backups.config(db)
    checks = [
        check_database(db),
        *check_research(db, now),
        check_providers(db, now),
        check_jobs(db),
        *([] if on_phone() else [*check_backups(db, now), check_disk(cfg["dir"])]),  # the computer keeps them
        check_outcomes(db, now),
        check_notifications(db, now),
    ]
    overall = max((c["status"] for c in checks), key=lambda s: ORDER[s])
    return {
        "status": overall,
        "checked_at": now,
        "version": APP_VERSION,
        "uptime_seconds": int((now - STARTED_AT).total_seconds()),
        "checks": checks,
        "jobs": jobs.status_list(db),
        "failures": jobs.recent_failures(db, now - WEEK),
        "spend": spend(db),
    }
