from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RowId, current_user, owner_user
from app.core.db import get_db
from app.models import User
from app.services import watchlist as svc

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class AddIn(BaseModel):
    coingecko_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,119}$")


class UpdateIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)
    alert_below_eur: float | None = Field(default=None, gt=0, le=1e9)
    alert_above_eur: float | None = Field(default=None, gt=0, le=1e9)


@router.get("")
def list_items(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return svc.items(db, user)


@router.post("")
def add(body: AddIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        item = svc.add(db, user, body.coingecko_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except svc.WatchlistError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {"id": item.id}


@router.patch("/{item_id}")
def update(
    item_id: RowId, body: UpdateIn, user: User = Depends(owner_user), db: Session = Depends(get_db)
) -> dict:
    try:
        svc.update(db, user, item_id, body.model_dump(exclude_unset=True))
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except svc.WatchlistError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return {"ok": True}


@router.delete("/{item_id}")
def remove(item_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        svc.remove(db, user, item_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return {"ok": True}
