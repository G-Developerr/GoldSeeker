"""The first screen of the dashboard."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.db import get_db
from app.models import User
from app.services import today as svc

router = APIRouter(prefix="/api/today", tags=["today"])


@router.get("")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return svc.overview(db, user)
