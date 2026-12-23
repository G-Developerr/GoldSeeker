from __future__ import annotations

import io

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    RowId,
    auth_rate_limit,
    client_ip,
    current_user,
    remote_ip,
    secret_rate_limit,
    session_token,
    this_computer_only,
)
from app.core.config import get_settings
from app.core.db import get_db, utcnow
from app.core.security import WeakPasswordError
from app.models import User
from app.services import account_safety, audit, auth

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SetupIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=1, max_length=256)
    remember: bool = False


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=10)
    remember: bool = False


class MeOut(BaseModel):
    username: str
    role: str
    totp_enabled: bool
    # Opened from the owner's phone or tablet, not on the computer that runs the app.
    remote: bool = False


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class TotpCodeIn(BaseModel):
    code: str = Field(max_length=10)


class TotpDisableIn(BaseModel):
    password: str = Field(max_length=256)
    code: str = Field(max_length=10)


def _set_cookie(request: Request, response: Response, token: str, max_age_s: int, persistent: bool) -> None:
    """With "remember me" the cookie survives closing the app; without it, it is a session cookie
    (gone when the browser/window closes). The server-side expiry applies in both cases."""
    s = get_settings()
    response.set_cookie(
        s.session_cookie_name,
        token,
        max_age=max_age_s if persistent else None,
        httponly=True,
        secure=s.cookie_secure or remote_ip(request) is not None,
        samesite="strict",
        path="/",
    )


def _me(request: Request, u: User) -> MeOut:
    return MeOut(username=u.username, role=u.role, totp_enabled=u.totp_enabled,
                 remote=remote_ip(request) is not None)


@router.get("/status")
def setup_status(db: Session = Depends(get_db)) -> dict:
    return {"setup_required": auth.user_count(db) == 0}


@router.post("/setup", dependencies=[Depends(auth_rate_limit), Depends(this_computer_only)])
def setup(body: SetupIn, request: Request, response: Response, db: Session = Depends(get_db)) -> MeOut:
    try:
        user = auth.create_owner(db, body.username, body.password, ip=client_ip(request))
    except auth.SetupClosedError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except WeakPasswordError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    result = auth.login(db, body.username, body.password, None, client_ip(request),
                        request.headers.get("user-agent"), remember=body.remember)
    _set_cookie(request, response, result.token, result.max_age_s, body.remember)
    return _me(request, user)


@router.post("/login", dependencies=[Depends(auth_rate_limit)])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> MeOut:
    try:
        result = auth.login(db, body.username, body.password, body.totp_code, client_ip(request),
                            request.headers.get("user-agent"), remember=body.remember,
                            remote=remote_ip(request) is not None)
    except auth.TotpRequiredError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, {"code": "totp_required",
                                                           "message": str(e)}) from e
    except auth.LockedError as e:
        raise HTTPException(status.HTTP_423_LOCKED, str(e)) from e
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from e
    _set_cookie(request, response, result.token, result.max_age_s, body.remember)
    return _me(request, result.user)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    token = session_token(request)
    if token:
        auth.logout(db, token, ip=client_ip(request))
    response.delete_cookie(get_settings().session_cookie_name, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request, user: User = Depends(current_user)) -> MeOut:
    return _me(request, user)


@router.post("/password", dependencies=[Depends(secret_rate_limit)])
def change_password(body: PasswordChangeIn, request: Request, user: User = Depends(current_user),
                    db: Session = Depends(get_db)) -> dict:
    try:
        auth.change_password(db, user, body.current_password, body.new_password,
                             session_token(request) or "")
    except WeakPasswordError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return {"ok": True}


@router.post("/totp/begin")
def totp_begin(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    try:
        uri = auth.totp_begin(db, user)
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return {"otpauth_uri": uri, "qr_svg": buf.getvalue().decode()}


@router.post("/totp/confirm", dependencies=[Depends(auth_rate_limit)])
def totp_confirm(body: TotpCodeIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    try:
        auth.totp_confirm(db, user, body.code)
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return {"ok": True}


@router.get("/safety")
def safety(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return account_safety.overview(db, user)


@router.post("/totp/disable", dependencies=[Depends(secret_rate_limit)])
def totp_disable(body: TotpDisableIn, request: Request, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    remote = getattr(request.app.state, "remote", None)
    if remote is not None and remote.access is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Οι άλλες συσκευές σου μπαίνουν μόνο με 2FA. Κλείσε πρώτα την πρόσβασή τους "
                            "στη σελίδα «Κινητό & τάμπλετ».")
    try:
        auth.totp_disable(db, user, body.password, body.code)
    except auth.AuthError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return {"ok": True}


@router.get("/sessions")
def sessions(request: Request, user: User = Depends(current_user)) -> list[dict]:
    from app.core.security import hash_token

    current = hash_token(session_token(request) or "")
    now = utcnow()
    newest = sorted(user.sessions, key=lambda s: s.created_at, reverse=True)
    # Whatever is still signed in is always there, however old: it may be a lost phone.
    shown = [s for i, s in enumerate(newest) if i < 20 or (s.revoked_at is None and s.expires_at > now)]
    return [
        {
            "id": s.id,
            "created_at": s.created_at,
            "last_seen_at": s.last_seen_at,
            "expires_at": s.expires_at,
            "ip": s.ip,
            "user_agent": s.user_agent,
            "current": s.token_hash == current,
            "revoked": s.revoked_at is not None,
        }
        for s in shown
    ]


@router.post("/sessions/revoke-others")
def revoke_others(request: Request, user: User = Depends(current_user),
                  db: Session = Depends(get_db)) -> dict:
    n = auth.revoke_all_sessions(db, user, except_token=session_token(request))
    db.commit()
    return {"revoked": n}


@router.post("/sessions/{session_id}/revoke")
def revoke_one(session_id: RowId, request: Request, user: User = Depends(current_user),
               db: Session = Depends(get_db)) -> dict:
    """A lost phone, for example. The other sessions stay."""
    if not auth.revoke_session(db, user, session_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Αυτή η σύνδεση δεν υπάρχει ή έχει ήδη κλείσει")
    audit.record(db, "auth.session_revoked", user_id=user.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}
