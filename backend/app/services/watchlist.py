# ruff: noqa: E501
"""Watchlist: assets the owner follows, with their own notes (encrypted) and price alerts."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.format import eur
from app.models import AssetAssessment, ResearchCycle, SignalLedgerEntry, User, WatchlistItem
from app.services import audit, scoring

MAX_ITEMS = 100
NEAR_INVALIDATION = 1.03
SIGNAL_LEVEL_FOR = timedelta(days=30)


class WatchlistError(ValueError):
    pass


def _done():  # type: ignore[no-untyped-def]
    return ResearchCycle.status.in_(("completed", "partial"))


def fixed_invalidation(db: Session, coingecko_id: str, cycle_id: int, at: datetime) -> float | None:
    """The invalidation level that was set BEFORE cycle `cycle_id` (which started `at`), in euro.

    A cycle's own level is always below the price it was computed from, so comparing the two can
    never show a break. The reference is the higher of: the level of the latest published signal
    (30 days) and the level of the previous finished cycle that analysed the coin."""
    signal = db.scalars(
        select(SignalLedgerEntry.invalidation)
        .where(SignalLedgerEntry.coingecko_id == coingecko_id, SignalLedgerEntry.cycle_id < cycle_id,
               SignalLedgerEntry.created_at >= at - SIGNAL_LEVEL_FOR)
        .order_by(SignalLedgerEntry.id.desc()).limit(1)
    ).first()
    previous = None
    for t in db.scalars(
        select(AssetAssessment.technical)
        .join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id)
        .where(AssetAssessment.coingecko_id == coingecko_id, AssetAssessment.cycle_id < cycle_id, _done(),
               ResearchCycle.started_at >= at - SIGNAL_LEVEL_FOR)
        .order_by(AssetAssessment.cycle_id.desc()).limit(30)
    ):
        previous = (t or {}).get("invalidation_eur")
        if previous:
            break
    known = [v for v in (signal, previous) if v]
    return max(known) if known else None


def add(db: Session, user: User, coingecko_id: str) -> WatchlistItem:
    a = db.scalar(
        select(AssetAssessment)
        .where(AssetAssessment.coingecko_id == coingecko_id)
        .order_by(AssetAssessment.cycle_id.desc())
        .limit(1)
    )
    if a is None:
        raise LookupError("Δεν υπάρχει έρευνα για αυτό το νόμισμα ακόμα")
    count = len(db.scalars(select(WatchlistItem.id).where(WatchlistItem.user_id == user.id)).all())
    if count >= MAX_ITEMS:
        raise WatchlistError(f"Μέχρι {MAX_ITEMS} νομίσματα στη λίστα")
    item = WatchlistItem(user_id=user.id, coingecko_id=coingecko_id, symbol=a.symbol, name=a.name)
    db.add(item)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise WatchlistError("Το νόμισμα είναι ήδη στη λίστα") from e
    audit.record(db, "watchlist.added", user_id=user.id, symbol=a.symbol)
    db.commit()
    return item


def get(db: Session, user: User, item_id: int) -> WatchlistItem:
    item = db.get(WatchlistItem, item_id)
    if item is None or item.user_id != user.id:
        raise LookupError("Δεν βρέθηκε στη λίστα")
    return item


def update(db: Session, user: User, item_id: int, changes: dict[str, Any]) -> WatchlistItem:
    item = get(db, user, item_id)
    if "note" in changes:
        item.note = (changes["note"] or "").strip()[:1000] or None
    for k in ("alert_below_eur", "alert_above_eur"):
        if k in changes:
            setattr(item, k, changes[k])
    if item.alert_below_eur and item.alert_above_eur and item.alert_below_eur >= item.alert_above_eur:
        db.rollback()
        raise WatchlistError("Η ειδοποίηση «κάτω από» πρέπει να είναι μικρότερη από την «πάνω από»")
    db.commit()
    return item


# What leaves the app as a title (next to the clock, in a digest): no amounts (docs/SECURITY.md).
ALERT_TITLE = {
    "below": "έπεσε στο όριο τιμής που όρισες",
    "above": "έφτασε στο όριο τιμής που όρισες",
    "invalidated": "κάτω από το επίπεδο ακύρωσης",
    "near_invalidation": "πολύ κοντά στο επίπεδο ακύρωσης",
}


def remove(db: Session, user: User, item_id: int) -> None:
    item = get(db, user, item_id)
    db.delete(item)
    audit.record(db, "watchlist.removed", user_id=user.id, symbol=item.symbol)
    db.commit()


def items(db: Session, user: User) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(WatchlistItem).where(WatchlistItem.user_id == user.id).order_by(WatchlistItem.created_at)
    ).all()
    out = []
    for it in rows:
        hist = db.execute(
            select(AssetAssessment, ResearchCycle.started_at)
            .join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id)
            .where(AssetAssessment.coingecko_id == it.coingecko_id, _done())
            .order_by(AssetAssessment.cycle_id.desc())
            .limit(30)
        ).all()
        latest = hist[0][0] if hist else None
        t = (latest.technical or {}) if latest else {}
        price = latest.price_eur if latest else None
        inv = fixed_invalidation(db, it.coingecko_id, latest.cycle_id, hist[0][1]) if latest else None
        alerts = []
        if price is not None:
            if it.alert_below_eur is not None and price <= it.alert_below_eur:
                alerts.append({"code": "below", "label": f"Η τιμή έπεσε σε ή κάτω από {eur(it.alert_below_eur)} που όρισες"})
            if it.alert_above_eur is not None and price >= it.alert_above_eur:
                alerts.append({"code": "above", "label": f"Η τιμή έφτασε σε ή πάνω από {eur(it.alert_above_eur)} που όρισες"})
            if inv and price <= inv:
                alerts.append({"code": "invalidated", "label": f"Κάτω από το προηγούμενο επίπεδο ακύρωσης ({eur(inv)}): η τεχνική ιδέα ακυρώθηκε"})
            elif inv and price <= inv * NEAR_INVALIDATION:
                alerts.append({"code": "near_invalidation", "label": f"Πολύ κοντά στο προηγούμενο επίπεδο ακύρωσης ({eur(inv)}, έως 3%)"})
        ev = (latest.evaluation or {}) if latest else {}
        out.append(
            {
                "id": it.id,
                "coingecko_id": it.coingecko_id,
                "symbol": it.symbol,
                "name": it.name,
                "note": it.note,
                "alert_below_eur": it.alert_below_eur,
                "alert_above_eur": it.alert_above_eur,
                "created_at": it.created_at,
                "price_eur": price,
                "price_retrieved_at": latest.price_retrieved_at if latest else None,
                "change_24h_pct": latest.change_24h_pct if latest else None,
                "status": latest.status if latest else None,
                "stage": latest.stage if latest else None,
                "technical_score": latest.technical_score if latest else None,
                "composite_score": latest.composite_score if latest else None,
                "vetoes_el": [scoring.veto_label(v) for v in ev.get("vetoes", [])],
                "support_eur": t.get("support_eur"),
                "resistance_eur": t.get("resistance_eur"),
                "invalidation_eur": t.get("invalidation_eur"),
                "invalidation_reference_eur": inv,  # set by an earlier cycle: what the alerts compare with
                "alerts": alerts,
                "history": [
                    {"at": at, "technical_score": a.technical_score, "composite_score": a.composite_score,
                     "price_eur": a.price_eur, "status": a.status}
                    for a, at in reversed(hist)
                ],
            }
        )
    return out
