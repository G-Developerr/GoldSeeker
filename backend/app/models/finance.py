from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedJSON, UTCDateTime, utcnow


class FinancialProfileVersion(Base):
    """Every change to the financial profile is a new version.

    status: draft -> active (owner approved) | rejected. The previous active
    version becomes 'superseded'. The full profile payload is encrypted at rest.
    """

    __tablename__ = "financial_profile_versions"
    __table_args__ = (UniqueConstraint("user_id", "version", name="uq_profile_user_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class MonthlyActual(Base):
    """What really came in and went out in one month, as the owner wrote it. Encrypted at rest."""

    __tablename__ = "monthly_actuals"
    __table_args__ = (UniqueConstraint("user_id", "month", name="uq_actual_user_month"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    month: Mapped[str] = mapped_column(String(7))  # "2026-12", Athens
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Wallet(Base):
    """A wallet the owner watches by its public address. `data` holds address, label and
    the last balances, encrypted."""

    __tablename__ = "wallets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    network: Mapped[str] = mapped_column(String(16))  # bitcoin | ethereum | solana
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
