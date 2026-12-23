from __future__ import annotations

from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.core.db import get_db
from app.models import User
from app.schemas.finance import FinanceSummary, FinancialProfile, MonthActual
from app.services import actuals
from app.services import portfolio as portfolio_svc
from app.services import profile as profile_svc
from app.services.finance_engine import (
    compute_summary,
    position_size_for_stop,
    with_recorded_holdings,
)
from app.services.protection import PROFILES

router = APIRouter(prefix="/api/finance", tags=["finance"])


class VersionIn(BaseModel):
    version: int


class ApproveIn(VersionIn):
    content_hash: str = Field(min_length=64, max_length=64)


@router.get("/profile")
def get_profile(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    active = profile_svc.get_by_status(db, user, "active")
    draft = profile_svc.get_by_status(db, user, "draft")
    return {
        "active": {"version": active.version, "data": active.data,
                   "approved_at": active.decided_at} if active else None,
        "draft": {"version": draft.version, "data": draft.data,
                  "content_hash": profile_svc.content_hash(draft.data),
                  "created_at": draft.created_at,
                  "changes": profile_svc.diff(active.data if active else None, draft.data),
                  "preview_summary": compute_summary(
                      FinancialProfile.model_validate(draft.data)).model_dump(mode="json")}
        if draft else None,
    }


@router.put("/profile/draft")
def save_draft(body: FinancialProfile, user: User = Depends(owner_user),
               db: Session = Depends(get_db)) -> dict:
    d = profile_svc.save_draft(db, user, body)
    return {"version": d.version, "status": d.status, "content_hash": profile_svc.content_hash(d.data)}


@router.post("/profile/approve")
def approve(body: ApproveIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        v = profile_svc.approve_draft(db, user, body.version, body.content_hash)
    except profile_svc.ProfileError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {"version": v.version, "status": v.status}


@router.post("/profile/reject")
def reject(body: VersionIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        profile_svc.reject_draft(db, user, body.version)
    except profile_svc.ProfileError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {"ok": True}


@router.get("/profile/history")
def history(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return profile_svc.history(db, user)


@router.get("/summary")
def summary(user: User = Depends(current_user), db: Session = Depends(get_db)) -> FinanceSummary | None:
    p = profile_svc.get_active_profile(db, user)
    if p is None:
        return None
    return with_recorded_holdings(p, compute_summary(p), portfolio_svc.recorded_value(db, user))


MONTH = Path(pattern=r"^20\d{2}-(0[1-9]|1[0-2])$")


@router.get("/months")
def months(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return actuals.overview(db, user)


@router.put("/months/{month}")
def save_month(body: MonthActual, month: str = MONTH, user: User = Depends(owner_user),
               db: Session = Depends(get_db)) -> dict:
    try:
        actuals.save(db, user, month, body)
    except actuals.ActualsError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return actuals.overview(db, user)


@router.delete("/months/{month}")
def delete_month(month: str = MONTH, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    if not actuals.delete(db, user, month):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν έχεις γράψει κάτι για αυτόν τον μήνα")
    return actuals.overview(db, user)


@router.get("/protection-profiles")
def protection_profiles() -> dict:
    return {k: v.model_dump(mode="json") for k, v in PROFILES.items()}


class PositionSizeIn(BaseModel):
    max_loss_eur: Decimal = Field(gt=0, le=Decimal("1e9"))
    entry: Decimal = Field(gt=0, le=Decimal("1e9"))
    stop: Decimal = Field(gt=0, le=Decimal("1e9"))
    round_trip_fee_pct: Decimal = Field(ge=0, le=20)
    min_fee_eur: Decimal = Field(default=Decimal("0"), ge=0, le=100)


@router.post("/position-size")
def position_size(body: PositionSizeIn, _: User = Depends(current_user)) -> dict:
    try:
        size = position_size_for_stop(body.max_loss_eur, body.entry, body.stop,
                                      body.round_trip_fee_pct, body.min_fee_eur)
    except InvalidOperation as e:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Το stop είναι υπερβολικά κοντά στην τιμή εισόδου"
        ) from e
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return {"position_size_eur": size}
