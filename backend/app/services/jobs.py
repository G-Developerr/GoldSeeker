# ruff: noqa: E501
"""Phase 7: records how each background job went (System Health page).

`run` wraps a job: success or failure goes to `job_status`, failures also to `job_failures`.
A job that touches money (paper trading, backups, portfolio) is `sensitive`: only the
exception type is kept, never its message, so no amount can end up in the log.
A job may return SKIPPED when it was not due; nothing is recorded then.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import JobFailure, JobStatus

log = logging.getLogger("goldseeker.jobs")

SKIPPED = object()
KEEP_FAILURES = 300

# Shown on the health page: title and how often the job normally runs (None = on demand).
JOBS: dict[str, tuple[str, timedelta | None]] = {
    "research": ("Κύκλος έρευνας", None),
    "enrich": ("Ειδήσεις και θεμελιώδη μετά τον κύκλο", None),
    "after_cycle": ("Ειδοποιήσεις μετά τον κύκλο", None),
    "daily_report": ("Ημερήσια σύνοψη", timedelta(days=1)),
    "notifications": ("Αποστολή ειδοποιήσεων σε αναμονή", timedelta(minutes=1)),
    "security": ("Έλεγχος συνδέσεων του λογαριασμού", timedelta(minutes=1)),
    "outcomes": ("Μέτρηση αποτελεσμάτων σημάτων", timedelta(minutes=15)),
    "prices": ("Τιμές όσων έχεις ή παρακολουθείς", timedelta(minutes=5)),
    "pulse": ("Τεχνική εικόνα των δικών σου νομισμάτων", timedelta(hours=1)),
    "guard": ("Φύλακας: stop όσων έχεις αγοράσει", timedelta(hours=1)),
    "autopaper": ("Αυτόματος πιλότος (εικονικά χρήματα)", None),
    "updates": ("Ενημέρωση μεσημεριού και βραδιού", None),
    "race": ("Σύγκριση των τριών κανόνων", timedelta(days=1)),
    "truth": ("Πίνακας αλήθειας", None),
    "paper": ("Paper trading: stop και στόχοι", timedelta(minutes=5)),
    "reminders": ("Υπενθυμίσεις", None),
    "journal": ("Ημερολόγιο: μέτρηση αποφάσεων", None),
    "weekly": ("Εβδομαδιαία ανασκόπηση", timedelta(days=7)),
    "backup": ("Κρυπτογραφημένο backup", timedelta(days=1)),
    "improvements": ("Αιτήματα βελτίωσης: απαντήσεις και σφάλματα", None),
    "new_version": ("Έλεγχος για νέα έκδοση", None),
    "wallets": ("Πορτοφόλια: έλεγχος υπολοίπων", None),
    "revolut": ("Revolut X: νέες κινήσεις (μόνο ανάγνωση)", None),
    "patience": ("Αναμονή 24 ωρών και μηνιαίο πλάνο", None),
    "landscape": ("Οικοσυστήματα και κλάδοι", timedelta(hours=12)),
    "phone": ("Κινητό: κλειδωμένο αντίγραφο και αλλαγές", timedelta(minutes=1)),
    "compact": ("Συμπίεση παλιών σαρώσεων", None),
    "drill": ("Δοκιμή επαναφοράς backup", timedelta(days=7)),
}


def _message(e: BaseException, sensitive: bool) -> str:
    if sensitive:
        return type(e).__name__
    text = str(e).strip().replace("\n", " ")
    return f"{type(e).__name__}: {text}"[:300] if text else type(e).__name__


def _status(db: Session, key: str) -> JobStatus:
    row = db.get(JobStatus, key)
    if row is None:
        row = JobStatus(job_key=key, consecutive_failures=0, total_runs=0, total_failures=0)
        db.add(row)
    return row


def record(db: Session, key: str, *, ok: bool, error: str | None = None,
           duration_ms: int | None = None, now: datetime | None = None) -> None:
    """Commits. Never raises (health bookkeeping must not break the job itself)."""
    now = now or utcnow()
    try:
        row = _status(db, key)
        row.last_run_at, row.last_duration_ms = now, duration_ms
        row.total_runs = (row.total_runs or 0) + 1
        if ok:
            row.last_success_at, row.consecutive_failures = now, 0
        else:
            row.last_failure_at, row.last_error = now, (error or "")[:300]
            row.consecutive_failures = (row.consecutive_failures or 0) + 1
            row.total_failures = (row.total_failures or 0) + 1
            db.add(JobFailure(job_key=key, at=now, error=(error or "")[:300]))
        db.commit()
        if not ok:
            prune(db)
    except Exception:  # noqa: BLE001
        db.rollback()
        log.warning("Could not record job %s", key, exc_info=True)


def prune(db: Session) -> None:
    ids = db.scalars(select(JobFailure.id).order_by(JobFailure.id.desc()).offset(KEEP_FAILURES)).all()
    if ids:
        db.execute(delete(JobFailure).where(JobFailure.id.in_(ids)))
        db.commit()


def run(db: Session, key: str, fn: Callable[..., Any], *args: Any, sensitive: bool = False,
        **kwargs: Any) -> Any:
    """Run `fn(db, *args, **kwargs)`; never raises. Returns its result, or None on failure."""
    t0 = time.monotonic()
    try:
        result = fn(db, *args, **kwargs)
    except Exception as e:  # noqa: BLE001 - recorded, the scheduler keeps going
        db.rollback()
        log.warning("Job %s failed", key, exc_info=True)
        record(db, key, ok=False, error=_message(e, sensitive), duration_ms=int((time.monotonic() - t0) * 1000))
        return None
    if result is SKIPPED:
        return None
    record(db, key, ok=True, duration_ms=int((time.monotonic() - t0) * 1000))
    return result


def status_list(db: Session) -> list[dict[str, Any]]:
    rows = {r.job_key: r for r in db.scalars(select(JobStatus)).all()}
    out = []
    for key in [*JOBS, *sorted(k for k in rows if k not in JOBS)]:
        r = rows.get(key)
        title, every = JOBS.get(key, (key, None))
        out.append({
            "key": key,
            "title": title,
            "every_minutes": int(every.total_seconds() // 60) if every else None,
            "last_run_at": r.last_run_at if r else None,
            "last_success_at": r.last_success_at if r else None,
            "last_failure_at": r.last_failure_at if r else None,
            "last_error": r.last_error if r else None,
            "last_duration_ms": r.last_duration_ms if r else None,
            "consecutive_failures": r.consecutive_failures if r else 0,
            "total_runs": r.total_runs if r else 0,
            "total_failures": r.total_failures if r else 0,
        })
    return out


def recent_failures(db: Session, since: datetime, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(JobFailure).where(JobFailure.at >= since).order_by(JobFailure.id.desc()).limit(limit)
    ).all()
    return [{"job_key": r.job_key, "title": JOBS.get(r.job_key, (r.job_key, None))[0], "at": r.at,
             "error": r.error} for r in rows]
