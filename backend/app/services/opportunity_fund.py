# ruff: noqa: E501
"""Opportunity Fund (Ταμείο Ευκαιριών): unused monthly crypto budget, with hard caps.

* Accrues only in completed months where the profile approved at that month's end allowed
  real money (phase "invest"): cap of that month minus regular buys of that month.
* Hard cap: the fund never holds more than FUND_MONTHS_CAP x the current monthly cap, and it
  is 0 whenever real money is not allowed now (e.g. the emergency reserve dropped).
* Using it needs the owner's explicit approval per asset: one use, valid 7 days, at most one
  monthly cap per approval. No answer = no.
* The fund only raises the BUDGET for that one buy. It never raises any risk limit
  (risk per position, monthly loss, drawdown freeze, open positions).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import month_key, month_start_utc, next_month
from app.models import FinancialProfileVersion, FundApproval, User
from app.schemas.finance import FinancialProfile
from app.services import audit
from app.services.finance_engine import compute_summary
from app.services.portfolio import Tx, money

ZERO = Decimal("0")
FUND_MONTHS_CAP = 3
APPROVAL_VALID = timedelta(days=7)
MAX_MONTHS_BACK = 36


class FundError(ValueError):
    pass


def _cap_at(db: Session, user: User, before) -> Decimal | None:  # type: ignore[no-untyped-def]
    """Monthly crypto cap of the profile approved last before `before`; None if not investing."""
    v = db.scalar(
        select(FinancialProfileVersion)
        .where(
            FinancialProfileVersion.user_id == user.id,
            FinancialProfileVersion.status.in_(("active", "superseded")),
            FinancialProfileVersion.decided_at.is_not(None),
            FinancialProfileVersion.decided_at < before,
        )
        .order_by(FinancialProfileVersion.decided_at.desc())
        .limit(1)
    )
    if v is None:
        return None
    s = compute_summary(FinancialProfile.model_validate(v.data))
    return s.crypto_monthly_cap if s.phase == "invest" else None


def state(db: Session, user: User, txs: list[Tx], current_cap: Decimal, real_money_allowed: bool) -> dict[str, Any]:
    first = db.scalar(
        select(FinancialProfileVersion.decided_at)
        .where(
            FinancialProfileVersion.user_id == user.id,
            FinancialProfileVersion.status.in_(("active", "superseded")),
            FinancialProfileVersion.decided_at.is_not(None),
        )
        .order_by(FinancialProfileVersion.decided_at)
        .limit(1)
    )
    now = utcnow()
    this_month = month_key(now)
    months: list[dict[str, Any]] = []
    accrued = ZERO
    if first is not None:
        m = month_key(first)
        count = 0
        while m < this_month and count < MAX_MONTHS_BACK:
            end = month_start_utc(next_month(m))
            cap = _cap_at(db, user, end)
            spent = sum(
                (t.cash for t in txs if t.kind == "buy" and not t.from_fund and month_key(t.executed_at) == m), ZERO
            )
            unused = max(ZERO, (cap or ZERO) - spent)
            accrued += unused
            months.append(
                {"month": m, "cap_eur": str(cap) if cap is not None else None,
                 "spent_eur": str(money(spent)), "unused_eur": str(money(unused))}
            )
            m, count = next_month(m), count + 1
    used = sum((t.cash for t in txs if t.kind == "buy" and t.from_fund), ZERO)
    hard_cap = money(current_cap * FUND_MONTHS_CAP) if real_money_allowed else ZERO
    balance = money(max(ZERO, min(accrued - used, hard_cap)))
    approvals = active_approvals(db, user)
    reserved = sum((Decimal(a.data["amount_eur"]) for a in approvals), ZERO)
    available = max(ZERO, balance - reserved)
    return {
        "accrued_eur": str(money(accrued)),
        "used_eur": str(money(used)),
        "hard_cap_eur": str(hard_cap),
        "balance_eur": str(balance),
        "reserved_eur": str(money(reserved)),
        "max_single_use_eur": str(money(min(available, current_cap if real_money_allowed else ZERO))),
        "frozen": not real_money_allowed,
        "months": months[-12:],
        "approvals": [approval_out(a) for a in approvals],
    }


def active_approvals(db: Session, user: User) -> list[FundApproval]:
    now = utcnow()
    return list(
        db.scalars(
            select(FundApproval)
            .where(
                FundApproval.user_id == user.id,
                FundApproval.used_at.is_(None),
                FundApproval.revoked_at.is_(None),
                FundApproval.expires_at > now,
            )
            .order_by(FundApproval.id)
        ).all()
    )


def active_approval(db: Session, user: User, symbol: str) -> FundApproval | None:
    return next((a for a in active_approvals(db, user) if a.symbol == symbol.upper()), None)


def approve(db: Session, user: User, symbol: str, amount: Decimal, fund_state: dict[str, Any]) -> FundApproval:
    symbol = symbol.upper()
    if fund_state["frozen"]:
        raise FundError("Το Ταμείο Ευκαιριών είναι παγωμένο: πραγματικά χρήματα δεν επιτρέπονται τώρα")
    if amount <= 0:
        raise FundError("Το ποσό πρέπει να είναι θετικό")
    if amount > Decimal(fund_state["max_single_use_eur"]):
        raise FundError(f"Μέγιστο ποσό για μία χρήση: €{fund_state['max_single_use_eur']}")
    if active_approval(db, user, symbol) is not None:
        raise FundError("Υπάρχει ήδη ενεργή έγκριση για αυτό το νόμισμα")
    a = FundApproval(
        user_id=user.id, symbol=symbol, data={"amount_eur": str(money(amount))}, expires_at=utcnow() + APPROVAL_VALID
    )
    db.add(a)
    audit.record(db, "fund.approved", user_id=user.id, symbol=symbol)
    db.commit()
    return a


def revoke(db: Session, user: User, approval_id: int) -> None:
    a = db.get(FundApproval, approval_id)
    if a is None or a.user_id != user.id or a.used_at is not None or a.revoked_at is not None:
        raise LookupError("Δεν βρέθηκε ενεργή έγκριση")
    a.revoked_at = utcnow()
    audit.record(db, "fund.revoked", user_id=user.id, symbol=a.symbol)
    db.commit()


def approval_out(a: FundApproval) -> dict[str, Any]:
    return {
        "id": a.id,
        "symbol": a.symbol,
        "amount_eur": a.data["amount_eur"],
        "created_at": a.created_at,
        "expires_at": a.expires_at,
    }
