# ruff: noqa: E501
"""Phase 5: daily report (Ημερήσια Σύνοψη), weekly review and notifications."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RowId, current_user, owner_user
from app.api.learning import get_price_factory
from app.core.db import get_db, utcnow
from app.models import AgentMessage, DailyReport, Notification, User
from app.services import (
    audit,
    channels,
    daily_report,
    digest,
    live_prices,
    notifications,
    paper,
    reminders,
    research,
    tuck,
    weekly,
)

router = APIRouter(prefix="/api", tags=["automation"])


def get_channel_factory() -> channels.ChannelFactory:
    """Overridable in tests (the test suite never sends a real message)."""
    return channels.default_factory


# ---- the digest, as it is now ------------------------------------------------------------------

@router.get("/intelligence/digest")
def get_digest(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return digest.build(db, user)


class CloseIn(BaseModel):
    marks: list[str] = Field(min_length=1, max_length=200)
    level: Literal["urgent", "important", "todo", "info"] = "info"
    hidden: bool = True


@router.get("/intelligence/digest/hidden")
def get_put_away(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"items": digest.put_away(db, user)}


@router.post("/intelligence/digest/hidden")
def put_away(body: CloseIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, int]:
    """The small ✕ of the digest, and «Επαναφορά» in the notifications."""
    try:
        return {"hidden": tuck.put(db, user, body.marks, body.hidden, body.level)}
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e


# ---- daily report ------------------------------------------------------------------------------

@router.get("/intelligence/daily")
def get_daily(
    day: date | None = Query(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if day is not None:
        r = db.scalar(select(DailyReport).where(DailyReport.day == day))
        if r is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν υπάρχει σύνοψη για αυτή την ημέρα")
    else:
        r = daily_report.latest(db)
    now = utcnow()
    return {
        "report": daily_report.out(r) if r else None,
        "days": daily_report.days(db),
        "today": daily_report.athens_day(now),
        "report_hour": daily_report.report_hour(db),
        "next_at": daily_report.next_due_at(db, now),
        "personal": daily_report.personal(db, user),
    }


@router.post("/intelligence/daily")
def make_daily(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    r = daily_report.build(db)
    if r is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Δεν υπάρχει ολοκληρωμένος κύκλος έρευνας ακόμα: τρέξε πρώτα μια έρευνα"
        )
    audit.record(db, "daily_report.built", user_id=user.id, day=r.day.isoformat())
    db.commit()
    return daily_report.out(r)


# ---- weekly review -----------------------------------------------------------------------------

@router.get("/weekly")
def get_weekly(
    week: date | None = Query(default=None),
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    r = weekly.get(db, user, week) if week else weekly.latest(db, user)
    if week and r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν υπάρχει ανασκόπηση για αυτή την εβδομάδα")
    return {
        "review": weekly.out(r) if r else None,
        "weeks": weekly.weeks(db, user),
        "hour": weekly.review_hour(db),
        "next_at": weekly.next_due(db, utcnow()),
    }


@router.get("/weekly/preview")
def preview_weekly(
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: paper.PriceFactory = Depends(get_price_factory),
) -> dict[str, Any]:
    return weekly.preview(db, user, factory)


# ---- notifications -----------------------------------------------------------------------------

def _seen(db: Session, user: User, n: Notification) -> dict[str, Any]:
    d = notifications.out(n)
    if words := reminders.in_app(db, user, n):
        d |= {"title": words, "body": "Υπενθύμιση που ζήτησες."}
    return d


@router.get("/notifications")
def list_notifications(
    unread_only: bool = False,
    limit: int = Query(default=100, ge=1, le=300),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return {
        "items": [_seen(db, user, n) for n in notifications.items(db, user, limit, unread_only)],
        "unread": notifications.unread_count(db, user),
    }


@router.get("/notifications/unread-count")
def unread(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Asked twice a minute by every open window. `scanning`: the assistant's eye looks around while it is true.
    `fresh`: what the window shows in its corner. `prices_at`: when it changes, the page loads its figures again."""
    return {"unread": notifications.unread_count(db, user), "scanning": research.running(db) is not None,
            "fresh": [_seen(db, user, n) for n in notifications.fresh(db, user)], "prices_at": live_prices.checked_at()}


