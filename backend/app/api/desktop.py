"""The desktop app's background engine: the owner's choices and stopping it."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import background
from app.api.deps import client_ip, current_user, owner_user, this_computer_only
from app.core.db import get_db
from app.models import User
from app.services import audit

router = APIRouter(prefix="/api/desktop", tags=["desktop"])


def _engine() -> background.Engine:
    if background.current is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Διαθέσιμο μόνο στην εφαρμογή υπολογιστή")
    return background.current


def _state() -> dict:
    if background.current is None:
        return {"supported": False, "background": False, "autostart": False, "autostart_blocked": False,
                "autostart_available": False, "system": background.system_name()}
    c = background.read_config(background.current.data_dir)
    can = background.autostart_available()
    return {"supported": True, "background": c["background"],
            "autostart": can and c["background"] and c["autostart"], "autostart_available": can,
            "autostart_blocked": background.autostart_blocked(), "system": background.system_name()}


@router.get("")
def desktop_state(_: User = Depends(current_user)) -> dict:
    return _state()


class DesktopIn(BaseModel):
    background: bool | None = None
    autostart: bool | None = None


@router.put("")
def desktop_update(
    body: DesktopIn, request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)
) -> dict:
    engine = _engine()
    changes = body.model_dump(exclude_none=True)
    background.sync_autostart(background.write_config(engine.data_dir, **changes))
    audit.record(db, "desktop.settings_changed", user_id=user.id, ip=client_ip(request), **changes)
    db.commit()
    return _state()


@router.post("/quit", dependencies=[Depends(this_computer_only)])
def desktop_quit(request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    engine = _engine()
    audit.record(db, "desktop.quit", user_id=user.id, ip=client_ip(request))
    db.commit()
    engine.stop()
    return {"ok": True}


@router.post("/stop", include_in_schema=False, dependencies=[Depends(this_computer_only)])
def desktop_stop(x_goldseeker_control: str | None = Header(default=None)) -> dict:
    """For this program itself (`--quit`): needs the token from the data folder, not a login."""
    engine = _engine()
    if not engine.token_ok(x_goldseeker_control):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Λάθος κλειδί")
    engine.stop()
    return {"ok": True}
