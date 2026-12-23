"""Phase 6: learning. Signal outcomes, paper trading and backtest runs.

SignalOutcome is written once per (signal, horizon) and never changed: like the signal ledger,
it is evidence. Paper trading amounts are virtual, but they mirror the owner's plan, so they are
stored encrypted like the real portfolio. Backtests hold market data only.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedJSON, UTCDateTime, utcnow
from app.models.market import _immutable


class SignalOutcome(Base):
    """What happened after a published signal, at one horizon (1/7/30/90/180 days).

    Prices come from the signal's Binance pair. Entry = open of the first candle after
    publication, exit = close of the last candle before the horizon. Returns in euro convert
    USD-stablecoin pairs with Binance EURUSDT. MAE/MFE = worst / best move inside the window.
    """

    __tablename__ = "signal_outcomes"
    __table_args__ = (UniqueConstraint("signal_id", "horizon_days", name="uq_outcome_signal_horizon"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("signal_ledger.id"), index=True)
    horizon_days: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))  # done | unavailable
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evaluated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    pair: Mapped[str | None] = mapped_column(String(32), nullable=True)
    interval: Mapped[str | None] = mapped_column(String(8), nullable=True)
    window_start: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    entry_quote: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_quote: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)  # in the pair's quote
    return_eur_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_hit: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    target_hit: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    first_touch: Mapped[str | None] = mapped_column(String(16), nullable=True)  # stop|target|both
    btc_return_eur_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    eth_return_eur_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    engine_version: Mapped[str] = mapped_column(String(24))


event.listen(SignalOutcome, "before_update", _immutable)
event.listen(SignalOutcome, "before_delete", _immutable)


class PaperAccount(Base):
    """A virtual euro account. Resetting closes it and opens a new one (history is kept).

    data (encrypted): start_eur, stops {symbol: {stop_eur, target_eur}}.
    """

    __tablename__ = "paper_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    venue_key: Mapped[str | None] = mapped_column(String(48), nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class PaperTrade(Base):
    """A virtual buy or sell. reason: manual | auto (the pilot) | stop | target | trail | regime.

    data (encrypted): quantity, price_eur, fee_eur, market_price_eur, note.
    """

    __tablename__ = "paper_trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    coingecko_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pair: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(16), default="manual")
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signal_ledger.id"), nullable=True)
    executed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)


class PaperSnapshot(Base):
    """One reading per Athens day of the paper account. data (encrypted): equity, cash, value."""

    __tablename__ = "paper_snapshots"
    __table_args__ = (UniqueConstraint("account_id", "day", name="uq_paper_snapshot_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class BacktestRun(Base):
    """One walk-forward backtest. status: running | done | failed. Market data only."""

    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    heartbeat_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    engine_version: Mapped[str] = mapped_column(String(24))
