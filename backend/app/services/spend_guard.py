"""Rule #1 enforcement: no money is spent without the owner's explicit OK.

Every code path that could cost money (paid API call, paid AI model, ...) must call
`authorize_spend` *before* doing it and `record_spend` after. Without an active
owner-approved budget with enough remaining room, `authorize_spend` raises
SpendNotApproved and the caller must fall back to a free path or skip.

Requests the owner never answers expire and count as rejected.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import month_key, month_start_utc
from app.models import ProviderBudget, SpendLedgerEntry, SpendRequest
from app.services import audit
from app.services.providers import get_provider

log = logging.getLogger(__name__)

REQUEST_TTL_DAYS = 7
UNFINISHED = "κλήση χωρίς γνωστό τέλος, μετρά το ανώτατο πιθανό κόστος"


class SpendNotApproved(Exception):
    pass


class SpendError(Exception):
    pass


def month_start(now: datetime | None = None) -> datetime:
    """Budgets follow the Athens calendar, like every monthly figure the owner sees."""
    return month_start_utc(month_key(now or utcnow()))


def active_budget(db: Session, provider_key: str) -> ProviderBudget | None:
    return db.scalar(
        select(ProviderBudget)
        .where(ProviderBudget.provider_key == provider_key, ProviderBudget.status == "active")
        .order_by(ProviderBudget.approved_at.desc())
    )


def spent_this_month(db: Session, provider_key: str) -> Decimal:
    total = db.scalar(
        select(func.coalesce(func.sum(SpendLedgerEntry.amount_eur), 0)).where(
            SpendLedgerEntry.provider_key == provider_key,
            SpendLedgerEntry.created_at >= month_start(),
        )
    )
    return Decimal(str(total or 0))


def remaining(db: Session, provider_key: str) -> Decimal:
    b = active_budget(db, provider_key)
    if b is None:
        return Decimal("0")
    return max(Decimal("0"), Decimal(b.monthly_cap_eur) - spent_this_month(db, provider_key))


# Authorising and writing the reservation is one step: two calls at the same moment must not both
# fit in what is left. Single-process deployment (one uvicorn worker), so a lock is enough.
_reserve_lock = threading.Lock()


def authorize_spend(db: Session, provider_key: str, estimated_eur: Decimal) -> ProviderBudget:
    """Raise SpendNotApproved unless an approved budget covers the estimated cost
    (on top of what in-flight calls have already reserved)."""
    if estimated_eur < 0:
        raise SpendError("Αρνητικό κόστος")
    if get_provider(provider_key) is None:
        raise SpendError("Άγνωστη υπηρεσία")
    b = active_budget(db, provider_key)
    if b is None:
        raise SpendNotApproved(f"No approved budget for {provider_key} (Rule #1)")
    if estimated_eur > remaining(db, provider_key):
        raise SpendNotApproved(f"Monthly budget for {provider_key} would be exceeded (Rule #1)")
    return b


@dataclass
class Held:
    """The ledger row of a paid call that has not ended yet, at its highest possible cost."""

    provider_key: str
    amount_eur: Decimal
    created_at: datetime
    settled: bool = False

    def row(self, db: Session) -> SpendLedgerEntry | None:
        # Not by id: a restore in the meantime keeps the row but gives it another one.
        return db.scalar(
            select(SpendLedgerEntry).where(
                SpendLedgerEntry.provider_key == self.provider_key,
                SpendLedgerEntry.created_at == self.created_at,
            )
        )


@contextmanager
def guarded_spend(db: Session, provider_key: str, estimated_eur: Decimal, what: str = "") -> Iterator[Held]:
    """The way to make a paid call: authorise and reserve, call, then `record_spend`.

        with guarded_spend(db, "anthropic", Decimal("0.02")) as held:
            result = call_paid_api()
            record_spend(db, "anthropic", actual_cost, "research summary", held)

    The highest possible cost is in the ledger *before* the call. If the app closes or the database
    refuses to write before the real cost is known, that amount stays: too much is recorded, never
    too little. A block that ends normally without `record_spend` paid nothing.
    """
    with _reserve_lock:
        db.commit()  # see what another request reserved a moment ago
        b = authorize_spend(db, provider_key, estimated_eur)
        held = Held(provider_key, estimated_eur, utcnow())
        db.add(
            SpendLedgerEntry(
                provider_key=provider_key,
                budget_id=b.id,
                amount_eur=estimated_eur,
                description=f"{what + ': ' if what else ''}{UNFINISHED}"[:255],
                created_at=held.created_at,
            )
        )
        db.commit()
    yield held
    if not held.settled:
        nothing_spent(db, held)


def nothing_spent(db: Session, held: Held) -> None:
    """The call was refused before it could cost anything."""
    held.settled = True
    row = held.row(db)
    if row is not None:
        db.delete(row)
        db.commit()


def record_spend(
    db: Session, provider_key: str, amount_eur: Decimal, description: str, held: Held | None = None
) -> None:
    """Record an actual cost. Always recorded (the ledger must be truthful), even if the
    real cost turned out higher than authorised; an overrun is audited and leaves no
    remaining budget, so further spending is blocked until the owner decides."""
    if amount_eur < 0:
        raise SpendError("Αρνητικό κόστος")
    try:
        b = active_budget(db, provider_key)
        row = held.row(db) if held else None
        before = spent_this_month(db, provider_key)
        if row is not None and row.created_at >= month_start():
            before -= Decimal(row.amount_eur)
        if row is None:
            row = SpendLedgerEntry(provider_key=provider_key, budget_id=b.id if b else None)
            db.add(row)
        row.amount_eur, row.description = amount_eur, description[:255]
        if b is None or before + amount_eur > Decimal(b.monthly_cap_eur):
            audit.record(db, "spend.overrun", provider=provider_key, amount=str(amount_eur))
        db.commit()
    except SQLAlchemyError:
        if held is None:
            raise
        db.rollback()  # the reservation is already in the ledger, and it is not less than this
        log.exception("Could not write the real cost of a paid call; its highest possible cost stays")
    if held:
        held.settled = True


def create_request(db: Session, provider_key: str, monthly_amount: Decimal, reason: str) -> SpendRequest:
    if get_provider(provider_key) is None:
        raise SpendError("Άγνωστη υπηρεσία")
    if monthly_amount <= 0:
        raise SpendError("Το ποσό πρέπει να είναι θετικό")
    req = SpendRequest(
        provider_key=provider_key,
        monthly_amount_eur=monthly_amount,
        reason=reason[:2000],
        expires_at=utcnow() + timedelta(days=REQUEST_TTL_DAYS),
    )
    db.add(req)
    audit.record(db, "spend.requested", provider=provider_key, amount=str(monthly_amount))
    db.commit()
    return req


def expire_stale_requests(db: Session) -> int:
    now = utcnow()
    stale = db.scalars(
        select(SpendRequest).where(SpendRequest.status == "pending", SpendRequest.expires_at <= now)
    ).all()
    for r in stale:
        r.status = "expired"
        r.decided_at = now
    if stale:
        db.commit()
    return len(stale)


def _revoke_existing(db: Session, provider_key: str) -> None:
    for b in db.scalars(
        select(ProviderBudget).where(
            ProviderBudget.provider_key == provider_key, ProviderBudget.status == "active"
        )
    ):
        b.status = "revoked"
        b.revoked_at = utcnow()


def decide_request(db: Session, request_id: int, approve: bool, user_id: int) -> SpendRequest:
    expire_stale_requests(db)
    req = db.get(SpendRequest, request_id)
    if req is None or req.status != "pending":
        raise SpendError("Το αίτημα δεν εκκρεμεί πια")
    req.status = "approved" if approve else "rejected"
    req.decided_at = utcnow()
    req.decided_by = user_id
    if approve:
        _revoke_existing(db, req.provider_key)
        db.add(
            ProviderBudget(
                provider_key=req.provider_key,
                monthly_cap_eur=req.monthly_amount_eur,
                approved_by=user_id,
                note=f"Approved request #{req.id}",
            )
        )
    audit.record(
        db, "spend.approved" if approve else "spend.rejected", user_id=user_id,
        provider=req.provider_key, request_id=req.id,
    )
    db.commit()
    return req


def set_budget(db: Session, provider_key: str, monthly_cap: Decimal, user_id: int) -> ProviderBudget:
    """Owner directly approves a budget (from the dashboard)."""
    if get_provider(provider_key) is None:
        raise SpendError("Άγνωστη υπηρεσία")
    if monthly_cap <= 0:
        raise SpendError("Το όριο πρέπει να είναι θετικό· για μηδέν, ανακάλεσέ το")
    _revoke_existing(db, provider_key)
    b = ProviderBudget(provider_key=provider_key, monthly_cap_eur=monthly_cap, approved_by=user_id)
    db.add(b)
    audit.record(db, "spend.budget_set", user_id=user_id, provider=provider_key, cap=str(monthly_cap))
    db.commit()
    return b


def revoke_budget(db: Session, provider_key: str, user_id: int) -> None:
    _revoke_existing(db, provider_key)
    audit.record(db, "spend.budget_revoked", user_id=user_id, provider=provider_key)
    db.commit()


def total_spent_this_month(db: Session) -> Decimal:
    total = db.scalar(
        select(func.coalesce(func.sum(SpendLedgerEntry.amount_eur), 0)).where(
            SpendLedgerEntry.created_at >= month_start()
        )
    )
    return Decimal(str(total or 0))
