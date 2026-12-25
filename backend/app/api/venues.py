from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, computed_field
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.core.db import get_db
from app.models import User
from app.providers.base import ProviderError
from app.services import audit
from app.services import listings as listing_svc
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

    @computed_field
    def fees_checked_on(self) -> date | None:
        """The day the fees were read on the platform's public page; None when they are the owner's own."""
        return svc.fees_checked_on(self.key, self.fees_verified_at)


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
    # "I checked these fees in my own account" (marks them verified even if unchanged).
    fees_confirmed: bool | None = None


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
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Μη έγκυρο ποσό")
    return [e.__dict__ for e in svc.compare_fees(db, amount, order_type)]


# --- Listings: which coins can actually be bought on each venue (Phase 2) ---


class OwnerListingsIn(BaseModel):
    symbols: str = Field(max_length=20000, description="Comma/space separated base symbols, e.g. BTC, ETH")


def get_listing_providers():  # type: ignore[no-untyped-def]
    """Overridable in tests."""
    from app.providers.registry import default_providers

    return default_providers


@router.get("/listings/summary")
def listings_summary(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return {"api_venues": sorted(listing_svc.API_VENUES), "venues": listing_svc.summary(db)}


@router.get("/{key}/listings")
def get_listings(key: str, _: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    listed = listing_svc.get_listed(db, key)
    return {"venue_key": key, "known": listed is not None, "symbols": sorted(listed or [])}


@router.put("/{key}/listings")
def put_listings(key: str, body: OwnerListingsIn, user: User = Depends(owner_user),
                 db: Session = Depends(get_db)) -> dict:
    try:
        svc.get_venue(db, key)
        n = listing_svc.set_owner_listings(db, key, body.symbols, user.id)
    except (svc.VenueError, listing_svc.ListingError) as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return {"venue_key": key, "count": n}


@router.post("/{key}/listings/sync")
def sync_listings(key: str, user: User = Depends(owner_user), db: Session = Depends(get_db),
                  factory=Depends(get_listing_providers)) -> dict:  # type: ignore[no-untyped-def]
    if key not in listing_svc.API_VENUES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Αυτό το ανταλλακτήριο ενημερώνεται χειροκίνητα")
    providers = factory()
    try:
        n = listing_svc.sync_from_api(db, key, providers)
    except listing_svc.ListingError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    except ProviderError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Η πηγή δεν απάντησε: {e}") from e
    finally:
        providers.close()
    audit.record(db, "venue.listings_synced", user_id=user.id, venue=key, count=n)
    db.commit()
    return {"venue_key": key, "count": n}
