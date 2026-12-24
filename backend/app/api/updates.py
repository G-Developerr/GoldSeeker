"""«Ενημέρωση»: a newer version of the app itself (services/updates.py)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user, secret_rate_limit, this_computer_only
from app.core.db import get_db
from app.models import User
from app.services import updates

router = APIRouter(prefix="/api/updates", tags=["updates"])


def get_repo_factory() -> updates.RepoFactory:
    """Overridable in tests (no network)."""
    return updates.default_repo


class KeyIn(BaseModel):
    token: str = Field(min_length=20, max_length=300)


@router.get("")
def updates_state(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return updates.view(db)


@router.post("/check")
def updates_check(
    _: User = Depends(owner_user), db: Session = Depends(get_db),
    factory: updates.RepoFactory = Depends(get_repo_factory),
) -> dict[str, Any]:
    updates.look(db, factory)
    return updates.view(db)


@router.post("/install", dependencies=[Depends(this_computer_only)])
def updates_install(
    user: User = Depends(owner_user), db: Session = Depends(get_db),
    factory: updates.RepoFactory = Depends(get_repo_factory),
) -> dict[str, Any]:
    try:
        updates.install(db, user, factory)
    except updates.UpdateRefused as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return updates.view(db)


@router.put("/key", dependencies=[Depends(secret_rate_limit)])
def updates_key(
    body: KeyIn, user: User = Depends(owner_user), db: Session = Depends(get_db),
    factory: updates.RepoFactory = Depends(get_repo_factory),
) -> dict[str, Any]:
    try:
        updates.save_token(db, user, body.token, factory)
    except updates.UpdateRefused as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return updates.view(db)


@router.delete("/key")
def updates_key_delete(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    updates.delete_token(db, user)
    return updates.view(db)
