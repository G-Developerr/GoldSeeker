# ruff: noqa: E501
"""What the owner closed with the small ✕ on the daily digest.

It only leaves the page: nothing is deleted, no limit and no check changes, and the list in the notifications brings it
back. What was closed is kept as a fingerprint without its numbers (digest.py), so "SOL: −9%" stays closed at −10%. It
comes back by itself when it becomes more serious than it was, when something else is said about the same coin, or when
it went away for days and happens again.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.locks import money_lock
from app.models import User
from app.services.app_settings import get_setting, set_setting

LEVELS = ("urgent", "important", "todo", "info")
MARK = re.compile(r"^([0-9a-f]{16}|news:\d{1,12}|card:[a-z]{2,20})$")
GONE = timedelta(days=2)  # not seen for so long: when it happens again it is news
MOST = 600
CARDS = {
    "glance": "Με μια ματιά", "coins": "Τα νομίσματά σου", "money": "Τα χρήματά σου", "ahead": "Τι έρχεται", "changes": "Τι άλλαξε στην έρευνα",
    "accuracy": "Πόσο σωστή ήταν η εφαρμογή", "market": "Η αγορά", "news": "Άλλες ειδήσεις που αξίζουν", "system": "Το σύστημα", "account": "Ο λογαριασμός σου",
}  # fmt: skip


def _key(user: User) -> str:
    return f"digest.hidden:{user.id}"


def kept(db: Session, user: User) -> dict[str, dict[str, str]]:
    """mark -> {level, at, seen}"""
    return dict(get_setting(db, _key(user), None) or {})


def put(db: Session, user: User, marks: list[str], hidden: bool, level: str = "info", now: datetime | None = None) -> int:
    """Close or bring back. Returns how many marks are closed now."""
    if not marks or not all(MARK.match(m) for m in marks) or level not in LEVELS:
        raise ValueError("Άγνωστο στοιχείο της σύνοψης")
    if any(m.startswith("card:") and m[5:] not in CARDS for m in marks):
        raise ValueError("Άγνωστο στοιχείο της σύνοψης")
    at = (now or utcnow()).isoformat()
    with money_lock:  # two clicks one after the other must not lose one of them
        now_ = kept(db, user)
        for m in marks:
            if hidden:
                now_[m] = {"level": level, "at": at, "seen": at}
            else:
                now_.pop(m, None)
        now_ = dict(sorted(now_.items(), key=lambda x: x[1]["at"])[-MOST:])
        set_setting(db, _key(user), now_)
        db.commit()
    return len(now_)


def closed(hidden: dict[str, dict[str, str]], marks: set[str], level: str = "info") -> bool:
    """All of it was closed, and it is not more serious now than it was then."""
    return bool(marks) and marks <= set(hidden) and LEVELS.index(level) >= min(LEVELS.index(hidden[m]["level"]) for m in marks)


def tidy(db: Session, user: User, there: set[str], now: datetime | None = None) -> None:
    """After each scan: what is no longer said is forgotten after two days. A whole card stays closed until it is asked back."""
    now = now or utcnow()
    with money_lock:
        before = kept(db, user)
        after: dict[str, Any] = {}
        for m, x in before.items():
            if m in there:
                after[m] = {**x, "seen": now.isoformat()}
            elif m.startswith("card:") or now - datetime.fromisoformat(x["seen"]) < GONE:
                after[m] = x
        if after != before:
            set_setting(db, _key(user), after)
            db.commit()
