"""The first screen of the dashboard."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.api.learning import get_view_factory
from app.core.db import get_db
from app.models import User
from app.services import since_visit
from app.services import today as svc

router = APIRouter(prefix="/api/today", tags=["today"])


@router.get("")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return svc.overview(db, user)


@router.post("/visit")
def visit(
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_view_factory),
) -> dict | None:
    """The owner opened the digest: what is new since the time before."""
    src, close = factory()
    try:
        return since_visit.view(db, user, src)
    finally:
        close()
