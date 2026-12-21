from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UTCDateTime, utcnow

Pct = Numeric(10, 6)
Money = Numeric(18, 8)


class Venue(Base):
    """A platform where the owner buys/sells (Revolut X, Binance, ...).

    Fee fields are nullable on purpose: unknown fees are stored as NULL and the
    fee calculator refuses to estimate rather than inventing a number.
    """

    __tablename__ = "venues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    # fee_model: "maker_taker" (exchange order book) or "flat" (broker-style % per trade)
    fee_model: Mapped[str] = mapped_column(String(16), default="maker_taker")
    maker_fee_pct: Mapped[Decimal | None] = mapped_column(Pct, nullable=True)
    taker_fee_pct: Mapped[Decimal | None] = mapped_column(Pct, nullable=True)
    flat_fee_pct: Mapped[Decimal | None] = mapped_column(Pct, nullable=True)
    min_fee_eur: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    spread_estimate_pct: Mapped[Decimal | None] = mapped_column(Pct, nullable=True)
    supports_limit_orders: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    # unverified | owner_verified | not_authorised
    mica_status: Mapped[str] = mapped_column(String(24), default="unverified")
    fees_source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    fees_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
