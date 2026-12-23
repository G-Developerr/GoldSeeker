# ruff: noqa: E501
"""The owner's decision journal. Everything here is readable by the owner only."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RowId, owner_user
from app.api.learning import CG_ID
from app.core.db import get_db, utcnow
from app.models import User
from app.services import journal

router = APIRouter(prefix="/api/journal", tags=["journal"])


class EntryIn(BaseModel):
    source: Literal["real", "paper", "idea"]
    trade_id: int | None = Field(default=None, ge=1, le=2_147_483_647)
    action: Literal["skip", "hold"] | None = None
    coingecko_id: str | None = Field(default=None, pattern=CG_ID)
    reasons: list[str] = Field(min_length=1, max_length=20)
    confidence: int = Field(ge=1, le=3)
    horizon_days: int = Field(ge=1, le=365)
    text: str | None = Field(default=None, max_length=journal.TEXT_MAX)
    against: str | None = Field(default=None, max_length=journal.TEXT_MAX)


class EntryPatch(BaseModel):
    reasons: list[str] | None = Field(default=None, min_length=1, max_length=20)
    confidence: int | None = Field(default=None, ge=1, le=3)
    horizon_days: int | None = Field(default=None, ge=1, le=365)
    text: str | None = Field(default=None, max_length=journal.TEXT_MAX)
    against: str | None = Field(default=None, max_length=journal.TEXT_MAX)
    lesson: str | None = Field(default=None, max_length=journal.TEXT_MAX)


@router.get("")
def overview(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return journal.overview(db, user)


@router.get("/pending")
def pending(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return journal.pending(db, user)


@router.post("")
def create(body: EntryIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        r = journal.create(db, user, **body.model_dump())
    except journal.JournalError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return journal.out(r, utcnow())


@router.patch("/{entry_id}")
def update(entry_id: RowId, body: EntryPatch, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    # An empty text clears it; an empty choice means "leave it as it is".
    changes = {k: v for k, v in changes.items() if v is not None or k in ("text", "against", "lesson")}
    try:
        r = journal.update(db, user, entry_id, changes)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except journal.JournalError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return journal.out(r, utcnow())


@router.delete("/{entry_id}")
def delete(entry_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, bool]:
    try:
        journal.delete(db, user, entry_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return {"ok": True}
