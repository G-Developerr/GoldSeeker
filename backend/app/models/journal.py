# ruff: noqa: E501
"""Phase 7: the owner's decision journal.

One entry per decision: a real or a paper trade, or a decision not to trade. What the owner wrote
and what the price did afterwards are stored encrypted. Only what is needed to find an entry
(coin, action, dates) stays in plain columns.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedJSON, UTCDateTime, utcnow


class DecisionEntry(Base):
    """data (encrypted): reasons, confidence, text, against, lesson, system (what the research said
    at that moment) and results per horizon (services/journal.py)."""

    __tablename__ = "decision_entries"
    __table_args__ = (
        UniqueConstraint("tx_id", name="uq_decision_entries_tx"),
        UniqueConstraint("paper_trade_id", name="uq_decision_entries_paper_trade"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(8))  # real | paper | idea
    action: Mapped[str] = mapped_column(String(8))  # buy | sell | skip | hold
    symbol: Mapped[str] = mapped_column(String(24))
    coingecko_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pair: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Empty when the trade was deleted: the thought stays, it was still a decision.
    tx_id: Mapped[int | None] = mapped_column(ForeignKey("portfolio_transactions.id", ondelete="SET NULL"), nullable=True)
    paper_trade_id: Mapped[int | None] = mapped_column(ForeignKey("paper_trades.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    horizon_days: Mapped[int] = mapped_column(Integer)
    next_check_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON)
