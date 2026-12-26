# ruff: noqa: E501
"""Reminders: what the owner wants to be told, and when.

The words are the owner's: stored encrypted and shown inside the app. The message that leaves the app (phone,
Telegram, email) says only that a reminder is waiting, unless the owner asked for the words too, and never
when they hold a figure. A reminder comes at the minute it was asked for, quiet hours or not.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_local, athens_to_utc
from app.models import Reminder, User
from app.services import channels, notifications, wallets
from app.services import jobs as jobs_svc
from app.services.agent_nlu import fold
from app.services.app_settings import get_setting
from app.services.said_time import TEXT_MAX, flat_of, following, read

MOST = 100  # open at the same time
FARTHEST = timedelta(days=3 * 366)
REPEAT_EL = {"none": "Μία φορά", "day": "Κάθε μέρα", "week": "Κάθε εβδομάδα", "month": "Κάθε μήνα"}
log = logging.getLogger(__name__)
GENERIC = "Ήρθε η ώρα μιας υπενθύμισής σου"


class ReminderError(ValueError):
    pass


# ---------------------------------------------------------------- «θύμισέ μου αύριο το πρωί να …»

_BIDS = re.compile(
    r"(?<!\w)(?:θυμισε(?:ισ|τε)?|θυμησε(?:ισ|τε)?|υπενθυμισε(?:τε)?|να\s+(?:μου\s+|μασ\s+)?υπενθυμισεισ|thimise|thymise|thumise|ypenthimise)(?!\w)|"
    r"(?<!\w)(?:βαλε|βαλτε|βαλεισ|θελω|κανε|φτιαξε|ορισε|προσθεσε|γραψε)\s+(?:μου\s+)?(?:μια\s+|μια νεα\s+|καινουρια\s+)?υπενθυμιση(?!\w)")
_RECALL = re.compile(r"^(?:.*?(?<!\w))?(?:θυμισε|θυμησε|υπενθυμισε)(?:ισ|τε)?\s+(?:μου\s+|μασ\s+)?(?=(?:τι|ποιο|ποια|ποιοσ|ποιεσ|ποσο|ποσα|ποσεσ|ποτε|που|πωσ|γιατι)(?!\w))")
_WHEN_PRICE = re.compile(r"(?<!\w)(?<!δω )(?<!κοιταξω )(?<!ελεγξω )(?<!τσεκαρω )(?<!ρωτησω )(?<!σκεφτω )(?<!αποφασισω )(?<!μαθω )(?:οταν|αν|εαν|μολισ)(?!\w)")
_NOT = re.compile(r"(?<!\w)(?:δεν|μη|μην)\s+(?:(?:μου|θελω|θελουμε|χρειαζομαι|χρειαζεται|βαλεισ|βαζεισ|κανεισ|φτιαξεισ|στειλεισ|στελνεισ|αλλη|αλλεσ|καμια|μια|την|πια|να)\s+)*(?:θυμισ|θυμιζ|υπενθυμ)")
# «θύμισέ μου τα όριά μου»: something the app knows, asked for by name
_BY_NAME = re.compile(r"^(?:.*?(?<!\w))?(?:θυμισε|θυμησε|υπενθυμισε)(?:ισ|τε)?\s+(?:μου\s+|μασ\s+)?(?=(?:το|τη|την|τον|τα|τισ|τουσ)\s+\w)")


def asked(text: str) -> bool:
    """«θύμισέ μου αύριο να …». «Θύμισέ μου τι είναι το stop» asks for an answer, not for a reminder."""
    f = fold(text)
    return _BIDS.search(f) is not None and _RECALL.match(f) is None and _NOT.search(f) is None


def _after(pattern: re.Pattern[str], text: str) -> str | None:
    raw = " ".join(text.split())
    m = pattern.match(flat_of(raw))
    return raw[m.end():] if m else None


def recall(text: str) -> str | None:
    """The question inside «θύμισέ μου τι είναι το stop»."""
    return _after(_RECALL, text)


def by_name(text: str) -> str | None:
    """«τα όριά μου» of «θύμισέ μου τα όριά μου»: a question, if the assistant knows the answer."""
    if not asked(text) or re.search(r"(?<!\w)(?:να|ραντεβου|τηλεφων\w*|γιατρ\w+|φαρμακ\w*|γενεθλια|γιορτη|λογαριασμο|ενοικιο|ρευμα|πληρωμη|δοση|κλειδια)(?!\w)", fold(text)) or read(text).due is not None:
        return None
    return _after(_BY_NAME, text)


def of_a_price(text: str) -> str | None:
    """«θύμισέ μου όταν το SOL πάει 200» as a price alert: nobody knows the day."""
    raw = " ".join(text.split())
    m = _WHEN_PRICE.search(flat_of(raw))
    if m is None or not asked(raw) or read(raw).due is not None:
        return None
    rest = raw[m.start():]
    if b := _BIDS.search(flat_of(rest)):  # «όταν το SOL πάει 200 θύμισέ μου»
        rest = f"{rest[:b.start()].strip()} {re.sub(r'^\s*μου(?!\w)', '', rest[b.end():])}".strip()
    return None if asked(rest) else f"ειδοποίησέ με {rest}"


def wished(question: str, previous: Sequence[str] = ()) -> str | None:
    """The whole wish, or None. «αύριο το πρωί», right after a wish that had no time, completes it."""
    if asked(question):
        return question
    if previous and len(question.split()) <= 7 and asked(previous[-1]) and read(previous[-1]).due is None:
        w = read(question)
        if w.due is not None and (not w.text or fold(w.text) in ("ναι", "οκ", "ok", "τοτε", "λοιπον", "ασ πουμε")):
            return f"{previous[-1].rstrip(' .;!?')} {question}"
    return None


# ---------------------------------------------------------------- records


def items(db: Session, user: User) -> list[Reminder]:
    """Waiting to be marked as done first, then by time."""
    rows = db.scalars(select(Reminder).where(Reminder.user_id == user.id, Reminder.done_at.is_(None))).all()
    return sorted(rows, key=lambda r: (not waiting(r), r.due_at, r.id))


def waiting(r: Reminder) -> bool:
    """Told, and nothing done about it yet."""
    return r.repeat == "none" and r.told_at is not None and r.done_at is None


def _clean(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        raise ReminderError("Γράψε τι να σου θυμίσω")
    if len(text) > TEXT_MAX:
        raise ReminderError(f"Έως {TEXT_MAX} χαρακτήρες")
    if wallets.secret_in(text):
        raise ReminderError("Αυτό μοιάζει με ιδιωτικό κλειδί ή φράση ανάκτησης. Δεν το κρατάω πουθενά. Γράψε την υπενθύμιση χωρίς αυτό.")
    return text


def _time(due: datetime, now: datetime) -> datetime:
    if due <= now:
        raise ReminderError("Αυτή η ώρα πέρασε. Διάλεξε μια επόμενη.")
    if due > now + FARTHEST:
        raise ReminderError("Έως τρία χρόνια μπροστά")
    return due


def _data(due: datetime, text: str, outside: bool, day: int | None = None) -> dict[str, Any]:
    """With the day and the hour it was made for: a short month or a change of the clock must not move the next ones."""
    here = athens_local(due)
    return {"text": text, "outside": bool(outside), "day": day or here.day, "at": f"{here:%H:%M}"}


def _again(r: Reminder, after: datetime) -> datetime:
    h, m = (int(x) for x in (r.data.get("at") or f"{athens_local(r.due_at):%H:%M}").split(":"))
    return athens_to_utc(following(athens_local(r.due_at).replace(hour=h, minute=m), r.repeat, r.data.get("day") or 1, athens_local(after)))


def add(db: Session, user: User, due: datetime, text: str, repeat: str = "none", outside: bool = False, now: datetime | None = None, day: int | None = None) -> Reminder:
    """`day`: «κάθε μήνα στις 31», when the first month is shorter."""
    now = now or utcnow()
    text, due = _clean(text), _time(due, now)
    if repeat not in REPEAT_EL:
        raise ReminderError("Άγνωστη επανάληψη")
    for r in items(db, user):
        if r.due_at == due and r.repeat == repeat and r.data["text"] == text:
            return r  # the button was pressed twice
    if (db.scalar(select(func.count()).select_from(Reminder).where(Reminder.user_id == user.id, Reminder.done_at.is_(None))) or 0) >= MOST:
        raise ReminderError(f"Έχεις ήδη {MOST} υπενθυμίσεις. Σβήσε όσες δεν χρειάζεσαι.")
    r = Reminder(user_id=user.id, due_at=due, repeat=repeat, created_at=now, data=_data(due, text, outside, day))
    db.add(r)
    db.commit()
    return r


def _mine(db: Session, user: User, reminder_id: int) -> Reminder:
    r = db.get(Reminder, reminder_id)
    if r is None or r.user_id != user.id or r.done_at is not None:
        raise LookupError("Δεν βρέθηκε η υπενθύμιση")
    return r


def change(db: Session, user: User, reminder_id: int, *, due: datetime, text: str, repeat: str, outside: bool, now: datetime | None = None) -> Reminder:
    r = _mine(db, user, reminder_id)
    due = _time(due, now or utcnow())
    if repeat not in REPEAT_EL:
        raise ReminderError("Άγνωστη επανάληψη")
    text = _clean(text)
    if due == r.due_at:  # only the words changed: «στις 31» stays, also while it stands at a shorter month
        r.data = {**r.data, "text": text, "outside": bool(outside)}
    else:
        r.data = _data(due, text, outside)
    r.due_at, r.repeat, r.told_at = due, repeat, None
    db.commit()
    return r


def later(db: Session, user: User, reminder_id: int, now: datetime | None = None) -> Reminder:
    """«Αύριο»: the same hour of the day after today, or after the day it is set for."""
    now = now or utcnow()
    r = _mine(db, user, reminder_id)
    if r.repeat != "none":
        raise ReminderError("Αυτή θα ξανάρθει μόνη της")
    was = athens_local(r.due_at)
    from_day = max(athens_local(now), was) + timedelta(days=1)
    r.due_at = athens_to_utc(was.replace(year=from_day.year, month=from_day.month, day=from_day.day))
    r.told_at = None
    db.commit()
    return r


def done(db: Session, user: User, reminder_id: int, now: datetime | None = None) -> None:
    _mine(db, user, reminder_id).done_at = now or utcnow()
    db.commit()


def remove(db: Session, user: User, reminder_id: int) -> None:
    db.delete(_mine(db, user, reminder_id))
    db.commit()


# ---------------------------------------------------------------- telling


def _outside(r: Reminder) -> tuple[str, str]:
    """What may leave the app: the words only when asked for, and never with a figure in them."""
    words = r.data["text"]
    if r.data.get("outside") and not re.search(r"\d", words):
        return f"Υπενθύμιση: {words}"[:200], "Την είχες ζητήσει εσύ."
    return GENERIC, "Άνοιξε την εφαρμογή για να τη διαβάσεις."


NUMBERS = "phone_numbers"  # only on the phone: the computer's number of a reminder -> the one it has there (services/phone_numbers.py)


def in_app(db: Session, user: User, n: Any) -> str | None:
    """The owner's own words of a reminder that came due, for the owner's signed-in screen only: the stored message has none."""
    m = re.fullmatch(r"reminder:(\d+):.+", n.dedup_key) if n.kind == "reminder" else None
    if m is None:
        return None
    r = db.get(Reminder, int(m[1])) or db.get(Reminder, (get_setting(db, NUMBERS, None) or {}).get(m[1], 0))
    # Written after the message: another one, that took the number of one that was deleted.
    return r.data["text"] if r is not None and r.user_id == user.id and r.created_at <= n.created_at else None


def run(db: Session, now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory) -> object:
    """Tell what came due. With the computer off it is told as soon as it opens."""
    now = now or utcnow()
    due = db.scalars(select(Reminder).where(Reminder.due_at <= now, Reminder.done_at.is_(None)).order_by(Reminder.due_at, Reminder.id)).all()
    told, failed = 0, False
    for r in due:
        if r.repeat == "none" and r.told_at is not None:
            continue
        user = db.get(User, r.user_id)
        if user is None:
            continue
        title, body = _outside(r)
        key = f"reminder:{r.id}:{r.due_at.isoformat()}"
        try:
            # First: if this fails, the reminder is still due and the next minute tries again. The key keeps it from being told twice.
            notifications.notify(db, user, "reminder", key, title, body, link="/notifications#reminders", window=FARTHEST, factory=factory, now=now)
        except Exception as e:  # noqa: BLE001 - the others behind it must still be told
            db.rollback()
            log.warning("A reminder could not be told: %s", type(e).__name__)
            failed = True
            continue
        r.told_at = now
        if r.repeat != "none":
            r.due_at = _again(r, now)
        db.commit()
        told += 1
    if failed:
        raise ReminderError("Μια υπενθύμιση δεν στάλθηκε. Θα ξαναδοκιμάσει σε ένα λεπτό.")
    return told or jobs_svc.SKIPPED


def out(r: Reminder) -> dict[str, Any]:
    return {
        "id": r.id, "due_at": r.due_at, "text": r.data["text"], "outside": bool(r.data.get("outside")), "repeat": r.repeat,
        "repeat_el": REPEAT_EL[r.repeat], "told_at": r.told_at, "waiting": waiting(r),
    }
