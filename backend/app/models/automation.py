"""Phase 5: the daily report and notifications.

DailyReport holds market facts only (candidates, scores, prices, headlines): no personal data.
The owner's own reminders (budget left, reserve) are computed when the page is opened, never
stored in the report. A report is written once and never changed.

Notification text is stored encrypted: it can name assets the owner holds or watches. It never
contains amounts from the financial profile or the portfolio.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, EncryptedText, UTCDateTime, utcnow


class DailyReport(Base):
    __tablename__ = "daily_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True, index=True)  # Europe/Athens calendar day
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    cycle_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_cycles.id", ondelete="SET NULL"), nullable=True
    )
    previous_id: Mapped[int | None] = mapped_column(
        ForeignKey("daily_reports.id", ondelete="SET NULL"), nullable=True
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    diff: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    engine_version: Mapped[str] = mapped_column(String(24))


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_dedup", "user_id", "dedup_key", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    severity: Mapped[str] = mapped_column(String(16), default="info")  # info | warning | critical
    dedup_key: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(EncryptedText)
    body: Mapped[str] = mapped_column(EncryptedText)
    link: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # Per external channel: off | held (quiet hours) | sent | failed
    deliveries: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    delivery_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
