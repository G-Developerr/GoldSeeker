"""Requests for what the app cannot do yet or what broke (services/improvements.py)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RowId, owner_user, secret_rate_limit
from app.core.db import get_db
from app.models import User
from app.providers.github_issues import IssuesError
from app.services import improvements

router = APIRouter(prefix="/api/improvements", tags=["improvements"])


def get_issues_factory() -> improvements.IssuesFactory:
    """Overridable in tests (no network)."""
    return improvements.default_issues


@contextmanager
def _greek_errors() -> Iterator[None]:
    try:
        yield
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except (improvements.ImprovementError, IssuesError) as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e


class DraftIn(BaseModel):
    kind: Literal["missing", "broken", "idea"]
    words: str | None = Field(default=None, max_length=improvements.WORDS_MAX)
    # Instead of words: an answer of the assistant that did not help. Its question is used, never the answer.
    message_id: int | None = Field(default=None, ge=1, le=2_147_483_647)


class EditIn(BaseModel):
    title: str = Field(max_length=improvements.TITLE_MAX)
    text: str = Field(max_length=improvements.TEXT_MAX)


class PageErrorIn(BaseModel):
    page: str = Field(max_length=120, pattern=r"^/[a-z0-9\-/]*$")
    name: str = Field(max_length=60, pattern=r"^[A-Za-z]+$")
    message: str = Field(default="", max_length=300)


class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=300)


@router.get("")
def overview(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return improvements.overview(db, user)


@router.post("")
def create(body: DraftIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    with _greek_errors():
        words, answered = body.words or "", False
        if body.message_id is not None:
            words, answered = improvements.asked_at(db, body.message_id)
        return improvements.out(improvements.draft(db, user, body.kind, words, answered=answered), user)


@router.post("/send")
def create_and_send(body: DraftIn, user: User = Depends(owner_user), db: Session = Depends(get_db),
                    factory: improvements.IssuesFactory = Depends(get_issues_factory)) -> dict[str, Any]:
    """One press. When it cannot leave, the written request comes back with the reason."""
    item, problem = create(body, user, db), None
    try:
        item = improvements.out(improvements.send(db, user, item["id"], factory), user)
    except improvements.ImprovementError as e:
        problem = str(e)
    seen = improvements.overview(db, user)
    item = next((i for i in seen["items"] if i["id"] == item["id"]), item)
    link = {k: seen[k] for k in ("connected", "refused", "proven", "key")}
    return {"item": item, "problem": problem, **link}


@router.post("/page-error")
def page_error(body: PageErrorIn, user: User = Depends(owner_user),
               db: Session = Depends(get_db)) -> dict[str, Any]:
    """A page of the app that could not be drawn."""
    error = f"{body.name}: {improvements.clean_words(body.message, user)}"
    row = improvements.noticed(db, f"σελίδα {body.page}", error, user=user)
    return {"id": row.id if row else None}


@router.post("/refresh")
def refresh(user: User = Depends(owner_user), db: Session = Depends(get_db),
            factory: improvements.IssuesFactory = Depends(get_issues_factory)) -> dict[str, Any]:
    with _greek_errors():
        improvements.refresh(db, user, factory)
    return improvements.overview(db, user)


@router.put("/token", dependencies=[Depends(secret_rate_limit)])
def save_token(body: TokenIn, user: User = Depends(owner_user), db: Session = Depends(get_db),
               factory: improvements.IssuesFactory = Depends(get_issues_factory)) -> dict[str, Any]:
    with _greek_errors():
        return improvements.save_token(db, user, body.token, factory)


@router.delete("/token")
def delete_token(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    improvements.delete_token(db, user)
    return {"connected": False}


@router.patch("/{request_id}")
def edit(request_id: RowId, body: EditIn, user: User = Depends(owner_user),
         db: Session = Depends(get_db)) -> dict[str, Any]:
    with _greek_errors():
        return improvements.out(improvements.edit(db, user, request_id, body.title, body.text), user)


def _one(fn: Callable[..., Any], db: Session, user: User, *args: Any) -> dict[str, Any]:
    with _greek_errors():
        return improvements.out(fn(db, user, *args), user)


@router.post("/{request_id}/send")
def send(request_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db),
         factory: improvements.IssuesFactory = Depends(get_issues_factory)) -> dict[str, Any]:
    return _one(improvements.send, db, user, request_id, factory)


@router.post("/{request_id}/sent")
def sent(request_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db),
         factory: improvements.IssuesFactory = Depends(get_issues_factory)) -> dict[str, Any]:
    return _one(improvements.sent_by_hand, db, user, request_id, factory)


@router.delete("/{request_id}")
def remove(request_id: RowId, user: User = Depends(owner_user),
           db: Session = Depends(get_db)) -> dict[str, bool]:
    with _greek_errors():
        improvements.remove(db, user, request_id)
    return {"ok": True}
