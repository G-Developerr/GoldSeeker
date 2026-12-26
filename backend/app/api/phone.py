# ruff: noqa: E501
"""The GoldSeeker that runs by itself on the owner's phone: its link with this computer (services/phone_link.py)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import owner_user, secret_rate_limit, this_computer_only
from app.core.db import get_db
from app.models import User
from app.providers.data_repo import DataRepoError
from app.services import auth, phone_link

router = APIRouter(prefix="/api/phone", tags=["phone"])


def get_repo() -> phone_link.Factory:
    """Overridable in tests (no network)."""
    return phone_link.default_factory


class OnIn(BaseModel):
    password: str = Field(max_length=256)
    code: str = Field(max_length=10)
    token: str | None = Field(default=None, max_length=300)


class AnswerIn(BaseModel):
    device: str = Field(pattern=r"^[0-9a-f]{16}$")
    upto: int = Field(ge=1)
    yes: bool
    seal: str = Field(pattern=r"^[0-9a-f]{64}$")  # what the page showed
    also: list[int] = Field(default=[], max_length=5000)  # entries that look like something here, and are not


@router.get("")
def link_view(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return phone_link.view(db, user)


@router.post("/on", dependencies=[Depends(secret_rate_limit), Depends(this_computer_only)])
def link_on(
    body: OnIn, user: User = Depends(owner_user), db: Session = Depends(get_db),
    factory: phone_link.Factory = Depends(get_repo),
) -> dict:  # fmt: skip
    """Returns the pairing code. Asked again it shows the same one, always with password and 2FA."""
    try:
        auth.confirm_owner(db, user, body.password, body.code, here=True)
        svg = phone_link.turn_on(db, user, body.token, factory)
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    except phone_link.LinkError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {**phone_link.view(db, user), "qr_svg": svg}


@router.post("/off")
def link_off(
    user: User = Depends(owner_user), db: Session = Depends(get_db), factory: phone_link.Factory = Depends(get_repo),
) -> dict:
    """Needs no password: closing a door must always be easy."""
    return {"told": phone_link.turn_off(db, user, factory), **phone_link.view(db, user)}


@router.post("/sync")
def link_sync(
    user: User = Depends(owner_user), db: Session = Depends(get_db), factory: phone_link.Factory = Depends(get_repo),
) -> dict:
    try:
        phone_link.sync(db, factory)
    except DataRepoError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    except phone_link.LinkError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return phone_link.view(db, user)


@router.post("/answer", dependencies=[Depends(this_computer_only)])
def link_answer(body: AnswerIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        done = phone_link.answer(db, user, body.device, body.upto, body.yes, body.seal, body.also)
    except phone_link.LinkError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {**phone_link.view(db, user), **done}
