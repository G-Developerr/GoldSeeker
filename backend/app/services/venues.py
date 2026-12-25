"""Trading venues (Πλατφόρμες Αγοράς): fee profiles, active venue, fee estimates.

Seed fees come from the venues' own public fee pages (see `fees_source_url`), read on
FEES_CHECKED_ON, for the lowest level of a private customer in Greece and without any
discount. They are used until the owner writes or confirms their own, which always win.
A platform that the owner adds has no fees (NULL) until they are filled in: the
calculator refuses to estimate instead of guessing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_UP, Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Venue
from app.services import audit
from app.services.app_settings import get_setting, set_setting

VenueMode = Literal["active_only", "cheapest_enabled"]

FEES_CHECKED_ON = date(2026, 12, 25)  # the day the public pages below were read

SEED_VENUES: list[dict] = [
    {
        "key": "revolut_x",
        "name": "Revolut X",
        "fee_model": "maker_taker",
        "maker_fee_pct": Decimal("0"),
        "taker_fee_pct": Decimal("0.09"),
        "supports_limit_orders": True,
        "enabled": True,
        "is_active": True,
        "fees_source_url": "https://www.revolut.com/legal/crypto-exchange-fees/",
        "notes": "Το ανταλλακτήριο της Revolut, με τη χαμηλότερη χρέωση από όσες πλατφόρμες έχει η λίστα.",
    },
    {
        "key": "revolut_app",
        "name": "Revolut app (Standard)",
        "fee_model": "flat",
        "flat_fee_pct": Decimal("1.49"),
        "min_fee_eur": Decimal("0.99"),
        "supports_limit_orders": False,
        "enabled": False,
        "fees_source_url": (
            "https://www.revolut.com/en-DK/legal/exchangingcryptocurrenciespersonalfees/"
        ),
        "notes": (
            "Η απλή εφαρμογή Revolut. Ελάχιστη χρέωση 0,99 € κάτω από 50 €, 1,49 € κάτω από 150 € "
            "και 1,99 € κάτω από 200 €. "
            "Σε κάποιες χώρες η δημόσια σελίδα γράφει 0,99% αντί για 1,49%: μετράω το ακριβότερο."
        ),
    },
    {
        "key": "crypto_com",
        "name": "Crypto.com Exchange",
        "fee_model": "maker_taker",
        "maker_fee_pct": Decimal("0.25"),
        "taker_fee_pct": Decimal("0.50"),
        "supports_limit_orders": True,
        "fees_source_url": "https://crypto.com/exchange/document/fees-limits",
        "notes": (
            "Το ανταλλακτήριο της Crypto.com. Αν αγοράζεις από την απλή εφαρμογή στο κινητό, "
            "διάλεξε «Crypto.com App»."
        ),
    },
    {
        "key": "binance",
        "name": "Binance",
        "fee_model": "maker_taker",
        "maker_fee_pct": Decimal("0.10"),
        "taker_fee_pct": Decimal("0.10"),
        "supports_limit_orders": True,
        "fees_source_url": "https://www.binance.com/en/fee/schedule",
        "notes": "Αγορές στο Spot, χωρίς την έκπτωση για πληρωμή με BNB.",
    },
    {
        "key": "kraken",
        "name": "Kraken",
        "fee_model": "maker_taker",
        "maker_fee_pct": Decimal("0.40"),
        "taker_fee_pct": Decimal("0.80"),
        "supports_limit_orders": True,
        "fees_source_url": "https://www.kraken.com/pro/fees",
        "notes": (
            "Χρεώσεις του Kraken Pro. Η απλή εφαρμογή Kraken χρεώνει 1% και ένα spread "
            "που δεν δημοσιεύει."
        ),
    },
    {
        "key": "crypto_com_app",
        "name": "Crypto.com App",
        "fee_model": "flat",
        "flat_fee_pct": Decimal("0.80"),
        "supports_limit_orders": False,
        "fees_source_url": "https://crypto.com/eea/fees-limits",
        "notes": (
            "Η απλή εφαρμογή στο κινητό, για Ευρώπη. Υπάρχει και ένα spread που δεν δημοσιεύεται. "
            "Με κάρτα η χρέωση φτάνει ως 4%."
        ),
    },
]

EDITABLE_FIELDS = {
    "name",
    "fee_model",
    "maker_fee_pct",
    "taker_fee_pct",
    "flat_fee_pct",
    "min_fee_eur",
    "spread_estimate_pct",
    "supports_limit_orders",
    "mica_status",
    "fees_source_url",
    "notes",
}


REQUIRED_FIELDS = {"name", "fee_model", "supports_limit_orders", "mica_status"}


class VenueError(Exception):
    pass


FEE_FIELDS = ("fee_model", "maker_fee_pct", "taker_fee_pct", "flat_fee_pct", "min_fee_eur")
# What earlier versions wrote by themselves: replaced by the newer words, unlike a note of the owner.
OLD_WORDS = {
    "Crypto.com",
    "Βασικές χρεώσεις από τη δημόσια σελίδα της Revolut. Επιβεβαίωσέ τες στον λογαριασμό σου.",
    "Οι δημόσιες σελίδες δείχνουν 1,49% ή 0,99% ανάλογα με τη χώρα, συν ελάχιστη χρέωση. "
    "Δες την ανάλυση χρέωσης στο app και ενημέρωσε την τιμή.",
    "Άγνωστες χρεώσεις μέχρι να τις περάσεις από τον πίνακα χρεώσεων του λογαριασμού σου.",
}


# The simple Revolut app: the least it takes, by the size of the order (below this many euro, this much).
REVOLUT_APP_LEAST = (
    (Decimal(50), Decimal("0.99")),
    (Decimal(150), Decimal("1.49")),
    (Decimal(200), Decimal("1.99")),
)


def seed_venues(db: Session) -> int:
    """New platforms, and the published fees for those whose fees the owner never touched."""
    existing = {v.key: v for v in db.scalars(select(Venue)).all()}
    added = 0
    for spec in SEED_VENUES:
        v = existing.get(spec["key"])
        if v is None:
            db.add(Venue(**spec))
            added += 1
        elif v.fees_verified_at is None:
            for f in FEE_FIELDS:
                setattr(v, f, spec.get(f))
            v.fees_source_url = spec["fees_source_url"]
            v.name = spec["name"] if v.name in OLD_WORDS else v.name
            v.notes = spec["notes"] if v.notes in OLD_WORDS else v.notes
    db.commit()
    return added


def fees_checked_on(key: str, verified_at: datetime | None) -> date | None:
    known = verified_at is None and any(spec["key"] == key for spec in SEED_VENUES)
    return FEES_CHECKED_ON if known else None


def list_venues(db: Session) -> list[Venue]:
    return list(db.scalars(select(Venue).order_by(Venue.id)).all())


def get_venue(db: Session, key: str) -> Venue:
    v = db.scalar(select(Venue).where(Venue.key == key))
    if v is None:
        raise VenueError("Άγνωστη πλατφόρμα")
    return v


def update_venue(db: Session, key: str, changes: dict, user_id: int) -> Venue:
    v = get_venue(db, key)
    changes = dict(changes)
    confirmed = bool(changes.pop("fees_confirmed", False))
    unknown = set(changes) - EDITABLE_FIELDS
    if unknown:
        raise VenueError(f"Fields not editable: {sorted(unknown)}")
    if any(f in REQUIRED_FIELDS and val is None for f, val in changes.items()):
        raise VenueError("Όνομα, τύπος χρέωσης, είδος παραγγελιών και άδεια MiCA δεν μένουν κενά")
    fees_changed = any(f in FEE_FIELDS and getattr(v, f) != val for f, val in changes.items())
    for f, val in changes.items():
        setattr(v, f, val)
    # "Verified by you" only when the owner changed a fee or explicitly confirmed them,
    # never as a side effect of editing notes or MiCA status.
    if fees_changed or confirmed:
        from app.core.db import utcnow

        v.fees_verified_at = utcnow()
    audit.record(db, "venue.updated", user_id=user_id, venue=key, fields=sorted(changes))
    db.commit()
    return v


def create_venue(db: Session, key: str, name: str, user_id: int) -> Venue:
    if db.scalar(select(Venue).where(Venue.key == key)):
        raise VenueError("Υπάρχει ήδη πλατφόρμα με αυτό το κλειδί")
    v = Venue(key=key, name=name, enabled=False)
    db.add(v)
    audit.record(db, "venue.created", user_id=user_id, venue=key)
    db.commit()
    return v


def set_enabled(db: Session, key: str, enabled: bool, user_id: int) -> Venue:
    v = get_venue(db, key)
    if not enabled and v.is_active:
        raise VenueError("Δεν απενεργοποιείται η ενεργή πλατφόρμα. Ενεργοποίησε πρώτα άλλη.")
    v.enabled = enabled
    audit.record(db, "venue.enabled" if enabled else "venue.disabled", user_id=user_id, venue=key)
    db.commit()
    return v


def activate(db: Session, key: str, user_id: int) -> Venue:
    target = get_venue(db, key)
    for v in list_venues(db):
        v.is_active = v.key == key
    target.enabled = True
    audit.record(db, "venue.activated", user_id=user_id, venue=key)
    db.commit()
    return target


def get_mode(db: Session) -> VenueMode:
    return get_setting(db, "venue_mode", "active_only")


def set_mode(db: Session, mode: VenueMode, user_id: int) -> None:
    if mode not in ("active_only", "cheapest_enabled"):
        raise VenueError("Μη έγκυρη λειτουργία πλατφόρμας")
    set_setting(db, "venue_mode", mode)
    audit.record(db, "venue.mode_changed", user_id=user_id, mode=mode)
    db.commit()


@dataclass
class FeeEstimate:
    venue_key: str
    known: bool
    buy_fee_eur: Decimal | None
    sell_fee_eur: Decimal | None
    spread_cost_eur: Decimal | None
    round_trip_eur: Decimal | None
    round_trip_pct: Decimal | None
    reason: str | None = None


def side_fee(v: Venue, amount: Decimal, order_type: str) -> Decimal | None:
    """Fee of one buy or one sell of `amount_eur` (None when the fee is unknown)."""
    if v.fee_model == "flat":
        pct = v.flat_fee_pct
    else:
        pct = v.maker_fee_pct if order_type == "limit" else v.taker_fee_pct
    if pct is None:
        return None
    fee = amount * pct / 100
    if v.key == "revolut_app" and v.fees_verified_at is None:
        return max(fee, next((least for below, least in REVOLUT_APP_LEAST if amount < below), Decimal(0)))
    if v.min_fee_eur is not None:
        fee = max(fee, v.min_fee_eur)
    return fee


def estimate_round_trip(v: Venue, amount_eur: Decimal, order_type: str = "limit") -> FeeEstimate:
    """Cost of buying `amount_eur` and later selling the same value, in EUR."""
    if amount_eur <= 0:
        raise VenueError("Το ποσό πρέπει να είναι θετικό")
    if order_type == "limit" and not v.supports_limit_orders:
        order_type = "market"
    buy = side_fee(v, amount_eur, order_type)
    sell = side_fee(v, amount_eur, order_type)
    if buy is None or sell is None:
        return FeeEstimate(v.key, False, None, None, None, None, None, reason="fees_unknown")
    # Costs are rounded UP to the cent: we never under-estimate what the owner pays.
    q = Decimal("0.01")
    buy = buy.quantize(q, rounding=ROUND_UP)
    sell = sell.quantize(q, rounding=ROUND_UP)
    spread = (amount_eur * (v.spread_estimate_pct or Decimal("0")) / 100).quantize(
        q, rounding=ROUND_UP
    )
    total = buy + sell + spread
    return FeeEstimate(
        venue_key=v.key,
        known=True,
        buy_fee_eur=buy,
        sell_fee_eur=sell,
        spread_cost_eur=spread,
        round_trip_eur=total,
        round_trip_pct=(total / amount_eur * 100).quantize(Decimal("0.0001"), rounding=ROUND_UP),
        reason=None if v.spread_estimate_pct is not None else "spread_not_included",
    )


def compare_fees(db: Session, amount_eur: Decimal, order_type: str = "limit") -> list[FeeEstimate]:
    """Fee estimates for enabled venues, cheapest first.

    Complete estimates (fees and spread known) rank first, then those without a spread
    estimate (their total is a lower bound), then unknown fees.
    """
    estimates = [estimate_round_trip(v, amount_eur, order_type) for v in list_venues(db) if v.enabled]
    return sorted(
        estimates,
        key=lambda e: (
            not e.known,
            e.reason == "spread_not_included",
            e.round_trip_eur if e.round_trip_eur is not None else Decimal("Infinity"),
        ),
    )
