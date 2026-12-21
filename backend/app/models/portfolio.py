"""Phase 4: watchlist, the owner's own portfolio records, the Opportunity Fund and price history.

Amounts the owner records (quantities, prices paid, fees, fund approvals, portfolio value) are
personal financial data: they are stored encrypted (`EncryptedJSON`) and never sent to an AI
provider. Only what is needed to query (symbol, kind, date) stays in plain columns.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedJSON, EncryptedText, UTCDateTime, utcnow


class AssetPriceHistory(Base):
    """Latest ~120 daily closes per analysed asset (cache, replaced every cycle).

    Used only for correlation between assets: closes are in the candle pair's quote currency,
    which does not change daily-return correlations in any way that matters here.
    """

    __tablename__ = "asset_price_history"

    coingecko_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(24))
    last_day: Mapped[date] = mapped_column(Date)
    closes: Mapped[list[float]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("user_id", "coingecko_id", name="uq_watchlist_user_asset"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    coingecko_id: Mapped[str] = mapped_column(String(120))
    symbol: Mapped[str] = mapped_column(String(24))
    name: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    alert_below_eur: Mapped[float | None] = mapped_column(nullable=True)
    alert_above_eur: Mapped[float | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class PortfolioTransaction(Base):
    """A buy or sell the owner made themselves and recorded by hand. The bot never trades.

    data (encrypted): quantity, price_eur, fee_eur (strings of decimals), note, from_fund.
    """

    __tablename__ = "portfolio_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # buy | sell
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    coingecko_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    venue_key: Mapped[str | None] = mapped_column(String(48), nullable=True)
    executed_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class PortfolioSnapshot(Base):
    """One reading per day of portfolio value and net money put in (encrypted), for drawdown."""

    __tablename__ = "portfolio_snapshots"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_snapshot_user_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class FundApproval(Base):
    """The owner's OK to use part of the Opportunity Fund for one asset (valid 7 days, one use).

    data (encrypted): amount_eur.
    """

    __tablename__ = "fund_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(24))
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
