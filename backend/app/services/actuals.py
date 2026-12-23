# ruff: noqa: E501
"""What the owner really earned and spent each month, next to the plan of the approved profile.

Written by the owner, encrypted, never sent to an AI provider. It never changes a limit by itself: the limits
come from the profile the owner approved. When three complete months show higher expenses (or lower income) than
the profile, the page says so and the owner decides whether to update it.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import month_key, month_start_utc, next_month
from app.models import FinancialProfileVersion, MonthlyActual, User
from app.schemas.finance import FinancialProfile, MonthActual
from app.services.portfolio import money

ZERO = Decimal("0")
MONTHS_BACK = 24
AVERAGE_OF = 3
TOLERANCE = Decimal("0.05")  # a difference under 5 % of the plan is ordinary


class ActualsError(ValueError):
    """Shown to the owner (Greek)."""


def _profile_of(db: Session, user: User, month: str) -> FinancialProfile | None:
    """The profile that held at the end of that month; before the first one, the first one."""
    q = select(FinancialProfileVersion).where(
        FinancialProfileVersion.user_id == user.id, FinancialProfileVersion.status.in_(("active", "superseded")),
        FinancialProfileVersion.decided_at.is_not(None),
    )
    held = db.scalars(q.where(FinancialProfileVersion.decided_at < month_start_utc(next_month(month)))
                      .order_by(FinancialProfileVersion.decided_at.desc()).limit(1)).first()
    v = held or db.scalars(q.order_by(FinancialProfileVersion.decided_at).limit(1)).first()
    return FinancialProfile.model_validate(v.data) if v else None


def _plan(p: FinancialProfile | None) -> dict[str, Any] | None:
    if p is None:
        return None
    rows = [{"label": e.label, "category": e.category, "amount": e.monthly_amount} for e in p.expenses]
    rows += [{"label": x.label, "category": "debt", "amount": x.monthly_payment} for x in p.liabilities if x.monthly_payment > 0]
    income = sum((i.monthly_amount for i in p.income), ZERO)
    return {"income": income, "expenses": rows, "total": sum((r["amount"] for r in rows), ZERO)}


def _check(month: str) -> None:
    now = month_key(utcnow())
    y, m = (int(x) for x in now.split("-"))
    first = f"{(y * 12 + m - 1 - MONTHS_BACK) // 12}-{(y * 12 + m - 1 - MONTHS_BACK) % 12 + 1:02d}"
    if month > now:
        raise ActualsError("Αυτός ο μήνας δεν έχει έρθει ακόμα")
    if month < first:
        raise ActualsError(f"Μέχρι {MONTHS_BACK} μήνες πίσω")


def save(db: Session, user: User, month: str, body: MonthActual) -> None:
    _check(month)
    row = db.scalar(select(MonthlyActual).where(MonthlyActual.user_id == user.id, MonthlyActual.month == month))
    data = body.model_dump(mode="json")
    if row is None:
        db.add(MonthlyActual(user_id=user.id, month=month, data=data))
    else:
        row.data, row.updated_at = data, utcnow()
    db.commit()


def delete(db: Session, user: User, month: str) -> bool:
    row = db.scalar(select(MonthlyActual).where(MonthlyActual.user_id == user.id, MonthlyActual.month == month))
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def _s(v: Decimal | None) -> str | None:
    return None if v is None else str(money(v))


def _month(month: str, row: MonthlyActual, plan: dict[str, Any] | None, current: str) -> dict[str, Any]:
    a = MonthActual.model_validate(row.data)
    spent = sum((e.amount for e in a.expenses if e.amount is not None), ZERO)
    missing = sum(e.amount is None for e in a.expenses)
    known = missing == 0 and bool(a.expenses)
    return {
        "month": month, "income": _s(a.income), "expenses": [e.model_dump(mode="json") for e in a.expenses],
        "spent": _s(spent), "missing": missing, "running": month == current,
        # Complete: every line has an amount, so the total can be compared with the plan.
        "complete": known and a.income is not None and month != current,
        "left": _s(a.income - spent) if known and a.income is not None else None,
        "planned_income": _s(plan["income"]) if plan else None, "planned_spent": _s(plan["total"]) if plan else None,
        "over_plan": _s(spent - plan["total"]) if plan and known else None,
        "updated_at": row.updated_at,
    }  # fmt: skip


def overview(db: Session, user: User) -> dict[str, Any]:
    current = month_key(utcnow())
    rows = db.scalars(select(MonthlyActual).where(MonthlyActual.user_id == user.id).order_by(MonthlyActual.month.desc()).limit(MONTHS_BACK + 1)).all()
    months = [_month(r.month, r, _plan(_profile_of(db, user, r.month)), current) for r in rows]
    plan = _plan(_profile_of(db, user, current))
    # The month that has just ended is the one to write down; the running one fills in as it goes.
    last = month_key(month_start_utc(current) - timedelta(days=1))
    return {
        "months": months, "current": current, "last": last,
        "template": [{"label": r["label"], "category": r["category"], "planned": _s(r["amount"])} for r in plan["expenses"]] if plan else [],
        "planned_income": _s(plan["income"]) if plan else None,
        "average": _average([m for m in months if m["complete"]][:AVERAGE_OF], plan),
    }  # fmt: skip


def _average(done: list[dict[str, Any]], plan: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"months": len(done), "needed": AVERAGE_OF, "spent": None, "income": None, "finding": None}
    if len(done) < AVERAGE_OF:
        return out
    spent = sum((Decimal(m["spent"]) for m in done), ZERO) / len(done)
    income = sum((Decimal(m["income"]) for m in done), ZERO) / len(done)
    out |= {"spent": _s(spent), "income": _s(income)}
    if plan is None:
        return out
    more, less = spent - plan["total"], plan["income"] - income
    if more > plan["total"] * TOLERANCE and more > 0 or less > plan["income"] * TOLERANCE and less > 0:
        out["finding"] = "worse"  # the limits are computed from money that is not there
    elif more < -plan["total"] * TOLERANCE or less < -plan["income"] * TOLERANCE:
        out["finding"] = "better"
    else:
        out["finding"] = "same"
    return out
