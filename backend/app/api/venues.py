from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.core.db import get_db
from app.models import User
from app.services import venues as svc

router = APIRouter(prefix="/api/venues", tags=["venues"])

Pct = Field(default=None, ge=0, le=50)


class VenueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    key: str
    name: str
    fee_model: str
    maker_fee_pct: Decimal | None
    taker_fee_pct: Decimal | None
    flat_fee_pct: Decimal | None
    min_fee_eur: Decimal | None
    spread_estimate_pct: Decimal | None
    supports_limit_orders: bool
    enabled: bool
    is_active: bool
    mica_status: str
    fees_source_url: str | None
    fees_verified_at: datetime | None
    notes: str | None


class VenueUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    fee_model: Literal["maker_taker", "flat"] | None = None
    maker_fee_pct: Decimal | None = Pct
    taker_fee_pct: Decimal | None = Pct
    flat_fee_pct: Decimal | None = Pct
    min_fee_eur: Decimal | None = Field(default=None, ge=0, le=1000)
    spread_estimate_pct: Decimal | None = Pct
    supports_limit_orders: bool | None = None
    mica_status: Literal["unverified", "owner_verified", "not_authorised"] | None = None
    fees_source_url: str | None = Field(default=None, max_length=500, pattern=r"^https://")
    notes: str | None = Field(default=None, max_length=2000)


class VenueCreate(BaseModel):
    key: str = Field(min_length=2, max_length=48, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=120)


class ModeIn(BaseModel):
    mode: Literal["active_only", "cheapest_enabled"]


class EnabledIn(BaseModel):
    enabled: bool


def _err(e: svc.VenueError) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.get("")
def list_venues(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return {
        "mode": svc.get_mode(db),
        "venues": [VenueOut.model_validate(v) for v in svc.list_venues(db)],
    }


@router.post("")
def create_venue(body: VenueCreate, user: User = Depends(owner_user),
                 db: Session = Depends(get_db)) -> VenueOut:
    try:
        return VenueOut.model_validate(svc.create_venue(db, body.key, body.name, user.id))
    except svc.VenueError as e:
        raise _err(e) from e


@router.patch("/{key}")
def update_venue(key: str, body: VenueUpdate, user: User = Depends(owner_user),
                 db: Session = Depends(get_db)) -> VenueOut:
    try:
        v = svc.update_venue(db, key, body.model_dump(exclude_unset=True), user.id)
    except svc.VenueError as e:
        raise _err(e) from e
    return VenueOut.model_validate(v)


@router.post("/{key}/activate")
def activate(key: str, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> VenueOut:
    try:
        return VenueOut.model_validate(svc.activate(db, key, user.id))
    except svc.VenueError as e:
        raise _err(e) from e


@router.post("/{key}/enabled")
def set_enabled(key: str, body: EnabledIn, user: User = Depends(owner_user),
                db: Session = Depends(get_db)) -> VenueOut:
    try:
        return VenueOut.model_validate(svc.set_enabled(db, key, body.enabled, user.id))
    except svc.VenueError as e:
        raise _err(e) from e


@router.put("/mode")
def set_mode(body: ModeIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    svc.set_mode(db, body.mode, user.id)
    return {"mode": body.mode}


@router.get("/fees/compare")
def compare(amount: Decimal, order_type: Literal["limit", "market"] = "limit",
            _: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    if amount <= 0 or amount > Decimal("1000000"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid amount")
    return [e.__dict__ for e in svc.compare_fees(db, amount, order_type)]
