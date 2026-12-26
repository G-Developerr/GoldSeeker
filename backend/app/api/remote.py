"""The owner's phone and tablet: turn their access on or off, and see what is still missing."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner_user, remote_ip, secret_rate_limit, this_computer_only
from app.core.db import get_db
from app.models import User
from app.services import audit, auth, remote

router = APIRouter(prefix="/api/remote", tags=["remote"])


def _remote(request: Request) -> remote.Remote:
    r: remote.Remote | None = getattr(request.app.state, "remote", None)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Διαθέσιμο μόνο στην εφαρμογή υπολογιστή")
    return r


def _state(request: Request, user: User) -> dict:
    r: remote.Remote | None = getattr(request.app.state, "remote", None)
    here = {"totp_enabled": user.totp_enabled, "remote": remote_ip(request) is not None}
    if r is None:
        return {"supported": False, "enabled": False, "url": None, "installed": False, "ready": False,
                "working": False, "problem": None, "link": None, "devices": [], "qr_svg": None, **here}
    out = r.status()
    return {**out, "qr_svg": remote.qr_svg(out["url"]) if out["url"] else None, **here}


@router.get("")
def remote_state(request: Request, user: User = Depends(current_user)) -> dict:
    return _state(request, user)


class TurnOnIn(BaseModel):
    password: str = Field(max_length=256)
    code: str = Field(max_length=10)


@router.post("/on", dependencies=[Depends(secret_rate_limit), Depends(this_computer_only)])
def remote_on(body: TurnOnIn, request: Request, user: User = Depends(owner_user),
              db: Session = Depends(get_db)) -> dict:
    r = _remote(request)
    try:
        auth.confirm_owner(db, user, body.password, body.code, here=True)
        r.turn_on()
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    except remote.RemoteError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "tailscale", "message": str(e),
                                                       "link": e.link}) from e
    audit.record(db, "remote.on", user_id=user.id, ip=client_ip(request))
    db.commit()
    return _state(request, user)


@router.post("/off")
def remote_off(request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    """Needs no password: closing a door must always be easy. Every other device is signed out too."""
    closed = _remote(request).turn_off()
    n = auth.revoke_other_devices(user)
    audit.record(db, "remote.off", user_id=user.id, ip=client_ip(request), sessions_revoked=n)
    db.commit()
    return {"ok": True, "tailscale_told": closed.told, "saved": closed.saved, "sessions_revoked": n}
