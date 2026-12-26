# ruff: noqa: E501
"""Notifications: always in the app; optionally to Telegram/email, with deduplication and quiet hours.

- Deduplication: the same event (same `dedup_key`) is not repeated within its window.
- Quiet hours (Europe/Athens): messages to Telegram/email wait and go out afterwards as one
  digest. In-app notifications are always stored. Critical ones may bypass quiet hours if the
  owner chose so. A reminder comes at the minute the owner set.
- External messages never contain amounts from the financial profile or the portfolio.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_local
from app.models import Notification, User
from app.services import channels
from app.services.app_settings import get_setting, set_setting

log = logging.getLogger("goldseeker.notifications")

# Called with the title of each new notification the owner wants to hear about now. The desktop
# app shows it next to the clock; titles never contain amounts.
on_new: list[Callable[[str], None]] = []

# kind -> (Greek label, default for the phone, Telegram and email)
CLOCK_SLACK = timedelta(minutes=5)

KINDS: dict[str, tuple[str, bool]] = {
    "opportunity": ("Νέες ευκαιρίες (πέρασαν όλα τα φίλτρα)", True),
    "entry": ("Σε ποιο να μπω: η απάντηση μετά από κάθε έλεγχο, κάθε 3 ώρες", True),
    "watchlist": ("Λίστα παρακολούθησης: όρια τιμής και ακύρωση", True),
    "holding": ("Νομίσματα που έχεις: stop και κάτω όριο", True),
    "move": ("Δικά σου νομίσματα: μεγάλη κίνηση, σπάσιμο επιπέδου, νέα νομίσματα στην κυκλοφορία", True),
    "wallet": ("Πορτοφόλια: άλλαξε το υπόλοιπο μιας διεύθυνσης", True),
    "news": ("Κρίσιμες ειδήσεις (hack, απάτη, πτώχευση, αποσύνδεση)", True),
    "risk": ("Όρια ρίσκου (μηνιαία ζημιά, drawdown, προϋπολογισμός)", True),
    "spend": ("Κανόνας #1: αιτήματα έγκρισης εξόδων", True),
    "daily": ("Η ημερήσια σύνοψη είναι έτοιμη", True),
    "update": ("Μεσημέρι και βράδυ: μόνο αν άλλαξε κάτι σημαντικό", True),
    "weekly": ("Η εβδομαδιαία ανασκόπηση είναι έτοιμη", True),
    "paper": ("Paper trading: άνοιξε ή έκλεισε μόνη της μια εικονική θέση", True),
    "security": ("Ασφάλεια: λάθος κωδικοί, νέα συσκευή, αλλαγές στον λογαριασμό", True),
    "journal": ("Ημερολόγιο: ήρθε η ώρα να ξαναδείς μια απόφασή σου", True),
    "reminder": ("Υπενθυμίσεις που έβαλες εσύ, στην ώρα τους ακόμη και σε ώρες ησυχίας", True),
    "patience": ("Αναμονή 24 ωρών και μηνιαίο πλάνο: ήρθε η ώρα", True),
    "revolut": ("Revolut X: βρέθηκαν νέες κινήσεις στον λογαριασμό σου", True),
    "learning": ("Μάθηση: το backtest τελείωσε", False),
    "system": ("Σύστημα: αποτυχία κύκλου έρευνας, backup ή ελέγχου επαναφοράς", True),
}
SEVERITIES = ("info", "warning", "critical")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DIGEST_MAX_ITEMS = 15
RETENTION = timedelta(days=180)
HELD_FOR = timedelta(days=30)  # older held messages are no longer worth sending outside the app
GIVE_UP_AFTER, GIVE_UP_TRIES = timedelta(days=3), 20


def _key(user: User) -> str:
    return f"notifications:{user.id}"


def defaults() -> dict[str, Any]:
    return {
        "kinds": {k: d for k, (_, d) in KINDS.items()},
        "channels": {c: False for c in channels.CHANNELS},
        "quiet": {"enabled": True, "start": "23:00", "end": "08:00"},
        "critical_during_quiet": False,
    }


def get_prefs(db: Session, user: User) -> dict[str, Any]:
    return filled(get_setting(db, _key(user), {}))


def filled(stored: dict[str, Any] | None) -> dict[str, Any]:
    """What was saved, with the default of everything that it does not say."""
    stored, out = stored or {}, defaults()
    for k in ("kinds", "channels", "quiet"):
        if isinstance(stored.get(k), dict):
            out[k].update({kk: v for kk, v in stored[k].items() if kk in out[k]})
    if isinstance(stored.get("critical_during_quiet"), bool):
        out["critical_during_quiet"] = stored["critical_during_quiet"]
    return out


class PrefsError(ValueError):
    pass


def set_prefs(db: Session, user: User, changes: dict[str, Any]) -> dict[str, Any]:
    prefs = get_prefs(db, user)
    for k, v in (changes.get("kinds") or {}).items():
        if k in KINDS and isinstance(v, bool):
            prefs["kinds"][k] = v
    for c, v in (changes.get("channels") or {}).items():
        if c in channels.CHANNELS and isinstance(v, bool):
            prefs["channels"][c] = v
    q = changes.get("quiet") or {}
    for k in ("start", "end"):
        if k in q:
            if not isinstance(q[k], str) or not TIME_RE.match(q[k]):
                raise PrefsError("Η ώρα πρέπει να είναι της μορφής ΩΩ:ΛΛ (π.χ. 23:00)")
            prefs["quiet"][k] = q[k]
    if isinstance(q.get("enabled"), bool):
        prefs["quiet"]["enabled"] = q["enabled"]
    if isinstance(changes.get("critical_during_quiet"), bool):
        prefs["critical_during_quiet"] = changes["critical_during_quiet"]
    set_setting(db, _key(user), prefs)
    db.commit()
    return prefs


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def in_quiet_hours(prefs: dict[str, Any], now: datetime | None = None) -> bool:
    q = prefs["quiet"]
    if not q.get("enabled"):
        return False
    start, end = _t(q["start"]), _t(q["end"])
    if start == end:
        return False
    t = athens_local(now or utcnow()).time()
    return start <= t < end if start < end else (t >= start or t < end)


def _waits(n: Notification, prefs: dict[str, Any], now: datetime) -> bool:
    if n.kind == "reminder":  # the owner chose the minute
        return False
    return in_quiet_hours(prefs, now) and not (n.severity == "critical" and prefs["critical_during_quiet"])


def _deliver(
    db: Session, n: Notification, prefs: dict[str, Any], factory: channels.ChannelFactory, now: datetime
) -> None:
    quiet = _waits(n, prefs, now)
    result: dict[str, str] = {}
    errors: list[str] = []
    for c in channels.CHANNELS:
        if not prefs["channels"].get(c) or not prefs["kinds"].get(n.kind, False):
            result[c] = "off"
            continue
        sender = factory(db, c)
        if sender is None:
            result[c] = "off"
            continue
        if quiet:
            result[c] = "held"
            continue
        try:
            if c == "push":
                sender.link = n.link  # type: ignore[attr-defined]  # a tap opens the right page
            sender.send(n.title, n.body)
            result[c] = "sent"
        except channels.ChannelError as e:
            result[c] = "held"  # tried again by `flush_held`
            errors.append(str(e))
        except Exception:  # noqa: BLE001 - a channel must never break the caller
            log.warning("Notification channel %s failed", c, exc_info=True)
            result[c] = "held"
            errors.append("Απρόβλεπτο σφάλμα αποστολής")
    n.deliveries = result
    n.delivery_error = "; ".join(errors)[:300] or None


def notify(
    db: Session,
    user: User,
    kind: str,
    dedup_key: str,
    title: str,
    body: str,
    *,
    severity: str = "info",
    link: str | None = None,
    window: timedelta = timedelta(hours=24),
    factory: channels.ChannelFactory = channels.default_factory,
    now: datetime | None = None,
) -> Notification | None:
    """Store a notification and send it out. Returns None when the same event was already sent."""
    assert kind in KINDS and severity in SEVERITIES
    now = now or utcnow()
    dedup_key = dedup_key[:200]
    seen = db.scalar(
        select(Notification.id)
        .where(Notification.user_id == user.id, Notification.dedup_key == dedup_key,
               Notification.created_at >= now - window,
               Notification.created_at <= now + CLOCK_SLACK)  # written while the clock was ahead: does not count
        .limit(1)
    )
    if seen is not None:
        return None
    n = Notification(
        user_id=user.id, kind=kind, severity=severity, dedup_key=dedup_key,
        title=title[:200], body=body[:1500], link=link, created_at=now, deliveries={},
    )
    db.add(n)
    db.commit()  # stored first: a failing channel never loses the in-app notification
    prefs = get_prefs(db, user)
    _deliver(db, n, prefs, factory, now)
    db.commit()
    if prefs["kinds"].get(kind) and not _waits(n, prefs, now):
        for show in on_new:
            try:
                show(n.title)
            except Exception:  # noqa: BLE001 - the message is already in the app
                log.warning("Could not show a notification on this computer", exc_info=True)
    return n


def _wait_after(fails: int) -> timedelta:
    return timedelta(minutes=min(60, 5 * 2 ** min(fails - 1, 4)))


def _waited(items: list[Notification]) -> tuple[str, str]:
    """One that waited arrives as it was. Of many, the titles; a summary also brings what it is about."""
    if len(items) == 1:
        return items[0].title, items[0].body
    lines = []
    for n in items[:DIGEST_MAX_ITEMS]:
        lines.append(f"• {n.title}")
        if n.kind in ("daily", "update"):
            lines += [f"   {x}" for x in n.body.split("\n")[:3] if x]
    if len(items) > DIGEST_MAX_ITEMS:
        lines.append(f"• …και άλλες {len(items) - DIGEST_MAX_ITEMS}")
    return f"Ειδοποιήσεις που περίμεναν: {len(items)}", "\n".join(lines)


def flush_held(
    db: Session, user: User, factory: channels.ChannelFactory = channels.default_factory, now: datetime | None = None
) -> int:
    """One digest per channel with everything that waited (quiet hours, a channel that did not answer). Returns items sent.

    A channel that does not answer (e.g. the computer has no internet yet) keeps its messages held
    and is tried again after 5 minutes, then less often. They count as failed only after many
    attempts over three days."""
    now = now or utcnow()
    prefs = get_prefs(db, user)
    ids = [
        nid for nid, d in db.execute(
            select(Notification.id, Notification.deliveries)
            .where(Notification.user_id == user.id, Notification.created_at >= now - HELD_FOR)
        ).all()
        if isinstance(d, dict) and "held" in d.values()
    ]
    if not ids:
        return 0
    held = db.scalars(select(Notification).where(Notification.id.in_(ids)).order_by(Notification.created_at, Notification.id)).all()
    held = [n for n in held if not _waits(n, prefs, now)]  # in quiet hours only what may break them
    if not held:
        return 0
    retry_key = f"notifications.retry:{user.id}"
    retry: dict[str, dict[str, Any]] = dict(get_setting(db, retry_key, {}) or {})
    before = dict(retry)
    sent = 0
    for c in channels.CHANNELS:
        items = [n for n in held if (n.deliveries or {}).get(c) == "held"]
        if not items:
            continue
        state = retry.get(c)
        if state and now < datetime.fromisoformat(state["last"]) + _wait_after(state["fails"]):
            continue
        sender = factory(db, c) if prefs["channels"].get(c) else None
        status = "off"
        if sender is not None:
            title, body = _waited(items)
            try:
                if c == "push":
                    sender.link = items[0].link if len(items) == 1 else "/notifications"  # type: ignore[attr-defined]
                sender.send(title, body)
                status, sent = "sent", sent + len(items)
            except Exception as e:  # noqa: BLE001
                first, fails = (state["first"], state["fails"] + 1) if state else (now.isoformat(), 1)
                gave_up = fails >= GIVE_UP_TRIES and now - datetime.fromisoformat(first) >= GIVE_UP_AFTER
                status = "failed" if gave_up else "held"
                if not gave_up:
                    retry[c] = {"first": first, "last": now.isoformat(), "fails": fails}
                for n in items:
                    n.delivery_error = (str(e) if isinstance(e, channels.ChannelError) else "Απρόβλεπτο σφάλμα αποστολής")[:300]
        if status != "held":
            retry.pop(c, None)
        for n in items:
            n.deliveries = {**n.deliveries, c: status}
    for n in held:
        if not {"held", "failed"} & set(n.deliveries.values()):
            n.delivery_error = None  # an earlier attempt failed, but it has arrived now
    if retry != before:
        set_setting(db, retry_key, retry)
    db.commit()
    return sent


def test_send(db: Session, channel: str, factory: channels.ChannelFactory = channels.default_factory) -> None:
    sender = factory(db, channel)
    if sender is None:
        raise channels.ChannelError("Το κανάλι δεν έχει ρυθμιστεί ακόμα")
    sender.send("Δοκιμαστικό μήνυμα", "Αν το βλέπεις, οι ειδοποιήσεις του GoldSeeker φτάνουν σωστά εδώ.")


def items(db: Session, user: User, limit: int = 100, unread_only: bool = False) -> list[Notification]:
    q = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    return list(db.scalars(q.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit)).all())


FRESH_MAX = 3


def fresh(db: Session, user: User, now: datetime | None = None) -> list[Notification]:
    """The newest unread ones of the kinds the owner wants to be told about: an open window shows them in its corner."""
    kinds = [k for k, on in get_prefs(db, user)["kinds"].items() if on]
    since = (now or utcnow()) - timedelta(days=1)
    q = select(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None), Notification.kind.in_(kinds), Notification.created_at >= since)
    return list(db.scalars(q.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(FRESH_MAX)).all())


def unread_count(db: Session, user: User) -> int:
    return int(db.scalar(
        select(func.count()).select_from(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
    ) or 0)


def mark_read(db: Session, user: User, notification_id: int) -> None:
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user.id:
        raise LookupError("Δεν βρέθηκε η ειδοποίηση")
    if n.read_at is None:
        n.read_at = utcnow()
        db.commit()


def mark_all_read(db: Session, user: User) -> int:
    r = db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    db.commit()
    return r.rowcount or 0


def prune(db: Session, now: datetime | None = None) -> None:
    """Read notifications older than 180 days are removed (the audit log keeps what matters).
    Those of the stops stay: they are how the app knows that a purchase was already told."""
    cutoff = (now or utcnow()) - RETENTION
    db.query(Notification).filter(Notification.created_at < cutoff, Notification.read_at.is_not(None), Notification.dedup_key.not_like("guard:%")).delete()
    db.commit()


def out(n: Notification) -> dict[str, Any]:
    return {
        "id": n.id,
        "kind": n.kind,
        "kind_el": KINDS.get(n.kind, (n.kind, False))[0],
        "severity": n.severity,
        "title": n.title,
        "body": n.body,
        "link": n.link,
        "created_at": n.created_at,
        "read": n.read_at is not None,
        "deliveries": n.deliveries or {},
        "delivery_error": n.delivery_error,
    }
