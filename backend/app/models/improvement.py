"""What the owner asked for and the app cannot do yet, or what broke (services/improvements.py)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedJSON, UTCDateTime, utcnow


class ImprovementRequest(Base):
    """data (encrypted): title and text exactly as they would be sent, and the reply that came back."""

    __tablename__ = "improvement_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True)  # written in the text: finds it again on GitHub
    kind: Mapped[str] = mapped_column(String(8))  # missing | broken | idea
    status: Mapped[str] = mapped_column(String(8), default="draft")  # draft | sent | fixed | declined
    auto: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # noticed by the app
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    count: Mapped[int] = mapped_column(Integer, default=1)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    issue_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fixed_in: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    last_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
