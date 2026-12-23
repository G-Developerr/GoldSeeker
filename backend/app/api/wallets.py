from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RowId, owner_user
from app.core.db import get_db
from app.models import User
from app.providers.base import hurry
from app.services import audit
from app.services import wallets as svc

router = APIRouter(prefix="/api/wallets", tags=["wallets"])


class WalletIn(BaseModel):
    address: str = Field(max_length=2000)
    label: str = Field(default="", max_length=200)
    agreed: bool = False


def get_explorer() -> svc.ExplorerFactory:
    """Overridable in tests."""
    return svc.default_explorer


def get_gecko() -> svc.GeckoFactory:
    return svc.default_gecko


@router.get("")
def read(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return svc.view(db, user)


@router.post("")
def add(
    body: WalletIn, user: User = Depends(owner_user), db: Session = Depends(get_db),
    explorer: svc.ExplorerFactory = Depends(get_explorer), gecko: svc.GeckoFactory = Depends(get_gecko),
) -> dict[str, Any]:  # fmt: skip
    try:
        w = svc.add(db, user, body.address, body.label, body.agreed)
    except svc.WalletError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    audit.record(db, "wallet.added", user_id=user.id, network=w.network)
    db.commit()
    hurry()
    svc.check(db, w, explorer, gecko)
    return svc.view(db, user)


@router.post("/{wallet_id}/check")
def check(
    wallet_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db),
    explorer: svc.ExplorerFactory = Depends(get_explorer), gecko: svc.GeckoFactory = Depends(get_gecko),
) -> dict[str, Any]:  # fmt: skip
    try:
        w = svc.get(db, user, wallet_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    hurry()
    svc.check(db, w, explorer, gecko)
    return svc.view(db, user)


@router.delete("/{wallet_id}")
def remove(
    wallet_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        w = svc.get(db, user, wallet_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    audit.record(db, "wallet.removed", user_id=user.id, network=w.network)
    db.delete(w)
    db.commit()
    return svc.view(db, user)
