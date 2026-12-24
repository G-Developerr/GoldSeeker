# ruff: noqa: E501
"""«Περιμένω 24 ώρες»: a pause the owner chooses before buying something that has already run up, and later the
plain answer to whether the pause helped.

The bars are the ones the app already warned at (services/precheck.py). What waiting did in the past was measured once,
with the plan written before the results (docs/SIGNAL_STUDY.md, 0.33.0): often a little cheaper a day later, not always,
and nothing certain about the month after. It is a brake on haste, not a way to find a better price, and it says so.
A wait only holds back: it never proposes a purchase and it can be stopped by the owner at any time.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_local
from app.models import AssetAssessment, SignalLedgerEntry, User, Wait
from app.services import audit, channels, history, live_prices, notifications, outcomes

HOURS = 24
LONG = timedelta(hours=HOURS)
RAN_UP_24H, RAN_UP_7D = 15.0, 30.0
MOST = 10  # at the same time
SHOWN = 30
EVEN = 0.5  # percent: closer than this it is the same price
NEWS_FOR = timedelta(days=3)  # a wait that ended while the computer was off longer is not news

# docs/SIGNAL_STUDY.md, 0.33.0: 1,119 sharp rises of 40 coins, June 2018 to 20 December 2026.
STUDY = {"events": 1119, "coins": 40, "cheaper_pct": 58, "low_pct": 54, "high_pct": 63, "median_pct": -1.3, "mean_pct": -0.2, "worst_missed_pct": 85}


class WaitError(ValueError):
    pass


def ran_up(day: float | None, week: float | None) -> bool:
    return (day or 0) >= RAN_UP_24H or (week or 0) >= RAN_UP_7D


def _mine(db: Session, user: User, wait_id: int) -> Wait:
    w = db.get(Wait, wait_id)
    if w is None or w.user_id != user.id:
        raise LookupError("Δεν βρέθηκε η αναμονή")
    return w


def _all(db: Session, user: User) -> list[Wait]:
    return list(db.scalars(select(Wait).where(Wait.user_id == user.id).order_by(Wait.started_at.desc(), Wait.id.desc())).all())


def open_for(db: Session, user: User, coingecko_id: str, now: datetime | None = None) -> Wait | None:
    return db.scalars(select(Wait).where(Wait.user_id == user.id, Wait.coingecko_id == coingecko_id, Wait.status == "waiting", Wait.until > (now or utcnow())).order_by(Wait.id.desc()).limit(1)).first()


def start(db: Session, user: User, coingecko_id: str, amount: Decimal | None = None, now: datetime | None = None) -> Wait:
    now = now or utcnow()
    a = db.scalars(select(AssetAssessment).where(AssetAssessment.coingecko_id == coingecko_id).order_by(AssetAssessment.cycle_id.desc()).limit(1)).first()
    if a is None:
        raise WaitError("Δεν υπάρχει έρευνα για αυτό το νόμισμα ακόμα")
    if w := open_for(db, user, coingecko_id, now):
        return w  # the button was pressed twice
    if sum(w.status == "waiting" and w.until > now for w in _all(db, user)) >= MOST:
        raise WaitError(f"Έχεις ήδη {MOST} αναμονές. Σταμάτησε όσες δεν χρειάζεσαι.")
    price, _ = live_prices.of(a)
    found = live_prices.pair_of(db, coingecko_id)
    w = Wait(user_id=user.id, coingecko_id=coingecko_id, symbol=a.symbol, pair=found[0] if found else None, started_at=now, until=now + LONG,
             data={"amount_eur": str(amount) if amount else None, "price_eur": price})
    db.add(w)
    audit.record(db, "wait.started", user_id=user.id, symbol=a.symbol)
    db.commit()
    return w


def stop(db: Session, user: User, wait_id: int) -> None:
    w = _mine(db, user, wait_id)
    if w.status != "waiting":
        raise WaitError("Αυτή η αναμονή έχει τελειώσει")
    w.status = "stopped"
    db.commit()


def remove(db: Session, user: User, wait_id: int) -> None:
    db.delete(_mine(db, user, wait_id))
    db.commit()


# ---------------------------------------------------------------- what the price did


def _measure(w: Wait, source: history.CandleSource, now: datetime, final: bool) -> float | None | str:
    """Percent in euro over the 24 hours, "unknown" for good, or None to try again."""
    basis = {"levels_basis": f"binance:{w.pair}"} if w.pair else {}
    o = outcomes.evaluate(SignalLedgerEntry(id=0, created_at=w.started_at, thesis=basis), 1, source, now, final)
    if o is None:
        return None
    return round(o.return_eur_pct, 2) if o.status == "done" and o.return_eur_pct is not None else "unknown"


def due(db: Session, now: datetime) -> list[Wait]:
    """Ended, and either nobody was told or nobody knows yet what the price did."""
    return list(db.scalars(select(Wait).where(Wait.status == "waiting", Wait.until <= now).order_by(Wait.until, Wait.id)).all())


def tell(db: Session, now: datetime, factory: channels.ChannelFactory) -> int:
    told = 0
    for w in due(db, now):
        user = db.get(User, w.user_id)
        if w.told_at is not None or user is None:
            continue
        if now - w.until <= NEWS_FOR:
            notifications.notify(db, user, "patience", f"wait:{w.id}", f"Πέρασαν οι {HOURS} ώρες για το {w.symbol}",
                                 "Ξανακοίταξέ το με ηρεμία πριν αποφασίσεις. Δες και τι έκανε η τιμή όσο περίμενες.",
                                 link=f"/check?coin={w.coingecko_id}", window=timedelta(days=30), factory=factory, now=now)
            told += 1
        w.told_at = now
        db.commit()
    return told


def measure(db: Session, source: history.CandleSource, now: datetime) -> int:
    done = 0
    for w in due(db, now):
        if now < w.until + outcomes.SETTLE:
            continue
        if w.pair is None and (found := live_prices.pair_of(db, w.coingecko_id)):
            w.pair = found[0]
        # Three days from the first failure, not from the end: the computer may have been off until now.
        failing = w.data.get("failing")
        try:
            got = _measure(w, source, now, final=bool(failing) and now >= datetime.fromisoformat(failing) + outcomes.GIVE_UP_AFTER)
        except outcomes.RequestFailed:
            if not failing:
                w.data = {**w.data, "failing": now.isoformat()}
                db.commit()
            continue
        if got is None:
            continue
        if got == "unknown":
            w.status = "unknown"
        else:
            w.status, w.data = "done", {**w.data, "change_pct": got}
        db.commit()
        done += 1
    return done


# ---------------------------------------------------------------- read


def side(change: float) -> str:
    return "same" if abs(change) < EVEN else "cheaper" if change < 0 else "dearer"


def out(w: Wait, now: datetime) -> dict[str, Any]:
    change = w.data.get("change_pct")
    return {
        "id": w.id, "coingecko_id": w.coingecko_id, "symbol": w.symbol, "started_at": w.started_at, "until": w.until,
        "status": "measuring" if w.status == "waiting" and w.until <= now else w.status, "amount_eur": w.data.get("amount_eur"),
        "price_eur": w.data.get("price_eur"), "change_pct": change, "side": side(change) if change is not None else None,
    }


def view(db: Session, user: User, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    rows = _all(db, user)
    known = [w.data["change_pct"] for w in rows if w.status == "done"]
    return {
        "items": [out(w, now) for w in rows[:SHOWN]], "measured": len(known), "cheaper": sum(side(x) == "cheaper" for x in known),
        "dearer": sum(side(x) == "dearer" for x in known), "stopped": sum(w.status == "stopped" for w in rows),
        "mean_pct": round(sum(known) / len(known), 2) if known else None, "study": STUDY,
    }


def for_check(db: Session, user: User, coingecko_id: str, day: float | None, week: float | None, now: datetime) -> dict[str, Any]:
    """What the page «Πριν αγοράσεις» shows about waiting."""
    w = open_for(db, user, coingecko_id, now)
    return {"suggest": w is None and ran_up(day, week), "active": out(w, now) if w else None, "study": STUDY}


def words(w: Wait) -> str:
    return f"Έχεις αποφασίσει να περιμένεις έως {athens_local(w.until):%d/%m, %H:%M} πριν το αγοράσεις. Μπορείς να σταματήσεις την αναμονή όποτε θέλεις."
