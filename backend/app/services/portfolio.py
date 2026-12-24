# ruff: noqa: E501
"""The owner's own portfolio: hand-recorded buys and sells, average cost, P&L after fees.

The bot never trades: every transaction is one the owner made on their venue and typed in.
Amounts are encrypted at rest and never logged (the audit log gets kind + symbol only).

Method: average cost. A buy adds quantity and cost (price x quantity + fee). A sell realises
(proceeds - fee) - average cost x quantity. Unrealised P&L subtracts the estimated sell fee of
the active venue; when that fee or the current price is unknown, the figure is unknown, not 0.

Drawdown follows the worth of one unit, like a fund's share price: it starts at (current value +
sale money not used again) / new money put in, and then moves only with gains and losses, so adding
money neither hides a loss nor creates one. The drop is measured from max(1.0, best reading).
Money that goes round (a sale that pays for the next buy, one coin exchanged for another) is counted
once: counted every time, a year of trades would make any loss look small and the freeze would not come.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation
from typing import Any, NamedTuple

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.locks import money_lock
from app.core.timeutil import athens_local, month_key
from app.models import (
    AssetAssessment,
    PortfolioSnapshot,
    PortfolioTransaction,
    ResearchCycle,
    User,
    Venue,
)
from app.services import audit, live_prices
from app.services import venues as venue_svc

ZERO = Decimal("0")
ONE = Decimal("1")
CENT = Decimal("0.01")
QTY_EPS = Decimal("0.000000001")
PRICE_STALE_AFTER = timedelta(hours=6)
# Older than this, a price says nothing about today's drawdown: unknown, so no new buys.
DRAWDOWN_PRICE_MAX_AGE = timedelta(hours=24)
EARLIEST = datetime(2009, 1, 3, tzinfo=UTC)


class PortfolioError(ValueError):
    pass


def _d(v: Any) -> Decimal:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError) as e:  # pragma: no cover - data written by us
        raise PortfolioError("Μη έγκυρος αριθμός") from e


def money(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_DOWN)


def shown(v: Decimal) -> Decimal:
    """A result as every page shows it: nearest cent, so the same number never differs between two of them."""
    return v.quantize(CENT, rounding=ROUND_HALF_UP) + ZERO  # + 0: never "-0.00"


def cost_up(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_UP)


@dataclass
class Tx:
    id: int
    kind: str
    symbol: str
    coingecko_id: str | None
    venue_key: str | None
    executed_at: datetime
    quantity: Decimal
    price_eur: Decimal
    fee_eur: Decimal
    note: str | None
    from_fund: bool
    exchanged: bool = False  # bought with a coin sold at the same moment: no new money went in
    ref: str | None = None  # the exchange's own number of the order it came from

    @property
    def gross(self) -> Decimal:
        return self.quantity * self.price_eur

    @property
    def cash(self) -> Decimal:
        """Money out for a buy (gross + fee), money in for a sell (gross - fee)."""
        return self.gross + self.fee_eur if self.kind == "buy" else self.gross - self.fee_eur


def _tx(r: PortfolioTransaction) -> Tx:
    d = r.data or {}
    return Tx(
        id=r.id,
        kind=r.kind,
        symbol=r.symbol,
        coingecko_id=r.coingecko_id,
        venue_key=r.venue_key,
        executed_at=r.executed_at,
        quantity=_d(d.get("quantity", "0")),
        price_eur=_d(d.get("price_eur", "0")),
        fee_eur=_d(d.get("fee_eur", "0")),
        note=d.get("note"),
        from_fund=bool(d.get("from_fund")),
        exchanged=bool(d.get("exchanged")),
        ref=d.get("ref"),
    )


def transactions(db: Session, user: User) -> list[Tx]:
    rows = db.scalars(
        select(PortfolioTransaction)
        .where(PortfolioTransaction.user_id == user.id)
        .order_by(PortfolioTransaction.executed_at, PortfolioTransaction.id)
    ).all()
    return [_tx(r) for r in rows]


# ---------------------------------------------------------------- replay


@dataclass
class Position:
    symbol: str
    coingecko_id: str | None = None
    quantity: Decimal = ZERO
    cost: Decimal = ZERO  # incl. buy fees, for the quantity still held
    realized: Decimal = ZERO
    bought: Decimal = ZERO
    venue_key: str | None = None


@dataclass
class Realized:
    tx_id: int
    symbol: str
    at: datetime
    month: str
    quantity: Decimal
    proceeds: Decimal
    cost: Decimal
    pnl: Decimal


@dataclass
class Replay:
    positions: dict[str, Position] = field(default_factory=dict)
    realized: list[Realized] = field(default_factory=list)
    invested: Decimal = ZERO  # all buys incl. fees, except what an exchange paid for
    received: Decimal = ZERO  # all sells net of fees, except what an exchange spent at the same moment
    exchanged: Decimal = ZERO  # what went straight from one coin into another
    put_in: Decimal = ZERO  # buys that no earlier sale could have paid for
    spare: Decimal = ZERO  # sale money that no later buy used


def replay(txs: list[Tx]) -> Replay:
    """Average-cost replay in time order. Raises PortfolioError if a sell exceeds holdings."""
    out = Replay()
    sales: dict[datetime, Decimal] = {}  # what the sales of a moment can pay for in the same moment
    for t in txs:
        if t.kind == "sell":
            sales[t.executed_at] = sales.get(t.executed_at, ZERO) + t.cash
    for t in sorted(txs, key=lambda t: (t.executed_at, t.id)):
        p = out.positions.setdefault(t.symbol, Position(symbol=t.symbol))
        p.coingecko_id = t.coingecko_id or p.coingecko_id
        p.venue_key = t.venue_key or p.venue_key
        if t.kind == "buy":
            p.quantity += t.quantity
            p.cost += t.cash
            p.bought += t.cash
            swapped = max(ZERO, min(t.cash, sales.get(t.executed_at, ZERO))) if t.exchanged else ZERO
            if swapped:  # the sale may come right after: until then these two are below zero
                sales[t.executed_at] -= swapped
                out.exchanged += swapped
                out.received -= swapped
                out.spare -= swapped
            fresh = t.cash - swapped
            out.invested += fresh
            reused = min(fresh, max(ZERO, out.spare))
            out.spare -= reused
            out.put_in += fresh - reused
            continue
        if p.quantity <= 0 or t.quantity > p.quantity + QTY_EPS:
            raise PortfolioError(
                f"Η πώληση {t.symbol} ξεπερνά την ποσότητα που είχες εκείνη τη στιγμή "
                f"({_fmt_qty(p.quantity)})."
            )
        q = min(t.quantity, p.quantity)
        removed = p.cost * q / p.quantity if p.quantity > 0 else ZERO
        pnl = t.cash - removed
        p.quantity -= q
        p.cost -= removed
        p.realized += pnl
        if p.quantity <= QTY_EPS:
            p.quantity, p.cost = ZERO, ZERO
        out.received += t.cash
        out.spare += t.cash
        out.realized.append(
            Realized(t.id, t.symbol, t.executed_at, month_key(t.executed_at), q, t.cash, removed, pnl)
        )
    return out


def check_same_coin(txs: list[Tx], symbol: str) -> None:
    """Two coins behind one ticker may follow each other, never overlap: they would share one cost."""
    held, coin = ZERO, None
    for t in sorted((t for t in txs if t.symbol == symbol), key=lambda t: (t.executed_at, t.id)):
        if held > QTY_EPS and coin and t.coingecko_id and t.coingecko_id != coin:
            raise PortfolioError(
                f"Εκείνη τη στιγμή είχες άλλο νόμισμα με το σύμβολο {symbol} ({coin}). "
                "Δύο διαφορετικά νομίσματα δεν μπαίνουν στην ίδια θέση."
            )
        coin = (t.coingecko_id or coin) if held > QTY_EPS else t.coingecko_id
        held += t.quantity if t.kind == "buy" else -min(t.quantity, held)


def _fmt_qty(q: Decimal) -> str:
    return f"{q.normalize():f}"


# ---------------------------------------------------------------- write


def add_transaction(
    db: Session,
    user: User,
    *,
    kind: str,
    symbol: str,
    quantity: Decimal,
    price_eur: Decimal,
    fee_eur: Decimal,
    executed_at: datetime,
    coingecko_id: str | None = None,
    venue_key: str | None = None,
    note: str | None = None,
    from_fund: bool = False,
    exchanged: bool = False,
) -> PortfolioTransaction:
    from app.services import opportunity_fund as fund

    if kind not in ("buy", "sell"):
        raise PortfolioError("Η κίνηση πρέπει να είναι αγορά ή πώληση")
    if quantity <= 0 or price_eur <= 0 or fee_eur < 0:
        raise PortfolioError("Ποσότητα και τιμή πρέπει να είναι θετικές, η χρέωση όχι αρνητική")
    if executed_at.tzinfo is None:
        raise PortfolioError("Η ημερομηνία χρειάζεται ζώνη ώρας")
    if executed_at > utcnow() + timedelta(minutes=5) or executed_at < EARLIEST:
        raise PortfolioError("Η ημερομηνία δεν μπορεί να είναι στο μέλλον")
    if from_fund and kind != "buy":
        raise PortfolioError("Από το Ταμείο Ευκαιριών γίνονται μόνο αγορές")
    if exchanged and (kind != "buy" or from_fund):
        raise PortfolioError("Μόνο μια αγορά χωρίς το Ταμείο Ευκαιριών πληρώνεται με άλλο νόμισμα")
    if venue_key is not None and db.scalar(select(Venue.key).where(Venue.key == venue_key)) is None:
        raise PortfolioError("Άγνωστη πλατφόρμα")
    symbol = symbol.upper()
    with money_lock:
        return _add_locked(
            db, user, fund, kind, symbol, coingecko_id, venue_key, executed_at, quantity, price_eur, fee_eur, note, from_fund, exchanged
        )


def _paid_with(existing: list[Tx], new: Tx) -> datetime:
    """A purchase paid with another coin needs the sale of that coin in the same minute, and each sale pays once.
    Returns the exact moment of the sale: the two are one trade."""
    minute = new.executed_at.replace(second=0, microsecond=0)
    at_once = [t for t in existing if t.executed_at.replace(second=0, microsecond=0) == minute]
    used = [t.executed_at for t in at_once if t.exchanged]
    sold = [t for t in at_once if t.kind == "sell" and t.symbol != new.symbol and t.executed_at not in used]
    if not sold:
        raise PortfolioError(
            "Γράψε πρώτα την πώληση του νομίσματος που έδωσες, με την ίδια ημερομηνία και ώρα, και μετά αυτή την αγορά"
        )
    paid = min(sold, key=lambda t: abs(t.cash - new.cash))
    if abs(paid.cash - new.cash) > new.cash / 20:
        # Otherwise the rest would be new money that no limit counts.
        raise PortfolioError(
            "Η αξία της αγοράς πρέπει να είναι περίπου όση και της πώλησης που την πλήρωσε. "
            "Αν έβαλες και άλλα χρήματα, γράψε τα σε δεύτερη αγορά"
        )
    return paid.executed_at


def _add_locked(
    db: Session, user: User, fund: Any, kind: str, symbol: str, coingecko_id: str | None, venue_key: str | None,
    executed_at: datetime, quantity: Decimal, price_eur: Decimal, fee_eur: Decimal, note: str | None, from_fund: bool, exchanged: bool,
) -> PortfolioTransaction:  # fmt: skip
    from app.services import journal  # local: journal reads the portfolio

    existing = transactions(db, user)
    # Same id order as the database will give: a sell in the same minute as its buy comes after it.
    next_id = max((t.id for t in existing), default=0) + 1
    new = Tx(next_id, kind, symbol, coingecko_id, venue_key, executed_at, quantity, price_eur, fee_eur, note, from_fund, exchanged)
    if exchanged:
        executed_at = new.executed_at = _paid_with(existing, new)
    replay([*existing, new])  # validates every later sell too
    check_same_coin([*existing, new], symbol)

    approval = None
    if from_fund:
        approval = fund.active_approval(db, user, symbol)
        if approval is None:
            raise PortfolioError("Δεν υπάρχει ενεργή έγκρισή σου για χρήση του Ταμείου Ευκαιριών σε αυτό το νόμισμα")
        if cost_up(new.cash) > _d(approval.data["amount_eur"]):
            raise PortfolioError("Η αγορά ξεπερνά το ποσό που ενέκρινες από το Ταμείο Ευκαιριών")
        if athens_local(executed_at).date() < athens_local(approval.created_at).date():
            raise PortfolioError("Η αγορά έγινε πριν από την έγκριση του Ταμείου Ευκαιριών: καταχώρισέ τη χωρίς το Ταμείο")
        if cost_up(new.cash) > fund_limit(db, user):
            raise PortfolioError(
                "Τα όρια άλλαξαν από τότε που ενέκρινες: το Ταμείο Ευκαιριών δεν φτάνει πια για αυτό το ποσό. "
                "Αν η αγορά έγινε, καταχώρισέ τη χωρίς το Ταμείο."
            )

    row = PortfolioTransaction(
        user_id=user.id,
        kind=kind,
        symbol=symbol,
        coingecko_id=coingecko_id,
        venue_key=venue_key,
        executed_at=executed_at,
        data={
            "quantity": str(quantity),
            "price_eur": str(price_eur),
            "fee_eur": str(fee_eur),
            "note": (note or "").strip()[:300] or None,
            "from_fund": from_fund,
            **({"exchanged": True} if exchanged else {}),
        },
    )
    before_change(db, user, executed_at, existing, [*existing, new])
    db.add(row)
    db.flush()
    journal.relink(db, user, [row])
    if approval is not None:
        approval.used_at = utcnow()
    audit.record(db, "portfolio.transaction_added", user_id=user.id, kind=kind, symbol=symbol)
    db.commit()
    return row


def fund_limit(db: Session, user: User) -> Decimal:
    """The most one buy may take from the fund now, whatever was approved under older limits."""
    from app.services import sizing  # local: sizing reads the portfolio

    return sizing.fund_most(sizing.build_context(db, user))


def before_change(db: Session, user: User, executed_at: datetime, before: list[Tx], after: list[Tx]) -> None:
    """Keep the drawdown honest around a change in the records (call inside `money_lock`).

    A buy or sell made today: take a reading first, so a fall that already happened is not mixed
    with the new money. An older or deleted one: readings from that day on did not know about it
    (or knew a wrong one), so they are dropped, but the fall they had measured is not (`_carry_fall`).
    """
    day = athens_local(executed_at).date()
    if len(after) > len(before) and day >= athens_local(utcnow()).date():
        known = summary(db, user)["drawdown"]["known"]
        snaps = [] if known or not before else _readings(db, user)
        if snaps and "pending" not in snaps[-1].data:
            # No price today, so no reading: the next one looks at these older records first.
            snaps[-1].data = {**snaps[-1].data, "pending": max(t.id for t in before)}
    else:
        _carry_fall(db, user, day, before, after)


def _worth_of(rp: Replay, quotes: dict[str, Quote]) -> Decimal:
    return _held_value([p for p in rp.positions.values() if p.quantity > 0], quotes)


def _carry_fall(db: Session, user: User, since: date, before: list[Tx], after: list[Tx]) -> None:
    """Drop the readings from `since` on without forgetting how far the portfolio had fallen.

    The changed records are weighed by their size: a forgotten buy of 1 euro cannot lift the freeze, and
    a large one that never lost anything makes the fall smaller, as it would have been. What a changed
    record itself lost is added (or taken out, when it is deleted: a mistyped price leaves no trace).
    """
    snaps = _readings(db, user)
    old, new = replay(before), replay(after)
    dropped = any(s.day >= since for s in snaps)
    h = _history(snaps, None)
    db.execute(delete(PortfolioSnapshot).where(PortfolioSnapshot.user_id == user.id, PortfolioSnapshot.day >= since))
    if not dropped or h.unit is None:
        return
    ids = {p.coingecko_id for rp in (old, new) for p in rp.positions.values() if p.coingecko_id}
    quotes = latest_quotes(db, sorted(ids))
    v0, v1 = _worth_of(old, quotes), _worth_of(new, quotes)
    unit = _unit_now(db, h.unit, h.prev, before, old, v0) if old.invested > 0 else h.unit
    fall = max(ZERO, 1 - unit / max(h.peak, unit)) if max(h.peak, unit) > 0 else ZERO
    # What the changed records gained or lost by themselves.
    own = (v1 + new.received - new.invested) - (v0 + old.received - old.invested)
    if v0 > 0 and fall < 1:
        best = v0 / (1 - fall)
        lost = best - v0
        if len(after) > len(before) and new.received > old.received and v1 < CENT:
            # A forgotten sale of everything: the fall ended at the price of the sale.
            fall = min(ONE, max(ZERO, (lost - own) / best))
        elif len(after) > len(before):
            extra = max(ZERO, -own)
            fall = (lost + extra) / (best + extra + max(ZERO, v1 - v0))
        else:
            extra = min(lost, max(ZERO, own))
            fall = (lost - extra) / (best - extra)
    left = _history([s for s in snaps if s.day < since], None)
    if new.invested <= 0:
        index = Decimal("1")
    elif left.unit is None:
        index = _first_index(v1, new)
    else:
        index = _grow(left.unit, left.prev, v1, *_same_way(left.prev, new))
    high = index / (1 - min(fall, Decimal("0.99")))
    if high <= max(left.peak, index):
        return  # the older readings already say at least as much
    db.add(PortfolioSnapshot(user_id=user.id, day=athens_local(utcnow()).date(), data={
        "unit": str(index), "high": str(high), "value": str(v1), "invested": str(new.invested), "received": str(new.received), "net": True,
    }))
    db.flush()


def recorded_value(db: Session, user: User) -> Decimal:
    """What the recorded holdings are worth now; a holding without a price counts at what it cost."""
    held = [p for p in replay(transactions(db, user)).positions.values() if p.quantity > 0]
    return _held_value(held, latest_quotes(db, [p.coingecko_id for p in held if p.coingecko_id]))


def _dust(p: Position, quotes: dict[str, Quote]) -> bool:
    """What a sale leaves behind (under a cent both in cost and in worth): kept in the records, not a position.
    A coin that lost its whole worth is not dust: its cost still counts as a loss."""
    q = quotes.get(p.coingecko_id or "")
    return p.cost < CENT and (q is None or p.quantity * Decimal(str(q.price_eur)) < CENT)


def _held_value(held: list[Position], quotes: dict[str, Any]) -> Decimal:
    total = ZERO
    for p in held:
        q = quotes.get(p.coingecko_id or "")
        total += money(p.quantity * Decimal(str(q.price_eur))) if q else p.cost
    return total


def delete_transaction(db: Session, user: User, tx_id: int) -> None:
    with money_lock:
        _delete_locked(db, user, tx_id)


def _delete_locked(db: Session, user: User, tx_id: int) -> None:
    from app.services import proofs, revolut_link

    row = db.get(PortfolioTransaction, tx_id)
    if row is None or row.user_id != user.id:
        raise LookupError("Δεν βρέθηκε η κίνηση")
    existing = transactions(db, user)
    remaining = [t for t in existing if t.id != tx_id]
    try:
        replay(remaining)
        check_same_coin(remaining, row.symbol)
    except PortfolioError as e:
        raise PortfolioError(
            "Δεν διαγράφεται: μια μεταγενέστερη κίνηση στηρίζεται πάνω της. Διάγραψε πρώτα εκείνη."
        ) from e
    before_change(db, user, row.executed_at, existing, remaining)
    proofs.forget(db, user, tx_id)
    if row.data.get("ref"):  # deleted here: the connection must not put it back by itself
        revolut_link.leave_out(db, {row.data["ref"]})
    db.delete(row)
    audit.record(db, "portfolio.transaction_deleted", user_id=user.id, symbol=row.symbol)
    db.commit()


# ---------------------------------------------------------------- prices & summary


@dataclass
class Quote:
    price_eur: float
    retrieved_at: datetime | None
    stale: bool


def latest_quotes(db: Session, coingecko_ids: list[str]) -> dict[str, Quote]:
    """Newest known price per asset: from the last research cycle, or from the check every few
    minutes when that is newer. Always with its time."""
    if not coingecko_ids:
        return {}
    last = (  # only the newest row of each coin: the history grows by eight cycles a day
        select(AssetAssessment.coingecko_id, func.max(AssetAssessment.cycle_id).label("cycle_id"))
        .join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id)
        .where(
            AssetAssessment.coingecko_id.in_(coingecko_ids),
            ResearchCycle.status.in_(("completed", "partial")),
            AssetAssessment.price_eur.is_not(None),
        )
        .group_by(AssetAssessment.coingecko_id)
        .subquery()
    )
    out: dict[str, Quote] = {}
    now = utcnow()
    for cid, price, at in db.execute(
        select(AssetAssessment.coingecko_id, AssetAssessment.price_eur, AssetAssessment.price_retrieved_at)
        .join(last, (last.c.coingecko_id == AssetAssessment.coingecko_id) & (last.c.cycle_id == AssetAssessment.cycle_id))
    ):
        live = live_prices.newest(cid, at)
        if live is not None:
            price, at = live.price_eur, live.at
        out[cid] = Quote(price, at, at is None or now - at > PRICE_STALE_AFTER)
    return out


def active_venue(db: Session) -> Venue | None:
    return db.scalar(select(Venue).where(Venue.is_active.is_(True)))


def _sell_fee(venue: Venue | None, value: Decimal, order: str | None = None) -> Decimal | None:
    if venue is None or value <= 0:
        return None if venue is None else ZERO
    fee = venue_svc.side_fee(venue, value, order or ("limit" if venue.supports_limit_orders else "market"))
    if fee is None:
        return None
    spread = value * (venue.spread_estimate_pct or ZERO) / 100
    return min(cost_up(fee + spread), value)  # a sale can bring nothing, never less


def break_even(p: Position, venue: Venue | None) -> Decimal | None:
    """The price at which selling everything gives back what it cost, after the fee of the sale."""
    if p.quantity <= 0 or p.cost <= 0:
        return None
    worth = p.cost
    for _ in range(40):  # the fee depends on the value being looked for
        fee = _sell_fee(venue, worth)
        if fee is None:
            return None
        if p.cost + fee - worth < Decimal("0.0001"):
            return worth / p.quantity
        worth = p.cost + fee
    return None


def unit_price(v: Decimal | None) -> str | None:
    """A price per coin keeps its digits: some coins cost a tiny part of a cent."""
    return None if v is None else f"{v.quantize(Decimal('0.0001')) if abs(v) >= 1 else Decimal(f'{v:.6g}'):f}"


def _num(v: Decimal | None) -> str | None:
    return None if v is None else str(shown(v) if abs(v) >= 1 or v == 0 else v.quantize(Decimal("0.0001")))


def summary(db: Session, user: User, record_snapshot: bool = True) -> dict[str, Any]:
    if not record_snapshot:
        return _summary(db, user, False)
    with money_lock:  # the reading must belong to the records it was computed from
        return _summary(db, user, True)


def _summary(db: Session, user: User, record_snapshot: bool) -> dict[str, Any]:
    txs = transactions(db, user)
    rp = replay(txs)
    venue = active_venue(db)
    held = [p for p in rp.positions.values() if p.quantity > 0]
    quotes = latest_quotes(db, [p.coingecko_id for p in held if p.coingecko_id])
    open_pos = [p for p in held if not _dust(p, quotes)]

    holdings = []
    total_value: Decimal | None = ZERO
    total_unrealized: Decimal | None = ZERO
    for p in sorted(open_pos, key=lambda p: -p.cost):
        q = quotes.get(p.coingecko_id or "")
        value = money(p.quantity * Decimal(str(q.price_eur))) if q else None
        fee = _sell_fee(venue, value) if value is not None else None
        unreal = (value - fee - p.cost) if value is not None and fee is not None else None
        if value is None:
            total_value = None
        elif total_value is not None:
            total_value += value
        if unreal is None:
            total_unrealized = None
        elif total_unrealized is not None:
            total_unrealized += unreal
        even = break_even(p, venue)
        holdings.append(
            {
                "break_even_eur": unit_price(even),
                "to_even_pct": float(round((even / Decimal(str(q.price_eur)) - 1) * 100, 2)) if even is not None and q and q.price_eur else None,
                "symbol": p.symbol,
                "coingecko_id": p.coingecko_id,
                "quantity": _fmt_qty(p.quantity),
                "cost_eur": _num(p.cost),
                "avg_cost_eur": unit_price(p.cost / p.quantity),
                "price_eur": q.price_eur if q else None,
                "price_retrieved_at": q.retrieved_at if q else None,
                "price_stale": q.stale if q else None,
                "value_eur": _num(value),
                "est_sell_fee_eur": _num(fee),
                "unrealized_eur": _num(unreal),
                "unrealized_pct": float(round(unreal / p.cost * 100, 2)) if unreal is not None and p.cost else None,
                "realized_eur": _num(p.realized),
            }
        )

    if total_value is not None:
        for h in holdings:
            h["weight_pct"] = (
                round(float(Decimal(h["value_eur"]) / total_value * 100), 1) if total_value > 0 else None
            )

    now = utcnow()
    this_month = month_key(now)
    regular_month = sum(
        (t.cash for t in txs if t.kind == "buy" and not t.from_fund and not t.exchanged and month_key(t.executed_at) == this_month),
        ZERO,
    )
    fund_month = sum(
        (t.cash for t in txs if t.kind == "buy" and t.from_fund and month_key(t.executed_at) == this_month), ZERO
    )
    by_month: dict[str, Decimal] = {}
    by_asset: dict[str, Decimal] = {}
    for r in rp.realized:
        by_month[r.month] = by_month.get(r.month, ZERO) + r.pnl
        by_asset[r.symbol] = by_asset.get(r.symbol, ZERO) + r.pnl
    realized_total = sum((r.pnl for r in rp.realized), ZERO)
    realized_this_month = by_month.get(this_month, ZERO)

    fresh = all(
        (q := quotes.get(p.coingecko_id or "")) and q.retrieved_at and now - q.retrieved_at <= DRAWDOWN_PRICE_MAX_AGE
        for p in open_pos
    )
    dd = drawdown(db, user, total_value if fresh else None, rp, record_snapshot, txs)
    return {
        "holdings": holdings,
        "open_positions": len(open_pos),
        "venue_key": venue.key if venue else None,
        "totals": {
            "cost_eur": _num(sum((p.cost for p in open_pos), ZERO)),
            "value_eur": _num(total_value),
            "unrealized_eur": _num(total_unrealized),
            "realized_eur": _num(realized_total),
            "invested_eur": _num(rp.invested),
            "received_eur": _num(rp.received),
        },
        "month": {
            "key": this_month,
            "invested_eur": _num(regular_month),
            "fund_used_eur": _num(fund_month),
            "realized_eur": _num(realized_this_month),
        },
        "realized_by_month": [{"month": k, "pnl_eur": _num(v)} for k, v in sorted(by_month.items())],
        "realized_by_asset": [
            {"symbol": k, "pnl_eur": _num(v)} for k, v in sorted(by_asset.items(), key=lambda kv: kv[1])
        ],
        "realized_events": [
            {
                "tx_id": r.tx_id,
                "symbol": r.symbol,
                "at": r.at,
                "month": r.month,
                "quantity": _fmt_qty(r.quantity),
                "proceeds_eur": _num(r.proceeds),
                "cost_eur": _num(r.cost),
                "pnl_eur": _num(r.pnl),
            }
            for r in reversed(rp.realized)
        ],
        "drawdown": dd,
        "_raw": {  # internal use (sizing/risk); stripped by the API
            "positions": open_pos,
            "recorded": bool(txs),
            "value": total_value,
            "held_value": _held_value(open_pos, quotes),
            "regular_month": regular_month,
            "realized_this_month": realized_this_month,
        },
    }


def _grow(unit: Decimal, prev: dict[str, Any], value: Decimal, invested: Decimal, received: Decimal) -> Decimal:
    """Worth of one unit now, from the previous reading. New money buys units: it is neither gain nor loss."""
    put_in = invested - _d(prev.get("invested", "0"))
    taken_out = received - _d(prev.get("received", "0"))
    base = _d(prev.get("value", "0")) + put_in
    if put_in < 0 or taken_out < 0 or base <= 0:
        return unit
    return unit * (value + taken_out) / base


def _first_index(value: Decimal, rp: Replay) -> Decimal:
    return (value + rp.spare) / rp.put_in if rp.put_in > 0 else ONE


def _same_way(prev: dict[str, Any], rp: Replay) -> tuple[Decimal, Decimal]:
    """Money in and out counted as the previous reading counted it: before 0.30 an exchange was in both."""
    extra = ZERO if prev.get("net") else rp.exchanged
    return rp.invested + extra, rp.received + extra


def _unit_now(db: Session, unit: Decimal, prev: dict[str, Any], txs: Sequence[Tx], rp: Replay, value: Decimal) -> Decimal:
    """Worth of one unit now. When records were added while no price was known (`pending`), what was
    held until then is weighed first: a fall that had already happened is not spread over new money."""
    last = prev.get("pending")
    if last is not None:
        try:
            old = replay([t for t in txs if t.id <= last])
        except PortfolioError:  # those records alone no longer add up (one was corrected since)
            old = Replay()
        if old.invested > 0:
            ids = [p.coingecko_id for p in old.positions.values() if p.quantity > 0 and p.coingecko_id]
            worth = _worth_of(old, latest_quotes(db, ids))
            unit = _grow(unit, prev, worth, *_same_way(prev, old))
            prev = {"value": str(worth), "invested": str(old.invested), "received": str(old.received), "net": True}
    grown = _grow(unit, prev, value, *_same_way(prev, rp))
    # Readings from before 0.30 may hide a loss behind exchanges: the honest first reading wins when it is worse.
    return min(grown, _first_index(value, rp)) if rp.exchanged and not prev.get("net") else grown


class _History(NamedTuple):
    unit: Decimal | None  # the last reading (None: there is none)
    peak: Decimal
    prev: dict[str, Any]
    today_high: Decimal


def _readings(db: Session, user: User) -> list[PortfolioSnapshot]:
    return list(db.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.user_id == user.id).order_by(PortfolioSnapshot.day)).all())


def _history(snaps: list[PortfolioSnapshot], today: date | None) -> _History:
    unit, peak = None, Decimal("1")
    prev: dict[str, Any] = {}
    today_high = ZERO
    for s in snaps:
        d = s.data
        if "unit" in d:
            u = _d(d["unit"])
        elif unit is None:
            paid = _d(d.get("invested", "0"))
            u = (_d(d.get("value", "0")) + _d(d.get("received", "0"))) / paid if paid > 0 else Decimal("1")
        else:  # written before 0.10: same money figures, older formula
            u = _grow(unit, prev, _d(d.get("value", "0")), _d(d.get("invested", "0")), _d(d.get("received", "0")))
        high = max(u, _d(d["high"])) if "high" in d else u
        peak = max(peak, high)
        unit, prev = u, d
        if s.day == today:
            today_high = high
    return _History(unit, peak, prev, today_high)


def drawdown(db: Session, user: User, value: Decimal | None, rp: Replay, record: bool, txs: Sequence[Tx] = ()) -> dict[str, Any]:
    """Fall from the best point, measured on the worth of one unit (like a fund's share price).

    The first reading is what everything is worth against what was paid; later ones follow the
    change since the previous reading. Adding money therefore neither hides a loss nor creates one.
    """
    if rp.invested <= 0:
        return {"pct": 0.0, "index": None, "peak_index": None, "known": True}
    if value is None:
        return {"pct": None, "index": None, "peak_index": None, "known": False}
    today = athens_local(utcnow()).date()
    snaps = _readings(db, user)
    unit, peak, prev, today_high = _history(snaps, today)
    if unit is None:
        index = _first_index(value, rp)
    else:
        index = _unit_now(db, unit, prev, txs, rp, value)
    peak = max(peak, index)
    if record:
        row = next((s for s in snaps if s.day == today), None)
        payload = {
            "unit": str(index), "high": str(max(today_high, index)), "value": str(value),
            "invested": str(rp.invested), "received": str(rp.received), "net": True,
        }  # fmt: skip
        if row is None:
            db.add(PortfolioSnapshot(user_id=user.id, day=today, data=payload))
        else:
            row.data, row.updated_at = payload, utcnow()
        db.commit()
    pct = max(ZERO, (1 - index / peak) * 100)
    return {
        "pct": float(round(pct, 2)),
        "index": float(round(index, 4)),
        "peak_index": float(round(peak, 4)),
        "known": True,
    }


def public(summary_dict: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in summary_dict.items() if not k.startswith("_")}


def export_csv(db: Session, user: User) -> str:
    """All transactions + realised P&L per sell (average cost), for the owner's tax records."""
    txs = transactions(db, user)
    realized = {r.tx_id: r for r in replay(txs).realized}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        ["date_utc", "kind", "symbol", "quantity", "price_eur", "fee_eur", "total_eur", "venue",
         "from_opportunity_fund", "realized_pnl_eur", "note"]
    )
    for t in txs:
        r = realized.get(t.id)
        w.writerow(
            [
                t.executed_at.isoformat(),
                t.kind,
                t.symbol,
                _fmt_qty(t.quantity),
                _fmt_qty(t.price_eur),
                _fmt_qty(t.fee_eur),
                str(shown(t.cash)),
                t.venue_key or "",
                "yes" if t.from_fund else "",
                str(shown(r.pnl)) if r else "",
                _safe_cell(t.note or ""),
            ]
        )
    return buf.getvalue()


def _safe_cell(s: str) -> str:
    """Neutralise spreadsheet formula injection in free text."""
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def tx_out(t: Tx) -> dict[str, Any]:
    return {
        "id": t.id,
        "kind": t.kind,
        "symbol": t.symbol,
        "coingecko_id": t.coingecko_id,
        "venue_key": t.venue_key,
        "executed_at": t.executed_at,
        "quantity": _fmt_qty(t.quantity),
        "price_eur": _fmt_qty(t.price_eur),
        "fee_eur": _fmt_qty(t.fee_eur),
        "total_eur": str(shown(t.cash)),
        "note": t.note,
        "from_fund": t.from_fund,
        "exchanged": t.exchanged,
    }
