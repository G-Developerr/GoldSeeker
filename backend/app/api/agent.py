"""The named research assistant: status, settings, chat."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai import claude as claude_ai
from app.ai.llm import default_llm
from app.api.deps import current_user, owner_user
from app.api.improvements import get_issues_factory
from app.core.db import get_db
from app.models import AgentMessage, User
from app.services import agent, agent_skills, improvements

router = APIRouter(prefix="/api/agent", tags=["agent"])


def get_llm_factory() -> agent.LLMFactory:
    """Overridable in tests."""
    return default_llm


def get_claude_factory() -> agent.ClaudeFactory:
    """Overridable in tests (no real paid call is ever made by the test suite)."""
    return claude_ai.ClaudeChat


def get_live_factory() -> agent_skills.LiveFactory:
    """Overridable in tests (no network)."""
    return agent_skills.default_live


class SettingsIn(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    brain: str | None = Field(default=None, pattern="^(auto|local|ollama|claude)$")
    ollama_model: str | None = Field(default=None, max_length=120)


class KeyIn(BaseModel):
    api_key: str = Field(min_length=20, max_length=300, pattern=r"^sk-ant-[A-Za-z0-9_\-]+$")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=agent.MAX_QUESTION_CHARS)


def _msg(m: AgentMessage) -> dict[str, Any]:
    return {
        "id": m.id,
        "role": m.role,
        "content": m.text,
        "private": m.private,
        "links": m.extra.get("links", []),
        "ask": m.extra.get("ask", []),
        "sources": m.extra.get("sources", []),
        "offer": m.extra.get("offer"),
        "request": m.extra.get("request"),
        "remind": bool(m.extra.get("remind")),
        "brain": m.brain,
        "model": m.model,
        "cost_eur": m.cost_eur,
        "note": m.note,
        "created_at": m.created_at,
    }


@router.get("")
def get_status(
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
    llm_factory: agent.LLMFactory = Depends(get_llm_factory),
) -> dict:
    return {**agent.status(db, llm_factory), "welcome": agent.welcome(db)}


@router.put("/settings")
def update_settings(body: SettingsIn, _: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        agent.set_preferences(db, body.name, body.brain, body.ollama_model)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return {"name": agent.get_name(db), "brain": agent.get_brain(db)}


@router.get("/ollama")
def get_ollama(
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
    llm_factory: agent.LLMFactory = Depends(get_llm_factory),
) -> dict:
    """Free models installed on this computer."""
    return agent.local_models(db, llm_factory)


@router.put("/claude-key")
def save_claude_key(body: KeyIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    agent.set_claude_key(db, body.api_key.strip(), user.id)
    return {"key_saved": True}


@router.delete("/claude-key")
def delete_claude_key(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    agent.delete_claude_key(db, user.id)
    return {"key_saved": False}


@router.get("/messages")
def list_messages(
    limit: int = Query(100, ge=1, le=500),
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    return [_msg(m) for m in agent.messages(db, limit)]


@router.delete("/messages")
def clear_messages(_: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return {"deleted": agent.clear(db)}


@router.post("/chat")
def chat(
    body: ChatIn,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    llm_factory: agent.LLMFactory = Depends(get_llm_factory),
    claude_factory: agent.ClaudeFactory = Depends(get_claude_factory),
    live_factory: agent_skills.LiveFactory = Depends(get_live_factory),
    issues_factory: improvements.IssuesFactory = Depends(get_issues_factory),
) -> dict:
    if not body.message.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Γράψε μια ερώτηση")
    q, a = agent.chat(db, user, body.message, llm_factory, claude_factory, live_factory, issues_factory)
    return {"question": _msg(q), "answer": _msg(a)}
