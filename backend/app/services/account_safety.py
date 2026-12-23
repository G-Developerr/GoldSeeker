# ruff: noqa: E501
"""How well the administrator's account is protected, and word of anything odd about signing in.

The account of this installation is the first one made on it (role "owner"): there is no other way in.
`watch` reads the audit trail once a minute and tells the owner about wrong passwords, a lock, a new
device, or a change of the locks themselves. The messages carry no address, no name and no code.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AuditLog, BackupRun, User
from app.services import channels, notifications
from app.services.app_settings import get_setting, set_setting

WEEK = timedelta(days=7)
SEEN = "security.audit_seen"
HERE = (None, "127.0.0.1", "::1", "testclient")
FAILURES = ("auth.login_failed", "auth.login_locked")
MANY, TOGETHER = 3, timedelta(minutes=15)  # one slip of the finger is not an attack

CHANGES: dict[str, tuple[str, str]] = {
    "auth.password_changed": ("Άλλαξε ο κωδικός του λογαριασμού", "Οι άλλες συσκευές αποσυνδέθηκαν."),
    "auth.totp_enabled": ("Ενεργοποιήθηκε το 2FA", "Από εδώ και πέρα η σύνδεση ζητά και κωδικό από το κινητό."),
    "auth.totp_disabled": ("Απενεργοποιήθηκε το 2FA", "Ο λογαριασμός προστατεύεται πάλι μόνο με τον κωδικό."),
}
NOT_YOU = "Αν δεν ήσουν εσύ, άλλαξε αμέσως κωδικό και κλείσε τις άλλες συνδέσεις στη σελίδα Ασφάλεια."


def _mine(user: User):  # type: ignore[no-untyped-def]
    return or_(AuditLog.user_id == user.id, AuditLog.user_id.is_(None))  # a wrong user name belongs to nobody


def overview(db: Session, user: User, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    failed = db.scalars(
        select(AuditLog.created_at).where(AuditLog.action.in_(FAILURES), _mine(user), AuditLog.created_at >= now - WEEK).order_by(AuditLog.id.desc())
    ).all()
    open_ = [s for s in user.sessions if s.revoked_at is None and s.expires_at > now]
    backup = db.scalar(select(func.max(BackupRun.started_at)).where(BackupRun.kind == "backup", BackupRun.status == "ok", BackupRun.started_at <= now + timedelta(minutes=5)))
    key_seen = db.scalar(select(AuditLog.id).where(AuditLog.action == "security.recovery_key_shown", AuditLog.user_id == user.id).limit(1))
    checks = [
        {"key": "totp", "ok": user.totp_enabled, "label": "Κωδικός από το κινητό (2FA)",
         "text": "Ακόμα κι αν κάποιος μάθει τον κωδικό σου, δεν μπαίνει." if user.totp_enabled else "Λείπει. Είναι το πιο δυνατό κλείδωμα που μπορείς να βάλεις.", "link": "/security"},
        {"key": "backup", "ok": backup is not None and now - backup <= WEEK, "label": "Πρόσφατο κρυπτογραφημένο backup",
         "text": "Έγινε μέσα στην εβδομάδα." if backup is not None and now - backup <= WEEK else "Δεν υπάρχει της τελευταίας εβδομάδας.", "link": "/security#backups"},
        {"key": "key", "ok": key_seen is not None, "label": "Κλειδί ανάκτησης δεδομένων",
         "text": "Το έχεις δει. Κράτα το έξω από τον υπολογιστή." if key_seen is not None else "Δεν το έχεις γράψει ακόμα. Χωρίς αυτό τα backups δεν ανοίγουν σε άλλον υπολογιστή.", "link": "/security#backups"},
    ]
    return {
        "role": user.role, "totp": user.totp_enabled,
        "failed_7d": len(failed), "last_failed_at": failed[0] if failed else None,
        "locked_until": user.locked_until if user.locked_until and user.locked_until > now else None,
        "sessions": len(open_), "other_devices": sum(s.ip not in HERE for s in open_), "last_login_at": user.last_login_at,
        "checks": checks, "done": sum(c["ok"] for c in checks), "of": len(checks),
    }


def _new_place(db: Session, row: AuditLog) -> bool:
    if row.ip in HERE:
        return False
    return db.scalar(select(AuditLog.id).where(AuditLog.action == "auth.login", AuditLog.user_id == row.user_id, AuditLog.ip == row.ip, AuditLog.id < row.id).limit(1)) is None


def watch(db: Session, users: list[User], now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory) -> int:
    """New lines of the audit trail that the owner should hear about. Returns how many messages went out."""
    now = now or utcnow()
    last = db.scalar(select(func.max(AuditLog.id))) or 0
    seen = get_setting(db, SEEN, None)
    if not isinstance(seen, int) or last < seen:  # the first time, or after a restore: what happened before is history
        set_setting(db, SEEN, last)
        db.commit()
        return 0
    if last == seen:
        return 0
    rows = db.scalars(
        select(AuditLog).where(AuditLog.id > seen, AuditLog.id <= last, AuditLog.action.like("auth.%")).order_by(AuditLog.id)
    ).all()
    sent = 0
    for user in users:
        def tell(key: str, title: str, body: str, severity: str, window: timedelta = timedelta(hours=1), user: User = user) -> int:
            return notifications.notify(db, user, "security", key, title, body, severity=severity, link="/security", window=window, factory=factory, now=now) is not None

        mine = [r for r in rows if r.user_id in (user.id, None)]
        for r in mine:
            if r.action == "auth.locked":
                sent += tell(f"sec:locked:{r.id}", "Κλείδωσε η είσοδος: πολλοί λάθος κωδικοί",
                             f"Η εφαρμογή κλείδωσε για 15 λεπτά για να σταματήσει τις προσπάθειες. {NOT_YOU}", "critical")
            elif r.action == "auth.login" and _new_place(db, r):
                sent += tell(f"sec:device:{r.id}", "Σύνδεση από νέα συσκευή", f"Κάποιος μπήκε στον λογαριασμό από συσκευή που δεν είχε ξαναμπεί. {NOT_YOU}", "warning")
            elif r.action in CHANGES:
                title, body = CHANGES[r.action]
                sent += tell(f"sec:{r.action}:{r.id}", title, f"{body} {NOT_YOU}", "info" if r.action == "auth.totp_enabled" else "warning")
        if any(r.action in FAILURES for r in mine) and not any(r.action == "auth.locked" for r in mine):
            recent = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action.in_(FAILURES), _mine(user), AuditLog.created_at >= now - TOGETHER)) or 0
            if recent >= MANY:
                sent += tell("sec:failed", "Αποτυχημένες προσπάθειες σύνδεσης", f"Έγιναν {recent} λάθος προσπάθειες μέσα σε λίγα λεπτά. {NOT_YOU}", "warning")
    set_setting(db, SEEN, last)
    db.commit()
    return sent
