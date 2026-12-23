from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RowId, current_user, owner_user
from app.core.db import get_db
from app.models import ProviderBudget, SpendLedgerEntry, SpendRequest, User
from app.services import spend_guard as sg
from app.services.providers import PROVIDERS

router = APIRouter(prefix="/api/spend", tags=["rule-1-spend"])


class BudgetIn(BaseModel):
    provider_key: str = Field(max_length=64)
    monthly_cap_eur: Decimal = Field(gt=0, le=10000)


class DecisionIn(BaseModel):
    approve: bool


@router.get("/overview")
def overview(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    sg.expire_stale_requests(db)
    providers = []
    for p in PROVIDERS:
        b = sg.active_budget(db, p.key)
        providers.append({
            "key": p.key, "name": p.name, "category": p.category, "paid": p.paid,
            "phase": p.phase, "docs_url": p.docs_url, "notes": p.notes,
            "budget_eur": b.monthly_cap_eur if b else None,
            "spent_this_month_eur": sg.spent_this_month(db, p.key),
            "locked": p.paid and b is None,
        })
    pending = db.scalars(select(SpendRequest).where(SpendRequest.status == "pending")
                         .order_by(SpendRequest.created_at.desc())).all()
    return {
        "rule": "No money is spent without the owner's explicit approval.",
        "total_spent_this_month_eur": sg.total_spent_this_month(db),
        "providers": providers,
        "pending_requests": [
            {"id": r.id, "provider_key": r.provider_key, "monthly_amount_eur": r.monthly_amount_eur,
             "reason": r.reason, "created_at": r.created_at, "expires_at": r.expires_at}
            for r in pending
        ],
    }


@router.get("/ledger")
def ledger(_: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(SpendLedgerEntry).order_by(SpendLedgerEntry.created_at.desc())
                      .limit(200)).all()
    return [{"provider_key": r.provider_key, "amount_eur": r.amount_eur,
             "description": r.description, "created_at": r.created_at} for r in rows]


@router.get("/budgets/history")
def budget_history(_: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(ProviderBudget).order_by(ProviderBudget.approved_at.desc())
                      .limit(100)).all()
    return [{"provider_key": r.provider_key, "monthly_cap_eur": r.monthly_cap_eur,
             "status": r.status, "approved_at": r.approved_at, "revoked_at": r.revoked_at}
            for r in rows]


@router.post("/budgets")
def set_budget(body: BudgetIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        b = sg.set_budget(db, body.provider_key, body.monthly_cap_eur, user.id)
    except sg.SpendError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return {"provider_key": b.provider_key, "monthly_cap_eur": b.monthly_cap_eur}


@router.delete("/budgets/{provider_key}")
def revoke_budget(provider_key: str, user: User = Depends(owner_user),
                  db: Session = Depends(get_db)) -> dict:
    sg.revoke_budget(db, provider_key, user.id)
    return {"ok": True}


@router.post("/requests/{request_id}/decision")
def decide(request_id: RowId, body: DecisionIn, user: User = Depends(owner_user),
           db: Session = Depends(get_db)) -> dict:
    try:
        r = sg.decide_request(db, request_id, body.approve, user.id)
    except sg.SpendError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {"id": r.id, "status": r.status}
