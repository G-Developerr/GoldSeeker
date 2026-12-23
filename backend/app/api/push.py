"""Notifications on the owner's phone and tablet (services/push.py)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import owner_user, session_token
from app.core.db import get_db
from app.core.security import hash_token
from app.models import User, UserSession
from app.services import audit, channels, notifications, push

router = APIRouter(prefix="/api/push", tags=["push"])


class DeviceIn(BaseModel):
    endpoint: str = Field(min_length=20, max_length=1000)
    p256dh: str = Field(pattern=r"^[A-Za-z0-9_-]{80,100}$")
    auth: str = Field(pattern=r"^[A-Za-z0-9_-]{16,40}$")
    renew: bool = False  # sent by itself when the app opens; only the owner's press adds a device


def _session(db: Session, request: Request) -> UserSession:
    token = hash_token(session_token(request) or "")
    row = db.scalar(select(UserSession).where(UserSession.token_hash == token))
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Δεν έχεις συνδεθεί")
    return row


def _out(db: Session, request: Request) -> dict[str, Any]:
    here = _session(db, request).id
    return {
        "key": push.public_key(db),
        "devices": [
            {"id": d["id"], "user_agent": d["agent"], "added_at": d["added_at"], "this": d["session"] == here}
            for d in push.devices(db)
        ],
    }


@router.get("")
def state(request: Request, _: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return _out(db, request)


@router.post("/devices")
def add(body: DeviceIn, request: Request, user: User = Depends(owner_user),
        db: Session = Depends(get_db)) -> dict[str, Any]:
    if body.renew and not push.known(db, body.endpoint):  # removed from another device meanwhile
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Αυτή η συσκευή έχει αφαιρεθεί από τις ειδοποιήσεις")
    try:
        push.add(db, _session(db, request), body.endpoint, body.p256dh, body.auth)
    except channels.ChannelError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    if not body.renew:  # a renewal leaves the owner's choice of channels alone
        notifications.set_prefs(db, user, {"channels": {"push": True}})
        audit.record(db, "notifications.device_added", user_id=user.id)
    db.commit()
    return _out(db, request)


@router.delete("/devices/{device_id}")
def remove(device_id: str, request: Request, user: User = Depends(owner_user),
           db: Session = Depends(get_db)) -> dict[str, Any]:
    if not push.remove(db, device_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Αυτή η συσκευή έχει ήδη αφαιρεθεί")
    if not push.devices(db):
        notifications.set_prefs(db, user, {"channels": {"push": False}})
    audit.record(db, "notifications.device_removed", user_id=user.id)
    db.commit()
    return _out(db, request)
