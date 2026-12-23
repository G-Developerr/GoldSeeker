from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.core.config import get_settings
from app.core.db import get_db
from app.models import User
from app.services import landscape

router = APIRouter(prefix="/api/market/landscape", tags=["market"])


@router.get("")
def read(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """The last reading at once; when it is old, a new one starts on its own."""
    if get_settings().research_enrich_after_cycle and landscape.due(db):
        landscape.refresh_in_background()
    return landscape.view(db)


@router.post("/refresh")
def refresh(_: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    landscape.refresh_in_background(force=True)
    return landscape.view(db)
