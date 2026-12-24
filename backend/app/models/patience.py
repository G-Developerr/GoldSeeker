"""0.33.0: waiting before a hasty purchase, the monthly plan, and the papers that prove a purchase.

Everything the owner wrote or uploaded is stored encrypted. Nothing here orders anything.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedJSON, EncryptedText, UTCDateTime, utcnow


class Wait(Base):
    """24 hours the owner chose to wait. data: amount, price at the start, what the price did."""

    __tablename__ = "waits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    coingecko_id: Mapped[str] = mapped_column(String(120))
    symbol: Mapped[str] = mapped_column(String(24))
    pair: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="waiting")  # waiting | done | unknown | stopped
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    until: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    told_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)


class MonthlyPlan(Base):
    """One fixed purchase of Bitcoin and Ethereum every month. data: monthly_eur, btc_pct, day, since."""

    __tablename__ = "monthly_plans"
    __table_args__ = (UniqueConstraint("user_id", name="uq_monthly_plans_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    told_month: Mapped[str | None] = mapped_column(String(7), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)


class ProofDocument(Base):
    """A statement or receipt that shows what a purchase cost. data: name, note, kind, sha256, tx_ids."""

    __tablename__ = "proof_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    # base64; read only when it is opened
    content: Mapped[str] = mapped_column(EncryptedText, nullable=False, deferred=True)
