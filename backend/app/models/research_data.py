"""Phase 3 data: fundamentals cache, own supply history, 7-day sparklines and news.

These are caches of public data, not records of decisions: unlike assessments and the signal
ledger they may be refreshed or pruned. Nothing here is financial data of the owner.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UTCDateTime, utcnow


class AssetFundamentals(Base):
    __tablename__ = "asset_fundamentals"

    coingecko_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    errors: Mapped[list[str]] = mapped_column(JSON, default=list)
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class SupplySnapshot(Base):
    """One circulating-supply reading per asset per day, to measure inflation ourselves."""

    __tablename__ = "supply_snapshots"
    __table_args__ = (UniqueConstraint("coingecko_id", "day", name="uq_supply_asset_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    coingecko_id: Mapped[str] = mapped_column(String(120), index=True)
    day: Mapped[date] = mapped_column(Date)
    circulating: Mapped[float | None] = mapped_column(Float, nullable=True)
    total: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_supply: Mapped[float | None] = mapped_column(Float, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AssetSparkline(Base):
    """Latest 7-day price shape per asset (CoinGecko, quoted in USD: shape only)."""

    __tablename__ = "asset_sparklines"

    coingecko_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    points: Mapped[list[float]] = mapped_column(JSON, default=list)
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class NewsItem(Base):
    """A headline from an official RSS feed. Untrusted text: shown, never executed or obeyed."""

    __tablename__ = "news_items"
    __table_args__ = (Index("ix_news_published", "published_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32), index=True)
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    symbols: Mapped[list[str]] = mapped_column(JSON, default=list)
    flags: Mapped[list[str]] = mapped_column(JSON, default=list)
