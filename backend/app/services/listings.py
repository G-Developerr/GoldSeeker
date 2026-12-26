"""Venue listings: synced from public APIs where possible, owner-maintained otherwise."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import VenueListing
from app.services import audit

# Venues whose listings come from a public API. Others are maintained by the owner.
API_VENUES = {"binance", "kraken", "crypto_com", "revolut_x"}
SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,20}$")


class ListingError(Exception):
    pass


def get_listed(db: Session, venue_key: str) -> set[str] | None:
    """Set of base symbols, or None when we have no listing data for the venue."""
    rows = db.scalars(select(VenueListing.symbol).where(VenueListing.venue_key == venue_key)).all()
    return set(rows) if rows else None


def replace_listings(
    db: Session, venue_key: str, symbols: set[str], source: str, at: datetime | None = None
) -> int:
    clean = {s.strip().upper() for s in symbols if s and SYMBOL_RE.match(s.strip().upper())}
    db.execute(delete(VenueListing).where(VenueListing.venue_key == venue_key))
    at = at or utcnow()
    db.add_all(
        VenueListing(venue_key=venue_key, symbol=s, source=source, updated_at=at) for s in sorted(clean)
    )
    db.commit()
    return len(clean)


def set_owner_listings(db: Session, venue_key: str, raw: str, user_id: int) -> int:
    if venue_key in API_VENUES:
        raise ListingError("Η λίστα νομισμάτων αυτής της πλατφόρμας ενημερώνεται αυτόματα")
    symbols = {s for s in re.split(r"[\s,;]+", raw.upper()) if s}
    bad = [s for s in symbols if not SYMBOL_RE.match(s)]
    if bad:
        raise ListingError(f"Μη έγκυρα σύμβολα: {', '.join(sorted(bad)[:5])}")
    n = replace_listings(db, venue_key, symbols, "owner")
    audit.record(db, "venue.listings_set", user_id=user_id, venue=venue_key, count=n)
    db.commit()
    return n


def sync_from_api(db: Session, venue_key: str, providers: object) -> int:
    from app.providers.base import time_of_reading
    from app.providers.listings import binance_listed_bases

    p = providers
    with time_of_reading() as read_at:
        if venue_key == "binance":
            symbols = binance_listed_bases(p.binance)  # type: ignore[attr-defined]
        elif venue_key == "kraken":
            symbols = p.kraken.listed_bases()  # type: ignore[attr-defined]
        elif venue_key == "crypto_com":
            symbols = p.cryptocom.listed_bases()  # type: ignore[attr-defined]
        elif venue_key == "revolut_x":
            symbols = p.revolut_x.listed_bases()  # type: ignore[attr-defined]
        else:
            raise ListingError("Δεν υπάρχει δημόσια πηγή λίστας για αυτή την πλατφόρμα")
    if not symbols:
        raise ListingError("Η πηγή δεν επέστρεψε νομίσματα· κρατάω τα προηγούμενα δεδομένα")
    return replace_listings(db, venue_key, symbols, "api", read_at(utcnow()))


def summary(db: Session) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in db.scalars(select(VenueListing)).all():
        s = out.setdefault(row.venue_key, {"count": 0, "source": row.source, "updated_at": row.updated_at})
        s["count"] += 1
        if row.updated_at > s["updated_at"]:
            s["updated_at"] = row.updated_at
    return out


def refresh_stale(db: Session, providers: object, venue_keys: list[str], max_age: timedelta) -> list[str]:
    """Re-sync API-backed listings that are missing or older than `max_age`.

    Returns data warnings; a failed sync keeps the previous list (or none).
    """
    from app.providers.base import ProviderError

    warnings: list[str] = []
    info = summary(db)
    for key in venue_keys:
        if key not in API_VENUES:
            continue
        cur = info.get(key)
        if cur and utcnow() - cur["updated_at"] < max_age:
            continue
        try:
            sync_from_api(db, key, providers)
        except (ProviderError, ListingError) as e:
            db.rollback()
            warnings.append(f"listing_sync_failed:{key}: {e}")
    return warnings
