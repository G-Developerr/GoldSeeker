# ruff: noqa: E501
"""Watchlist: assets the owner follows, with their own notes (encrypted) and price alerts."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AssetAssessment, ResearchCycle, User, WatchlistItem
from app.services import audit, scoring

MAX_ITEMS = 100
NEAR_INVALIDATION = 1.03


class WatchlistError(ValueError):
    pass


def _done():  # type: ignore[no-untyped-def]
    return ResearchCycle.status.in_(("completed", "partial"))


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
        alerts = []
        if price is not None:
            if it.alert_below_eur is not None and price <= it.alert_below_eur:
                alerts.append({"code": "below", "label": f"Η τιμή έπεσε στο ή κάτω από το €{it.alert_below_eur:g} που όρισες"})
            if it.alert_above_eur is not None and price >= it.alert_above_eur:
                alerts.append({"code": "above", "label": f"Η τιμή έφτασε στο ή πάνω από το €{it.alert_above_eur:g} που όρισες"})
            inv = t.get("invalidation_eur")
            if inv and price <= inv:
                alerts.append({"code": "invalidated", "label": "Κάτω από το επίπεδο ακύρωσης: η τεχνική ιδέα ακυρώθηκε"})
            elif inv and price <= inv * NEAR_INVALIDATION:
                alerts.append({"code": "near_invalidation", "label": "Πολύ κοντά στο επίπεδο ακύρωσης (έως 3%)"})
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
                "alerts": alerts,
                "history": [
                    {"at": at, "technical_score": a.technical_score, "composite_score": a.composite_score,
                     "price_eur": a.price_eur, "status": a.status}
                    for a, at in reversed(hist)
                ],
            }
        )
    return out
