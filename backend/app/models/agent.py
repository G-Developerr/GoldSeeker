"""The named research assistant: chat history and stored provider keys.

Chat messages hold the owner's questions and the assistant's answers. The app never puts
financial profile data (income, expenses, savings) into them; answers quote computed limits
only. Questions and answers about holdings or the paper account are `private`: their text is
kept in `secret` (encrypted), `content` stays empty, and no AI model ever sees them.
Provider keys are encrypted at rest and never returned by the API.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Boolean, Integer, Numeric, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedJSON, EncryptedText, UTCDateTime, utcnow


class AgentMessage(Base):
    __tablename__ = "agent_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(16))  # user | agent
    content: Mapped[str] = mapped_column(Text)
    # Which "brain" answered: local (free, built in) | ollama (free, local LLM) | claude (paid, Rule #1)
    brain: Mapped[str | None] = mapped_column(String(16), nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cost_eur: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    private: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    secret: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # {"links": [{label, href}], "ask": [follow-up questions], "sources": [labels]}. Of a private answer
    # they can name the owner's coins, so they are kept in `secret_meta` instead.
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    secret_meta: Mapped[dict[str, Any] | None] = mapped_column(EncryptedJSON, nullable=True)

    @property
    def extra(self) -> dict[str, Any]:
        return self.secret_meta or self.meta or {}

    @property
    def text(self) -> str:
        return self.secret if self.private and self.secret is not None else self.content


class ProviderSecret(Base):
    """API keys the owner entered in the app (e.g. the Claude API key). Encrypted at rest."""

    __tablename__ = "provider_secrets"

    provider_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    secret: Mapped[str] = mapped_column(EncryptedText)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
