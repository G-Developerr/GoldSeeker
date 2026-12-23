# ruff: noqa: E501
"""The database must not grow for ever. About nine in ten rows of a scan are coins that were left out by the
first filters, and a year of them is most of the database.

After ARCHIVE_AFTER the left-out coins of a scan are packed into one compressed record: every column of every
row, so nothing the research said is lost and the scan's page still shows them. Before the rows are taken out,
the record is unpacked and compared with them; if one value differs, nothing is touched.

Never packed: candidates and analysed coins, rows with a Binance pair, and the last known row of each coin
(the last price of something the owner still holds may be there).
"""

from __future__ import annotations

import json
import logging
import zlib
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssessmentArchive, AssetAssessment, ResearchCycle

log = logging.getLogger("goldseeker.archive")

ARCHIVE_AFTER = timedelta(days=90)
CYCLES_AT_ONCE = 40
COLUMNS = [c.key for c in AssetAssessment.__mapper__.column_attrs]
TIMES = {"price_retrieved_at"}


class ArchiveError(RuntimeError):
    pass


def pack(rows: list[dict[str, Any]]) -> bytes:
    """Column by column: values of the same kind next to each other compress far better."""
    cols = {c: [r[c].isoformat() if c in TIMES and r[c] is not None else r[c] for r in rows] for c in COLUMNS}
    return zlib.compress(json.dumps(cols, ensure_ascii=False, separators=(",", ":")).encode(), 9)


def unpack(blob: bytes) -> list[dict[str, Any]]:
    cols = json.loads(zlib.decompress(blob))
    for c in TIMES & set(cols):
        cols[c] = [datetime.fromisoformat(v) if v is not None else None for v in cols[c]]
    return [dict(zip(cols, values, strict=True)) for values in zip(*cols.values(), strict=True)]


def _last_rows(db: Session) -> set[tuple[str, int]]:
    """(coin, cycle) of the last scan with a price for each coin, and of its last scan of any kind."""
    a = AssetAssessment
    priced = db.execute(
        select(a.coingecko_id, func.max(a.cycle_id)).join(ResearchCycle, ResearchCycle.id == a.cycle_id)
        .where(ResearchCycle.status.in_(("completed", "partial")), a.price_eur.is_not(None)).group_by(a.coingecko_id)
    ).all()
    last = db.execute(select(a.coingecko_id, func.max(a.cycle_id)).group_by(a.coingecko_id)).all()
    return {(cg, c) for cg, c in [*priced, *last]}


def run(db: Session, now: datetime | None = None, limit: int = CYCLES_AT_ONCE) -> int:
    """Packs up to `limit` old scans, each in its own transaction. Returns how many rows were packed."""
    cutoff = (now or utcnow()) - ARCHIVE_AFTER
    cycles = db.scalars(
        select(ResearchCycle.id).outerjoin(AssessmentArchive, AssessmentArchive.cycle_id == ResearchCycle.id)
        .where(ResearchCycle.started_at < cutoff, ResearchCycle.status != "running", AssessmentArchive.id.is_(None))
        .order_by(ResearchCycle.id).limit(limit)
    ).all()
    if not cycles:
        return 0
    keep = _last_rows(db)
    packed = 0
    for cycle_id in cycles:
        found = db.execute(
            select(*(getattr(AssetAssessment, c) for c in COLUMNS)).where(AssetAssessment.cycle_id == cycle_id, AssetAssessment.stage == "filtered",
                                          AssetAssessment.candle_pair.is_(None)).order_by(AssetAssessment.id)
        ).all()
        rows = [dict(zip(COLUMNS, r, strict=True)) for r in found if (r.coingecko_id, cycle_id) not in keep]
        blob = pack(rows)
        if unpack(blob) != rows:
            db.rollback()
            raise ArchiveError(f"Scan {cycle_id}: the packed copy is not identical, nothing was changed")
        db.add(AssessmentArchive(cycle_id=cycle_id, rows=len(rows), data=blob))
        if rows:
            gone = db.execute(delete(AssetAssessment).where(AssetAssessment.id.in_([r["id"] for r in rows]))
                              .execution_options(synchronize_session=False)).rowcount
            if gone != len(rows):
                db.rollback()
                raise ArchiveError(f"Scan {cycle_id}: rows changed meanwhile, nothing was changed")
        db.commit()
        packed += len(rows)
    if packed:
        log.info("Packed %d left-out coins of %d old scans", packed, len(cycles))
    return packed


def of_cycle(db: Session, cycle_id: int) -> list[AssetAssessment]:
    """The packed rows of a scan, as they were. Not attached to the session: only for reading."""
    blob = db.scalar(select(AssessmentArchive.data).where(AssessmentArchive.cycle_id == cycle_id))
    return [AssetAssessment(**r) for r in unpack(blob)] if blob else []

