from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.models import User
from app.services import auth


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def session_token(request: Request) -> str | None:
    return request.cookies.get(get_settings().session_cookie_name)


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = session_token(request)
    user = auth.resolve_session(db, token) if token else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Δεν έχεις συνδεθεί")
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
