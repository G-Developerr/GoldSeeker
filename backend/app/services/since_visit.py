# ruff: noqa: E501
"""What happened since the owner last looked: their money, Bitcoin, the messages and the scans in between.

A visit is an opening of the daily digest. Another opening within a few hours belongs to the same visit, so the
page keeps saying what was new when it was opened first. Only the time of the visit is kept, never an amount: the
worth at that time is computed again from the records and the hourly prices of that moment.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.locks import money_lock
from app.models import Notification, ResearchCycle, User
from app.services import benchmark, day_result, paper, updates
from app.services import portfolio as port
from app.services.app_settings import get_setting, set_setting

SAME_VISIT = timedelta(hours=3)
TOO_LONG = timedelta(days=60)
SHOWN = 4
SUMMARIES = ("daily", "update", "entry")  # they only gather what stands here one by one, or on top of the page
RANK = {"critical": 0, "warning": 1, "info": 2}


def remember(db: Session, user: User, now: datetime) -> datetime | None:
    """Write this visit down and return the one before it."""
    key = f"visit:{user.id}"
    with money_lock:  # two windows that open together are one visit
        kept = get_setting(db, key) or {}
        last = datetime.fromisoformat(kept["last"]) if kept.get("last") else None
        before = kept.get("before")
        if last is not None and now - last >= SAME_VISIT:
            before = last.isoformat()
        set_setting(db, key, {"last": now.isoformat(), "before": before})
        db.commit()
    return _recent(before, now)


def _recent(at: str | None, now: datetime) -> datetime | None:
    then = datetime.fromisoformat(at) if at else None
    return then if then is not None and timedelta(0) < now - then <= TOO_LONG else None


def last(db: Session, user: User, now: datetime | None = None) -> datetime | None:
    """The visit before the one that is going on, without writing anything down."""
    now = now or utcnow()
    kept = get_setting(db, f"visit:{user.id}") or {}
    going_on = kept.get("last") and now - datetime.fromisoformat(kept["last"]) < SAME_VISIT
    return _recent(kept.get("before") if going_on else kept.get("last"), now)


def _money(db: Session, user: User, src: paper.PriceSource, since: datetime, now: datetime) -> dict[str, Any]:
    txs = [t for t in port.transactions(db, user) if t.executed_at <= now]
    ids = {t.coingecko_id for t in txs if t.coingecko_id} | {"bitcoin"}
    pairs = benchmark._pairs(db, ids)  # noqa: SLF001
    quotes = port.latest_quotes(db, sorted(ids))
    then = benchmark.Prices(src, since.astimezone(UTC).date(), since, exact=True)

    def quote(_: str, cid: str | None) -> tuple[float | None, float | None]:
        q = quotes.get(cid or "")
        price = q.price_eur if q and not q.stale else None
        old = then.eur(pairs[cid], since.astimezone(UTC).date()) if cid in pairs else None
        return price, float(price / float(old) - 1) * 100 if price is not None and old else None

    d = day_result.of(txs, quote, now, since)
    return {"mine": d and {k: d[k] for k in ("eur", "pct", "missing")} | {"coins": d["coins"][:SHOWN]}, "btc_pct": quote("BTC", "bitcoin")[1]}


def _went_in(n: Notification) -> bool:
    """«Υπάρχει νέα έκδοση» about the version that already runs, or an older one, is no news."""
    kind, _, version = n.dedup_key.partition(":")
    return kind == "new_version" and not updates.newer(version, updates.running())


def view(db: Session, user: User, src: paper.PriceSource, now: datetime | None = None) -> dict[str, Any] | None:
    """None on the first visit, or when the one before is too old to say anything useful about."""
    now = now or utcnow()
    since = remember(db, user, now)
    return None if since is None else facts(db, user, src, since, now)


def facts(db: Session, user: User, src: paper.PriceSource, since: datetime, now: datetime) -> dict[str, Any]:
    told = db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.kind.not_in(SUMMARIES), Notification.created_at > since, Notification.created_at <= now, Notification.read_at.is_(None))).all()
    told = [n for n in told if not _went_in(n)]
    first = sorted(told, key=lambda n: (RANK.get(n.severity, 3), -n.created_at.timestamp()))
    once = list({n.title: n for n in reversed(first)}.values())[::-1]  # five headlines about one coin are one line
    scans = db.scalar(select(func.count()).select_from(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial")), ResearchCycle.started_at > since, ResearchCycle.started_at <= now)) or 0
    return {
        "since": since, "hours": round((now - since).total_seconds() / 3600, 1), "scans": scans, **_money(db, user, src, since, now),
        "told": len(told), "serious": sum(n.severity in ("critical", "warning") for n in told),
        "messages": [{"id": n.id, "title": n.title, "severity": n.severity, "link": n.link, "at": n.created_at, "ids": [x.id for x in told if x.title == n.title]} for n in once[:SHOWN]],
    }  # fmt: skip