@router.post("/notifications/{notification_id}/read")
def read_one(notification_id: RowId, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    try:
        notifications.mark_read(db, user, notification_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return {"ok": True}


@router.post("/notifications/read-all")
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return {"marked": notifications.mark_all_read(db, user)}


# ---- reminders ----------------------------------------------------------------------------------

class ReminderIn(BaseModel):
    due_at: AwareDatetime
    text: str = Field(min_length=1, max_length=reminders.TEXT_MAX)
    repeat: Literal["none", "day", "week", "month"] = "none"
    outside: bool = False
    message_id: int | None = Field(default=None, ge=1, le=2_147_483_647)  # the answer it was prepared under


class WishIn(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=500)
    # Instead of words: an answer of the assistant. The question before it holds the wish.
    message_id: int | None = Field(default=None, ge=1, le=2_147_483_647)


@contextmanager
def _greek_errors() -> Iterator[None]:
    try:
        yield
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except reminders.ReminderError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e


@router.get("/reminders")
def list_reminders(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"items": [reminders.out(r) for r in reminders.items(db, user)]}


def _prepared(db: Session, message_id: int) -> tuple[AgentMessage, str, datetime] | None:
    """The answer, the wish it was prepared from and when that was said: «αύριο» is the day after it."""
    answer = db.get(AgentMessage, message_id)
    asked = db.scalars(select(AgentMessage).where(AgentMessage.id < message_id, AgentMessage.role == "user").order_by(AgentMessage.id.desc()).limit(2)).all()
    wish = reminders.wished(asked[0].text, [m.text for m in asked[1:]]) if answer is not None and asked else None
    return (answer, wish, asked[0].created_at) if answer is not None and wish is not None else None


@router.post("/reminders/read")
def read_wish(body: WishIn, _: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """«αύριο στις 6 να δω το ETH» as a day, an hour and words. Nothing is kept."""
    said, at, saved = body.text or "", utcnow(), False
    if body.message_id is not None:
        found = _prepared(db, body.message_id)
        if found is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν βρέθηκε η υπενθύμιση")
        said, at, saved = found[1], found[2], bool(found[0].extra.get("reminded"))
    w = reminders.read(said, at)
    return {"due_at": w.due, "text": w.text, "repeat": w.repeat, "past": w.past or (w.due is not None and w.due <= utcnow()), "saved": saved}


@router.post("/reminders")
def add_reminder(body: ReminderIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    found = _prepared(db, body.message_id) if body.message_id is not None else None
    w = reminders.read(found[1], found[2]) if found else None
    with _greek_errors():
        # «κάθε μήνα στις 31», saved as it was prepared, stays the 31st when its first month is shorter.
        row = reminders.add(db, user, body.due_at, body.text, body.repeat, body.outside, day=w.day if w and w.repeat == body.repeat == "month" and w.due == body.due_at else None)
    answer = found[0] if found else None
    if answer is not None and answer.extra.get("remind"):
        answer.secret_meta = {**answer.extra, "reminded": True}  # its form is not offered again
        db.commit()
    return reminders.out(row)


@router.put("/reminders/{reminder_id}")
def change_reminder(reminder_id: RowId, body: ReminderIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    with _greek_errors():
        return reminders.out(reminders.change(db, user, reminder_id, due=body.due_at, text=body.text, repeat=body.repeat, outside=body.outside))


@router.post("/reminders/{reminder_id}/tomorrow")
def reminder_tomorrow(reminder_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    with _greek_errors():
        return reminders.out(reminders.later(db, user, reminder_id))


@router.post("/reminders/{reminder_id}/done")
def reminder_done(reminder_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    with _greek_errors():
        reminders.done(db, user, reminder_id)
    return {"ok": True}


@router.delete("/reminders/{reminder_id}")
def delete_reminder(reminder_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    with _greek_errors():
        reminders.remove(db, user, reminder_id)
    return {"ok": True}


class QuietIn(BaseModel):
    enabled: bool | None = None
    start: str | None = Field(default=None, max_length=5)
    end: str | None = Field(default=None, max_length=5)


class PrefsIn(BaseModel):
    kinds: dict[str, bool] | None = None
    channels: dict[str, bool] | None = None
    quiet: QuietIn | None = None
    critical_during_quiet: bool | None = None
    daily_report_hour: int | None = Field(default=None, ge=0, le=23)
    weekly_review_hour: int | None = Field(default=None, ge=0, le=23)


def _settings_out(db: Session, user: User) -> dict[str, Any]:
    now = utcnow()
    prefs = notifications.get_prefs(db, user)
    return {
        **prefs,
        "kind_labels": {k: label for k, (label, _) in notifications.KINDS.items()},
        "channel_state": channels.public_state(db),
        "in_quiet_hours": notifications.in_quiet_hours(prefs, now),
        "daily_report_hour": daily_report.report_hour(db),
        "weekly_review_hour": weekly.review_hour(db),
    }


@router.get("/notifications/settings")
def get_settings_(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return _settings_out(db, user)


@router.put("/notifications/settings")
def put_settings(body: PrefsIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    changes = body.model_dump(exclude_none=True)
    try:
        if "daily_report_hour" in changes:
            daily_report.set_report_hour(db, changes.pop("daily_report_hour"))
        if "weekly_review_hour" in changes:
            weekly.set_review_hour(db, changes.pop("weekly_review_hour"))
        notifications.set_prefs(db, user, changes)
    except (notifications.PrefsError, ValueError) as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    audit.record(db, "notifications.settings_changed", user_id=user.id, fields=sorted(changes))
    db.commit()
    return _settings_out(db, user)


class TelegramIn(BaseModel):
    bot_token: str = Field(min_length=20, max_length=120)
    chat_id: str = Field(min_length=3, max_length=70)


class EmailIn(BaseModel):
    host: str = Field(min_length=3, max_length=190)
    port: int = Field(ge=1, le=65535)
    security: str = Field(pattern="^(starttls|ssl)$")
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=300)
    from_addr: str = Field(min_length=3, max_length=254)
    to_addr: str = Field(min_length=3, max_length=254)


@router.put("/notifications/channels/telegram")
def save_telegram(body: TelegramIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        channels.save_telegram(db, channels.TelegramConfig(body.bot_token.strip(), body.chat_id.strip()))
    except channels.ChannelError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    notifications.set_prefs(db, user, {"channels": {"telegram": True}})
    audit.record(db, "notifications.channel_saved", user_id=user.id, channel="telegram")
    db.commit()
    return _settings_out(db, user)


@router.put("/notifications/channels/email")
def save_email(body: EmailIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    cfg = channels.EmailConfig(
        host=body.host.strip(), port=body.port, security=body.security, username=body.username.strip(),
        password=body.password, from_addr=body.from_addr.strip(), to_addr=body.to_addr.strip(),
    )
    try:
        channels.save_email(db, cfg)
    except channels.ChannelError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    notifications.set_prefs(db, user, {"channels": {"email": True}})
    audit.record(db, "notifications.channel_saved", user_id=user.id, channel="email")
    db.commit()
    return _settings_out(db, user)


@router.delete("/notifications/channels/{channel}")
def delete_channel(channel: str, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    if channel not in channels.CHANNELS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Άγνωστο κανάλι")
    channels.delete(db, channel)
    notifications.set_prefs(db, user, {"channels": {channel: False}})
    audit.record(db, "notifications.channel_deleted", user_id=user.id, channel=channel)
    db.commit()
    return _settings_out(db, user)


@router.post("/notifications/channels/{channel}/test")
def test_channel(
    channel: str,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: channels.ChannelFactory = Depends(get_channel_factory),
) -> dict:
    if channel not in channels.CHANNELS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Άγνωστο κανάλι")
    try:
        notifications.test_send(db, channel, factory)
    except channels.ChannelError as e:
        db.commit()  # a phone that is gone was forgotten on the way
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    audit.record(db, "notifications.test_sent", user_id=user.id, channel=channel)
    db.commit()
    return {"ok": True}
