from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, UTCDateTime, utcnow


class ProviderStatus(Base):
    """Health of each external data provider (outages, latency, freshness)."""

    __tablename__ = "provider_status"

    provider_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    total_calls: Mapped[int] = mapped_column(Integer, default=0)
    total_failures: Mapped[int] = mapped_column(Integer, default=0)
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)


class VenueListing(Base):
    """Base assets tradable on a venue. source: 'api' (public endpoint) or 'owner' (manual)."""

    __tablename__ = "venue_listings"
    __table_args__ = (UniqueConstraint("venue_key", "symbol", name="uq_listing_venue_symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    venue_key: Mapped[str] = mapped_column(String(48), index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    source: Mapped[str] = mapped_column(String(16), default="api")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ResearchCycle(Base):
    __tablename__ = "research_cycles"
    # At most one running cycle, enforced by the database (closes the check-then-insert race).
    __table_args__ = (
        Index(
            "uq_research_cycles_one_running",
            "status",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")  # manual | scheduled
    # running | completed | partial | failed
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    heartbeat_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    venue_key: Mapped[str | None] = mapped_column(String(48), nullable=True)
    venue_mode: Mapped[str | None] = mapped_column(String(24), nullable=True)
    engine_version: Mapped[str] = mapped_column(String(24))
    universe_size: Mapped[int] = mapped_column(Integer, default=0)
    passed_filters: Mapped[int] = mapped_column(Integer, default=0)
    analysed: Mapped[int] = mapped_column(Integer, default=0)
    candidates: Mapped[int] = mapped_column(Integer, default=0)
    market: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    data_warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)


class AssetAssessment(Base):
    """One asset's result in one cycle. Written once; never modified."""

    __tablename__ = "asset_assessments"
    __table_args__ = (UniqueConstraint("cycle_id", "coingecko_id", name="uq_assessment_cycle_asset"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("research_cycles.id", ondelete="CASCADE"), index=True)
    coingecko_id: Mapped[str] = mapped_column(String(120), index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    name: Mapped[str] = mapped_column(String(120))
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # filtered | analysed | candidate
    stage: Mapped[str] = mapped_column(String(16), index=True)
    reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    price_eur: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_cap_eur: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_24h_eur: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_24h_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_7d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_retrieved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    venue_available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # None = unknown
    candle_pair: Mapped[str | None] = mapped_column(String(32), nullable=True)
    technical: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    technical_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    data_quality: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Phase 4: multi-factor score (0-100) and its full breakdown (factors, weights, vetoes).
    composite_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evaluation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    rank_in_cycle: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AssessmentArchive(Base):
    """The rejected coins of an old cycle, all columns of all rows, compressed (services/archive.py).

    Like the rows it holds, written once; never modified."""

    __tablename__ = "assessment_archives"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("research_cycles.id", ondelete="CASCADE"), unique=True)
    rows: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MarketPicture(Base):
    """The last good reading of one part of the larger picture (services/landscape.py): a cache."""

    __tablename__ = "market_pictures"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    data: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    retrieved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    attempted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    error: Mapped[str | None] = mapped_column(String(80), nullable=True)


class SignalLedgerEntry(Base):
    """Immutable record of every published research candidate (Phase 6 adds outcomes).

    Original predictions are never edited: updates and deletes are refused.
    """

    __tablename__ = "signal_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("research_cycles.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    symbol: Mapped[str] = mapped_column(String(24), index=True)
    coingecko_id: Mapped[str] = mapped_column(String(120))
    venue_key: Mapped[str | None] = mapped_column(String(48), nullable=True)
    status: Mapped[str] = mapped_column(String(32))
    price_eur_at_publication: Mapped[float] = mapped_column(Float)
    price_retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime)
    technical_score: Mapped[int] = mapped_column(Integer)
    support: Mapped[float | None] = mapped_column(Float, nullable=True)
    resistance: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalidation: Mapped[float | None] = mapped_column(Float, nullable=True)
    thesis: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    engine_version: Mapped[str] = mapped_column(String(24))


class ImmutableRecordError(RuntimeError):
    pass


def _immutable(*_: Any) -> None:
    raise ImmutableRecordError("This record is immutable")


for _model in (AssetAssessment, AssessmentArchive, SignalLedgerEntry):
    event.listen(_model, "before_update", _immutable)
event.listen(SignalLedgerEntry, "before_delete", _immutable)
