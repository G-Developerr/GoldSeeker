from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import Depends, HTTPException, Path, Request, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.device import on_phone
from app.models import User
from app.services import auth, phone_app

# The number of a row in an address. Beyond this the database itself refuses it with an error.
RowId = Annotated[int, Path(ge=1, le=2_147_483_647)]


def remote_ip(request: Request) -> str | None:
    """The owner's phone or tablet, already checked in app/main.py; None on this computer."""
    return getattr(request.state, "remote_ip", None)


def client_ip(request: Request) -> str | None:
    return remote_ip(request) or (request.client.host if request.client else None)


def this_computer_only(request: Request) -> None:
    if remote_ip(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Αυτό γίνεται μόνο από τον υπολογιστή του GoldSeeker")


def session_token(request: Request) -> str | None:
    return request.cookies.get(get_settings().session_cookie_name)


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    if on_phone():
        if (owner := phone_app.owner_of(db)) is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Δεν έχει συνδεθεί ακόμα με τον υπολογιστή")
        return owner
    token = session_token(request)
    user = auth.resolve_session(db, token) if token else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Δεν έχεις συνδεθεί")
    if remote_ip(request) and not user.totp_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, auth.REMOTE_NEEDS_TOTP)
    return user


def owner_user(user: User = Depends(current_user)) -> User:
    if user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Μόνο ο ιδιοκτήτης μπορεί να το κάνει αυτό")
    return user


class RateLimiter:
    """Small in-process sliding-window limiter (single-instance deployment)."""

    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window = window_seconds
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def __call__(self, request: Request) -> None:
        key = f"{request.url.path}:{client_ip(request)}"
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Πάρα πολλές προσπάθειες· περίμενε λίγο")
        q.append(now)

    def reset(self) -> None:
        self.hits.clear()


auth_rate_limit = RateLimiter(limit=10, window_seconds=60)
# Every signed-in action that asks for the password again: a stolen session must not be able to
# guess it.
secret_rate_limit = RateLimiter(limit=5, window_seconds=300)
