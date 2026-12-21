# ruff: noqa: E501
"""The owner's own portfolio: hand-recorded buys and sells, average cost, P&L after fees.

The bot never trades: every transaction is one the owner made on their venue and typed in.
Amounts are encrypted at rest and never logged (the audit log gets kind + symbol only).

Method: average cost. A buy adds quantity and cost (price x quantity + fee). A sell realises
(proceeds - fee) - average cost x quantity. Unrealised P&L subtracts the estimated sell fee of
the active venue; when that fee or the current price is unknown, the figure is unknown, not 0.

Drawdown uses a performance index = (current value + money received from sells) / money put
in (buys incl. fees). The drop is measured from max(1.0, best index seen): from what was put
in, or from the best point since, whichever is higher.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_local, month_key
from app.models import (
    AssetAssessment,
    PortfolioSnapshot,
    PortfolioTransaction,
    ResearchCycle,
    User,
    Venue,
)
from app.services import audit
from app.services import venues as venue_svc

ZERO = Decimal("0")
CENT = Decimal("0.01")
QTY_EPS = Decimal("0.000000001")
PRICE_STALE_AFTER = timedelta(hours=6)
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
    invested: Decimal = ZERO  # all buys incl. fees
    received: Decimal = ZERO  # all sells net of fees


def replay(txs: list[Tx]) -> Replay:
    """Average-cost replay in time order. Raises PortfolioError if a sell exceeds holdings."""
    out = Replay()
    for t in sorted(txs, key=lambda t: (t.executed_at, t.id)):
        p = out.positions.setdefault(t.symbol, Position(symbol=t.symbol))
        p.coingecko_id = t.coingecko_id or p.coingecko_id
        p.venue_key = t.venue_key or p.venue_key
        if t.kind == "buy":
            p.quantity += t.quantity
            p.cost += t.cash
            p.bought += t.cash
            out.invested += t.cash
            continue
        if t.quantity > p.quantity + QTY_EPS:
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
        out.realized.append(
            Realized(t.id, t.symbol, t.executed_at, month_key(t.executed_at), q, t.cash, removed, pnl)
        )
    return out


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
    if venue_key is not None and db.scalar(select(Venue.key).where(Venue.key == venue_key)) is None:
        raise PortfolioError("Άγνωστη πλατφόρμα")
    symbol = symbol.upper()
    new = Tx(0, kind, symbol, coingecko_id, venue_key, executed_at, quantity, price_eur, fee_eur, note, from_fund)
    replay([*transactions(db, user), new])  # validates every later sell too

    approval = None
    if from_fund:
        approval = fund.active_approval(db, user, symbol)
        if approval is None:
            raise PortfolioError("Δεν υπάρχει ενεργή έγκρισή σου για χρήση του Ταμείου Ευκαιριών σε αυτό το νόμισμα")
        if cost_up(new.cash) > _d(approval.data["amount_eur"]):
            raise PortfolioError("Η αγορά ξεπερνά το ποσό που ενέκρινες από το Ταμείο Ευκαιριών")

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
        },
    )
    db.add(row)
    if approval is not None:
        approval.used_at = utcnow()
    audit.record(db, "portfolio.transaction_added", user_id=user.id, kind=kind, symbol=symbol)
    db.commit()
    return row


def delete_transaction(db: Session, user: User, tx_id: int) -> None:
    row = db.get(PortfolioTransaction, tx_id)
    if row is None or row.user_id != user.id:
        raise LookupError("Δεν βρέθηκε η κίνηση")
    remaining = [t for t in transactions(db, user) if t.id != tx_id]
    try:
        replay(remaining)
    except PortfolioError as e:
        raise PortfolioError(
            "Δεν διαγράφεται: μια μεταγενέστερη πώληση θα ξεπερνούσε την ποσότητα. Διάγραψε πρώτα την πώληση."
        ) from e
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
    """Latest research-cycle price per asset (never presented as live)."""
    if not coingecko_ids:
        return {}
    rows = db.execute(
        select(AssetAssessment.coingecko_id, AssetAssessment.price_eur, AssetAssessment.price_retrieved_at)
        .join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id)
        .where(
            AssetAssessment.coingecko_id.in_(coingecko_ids),
            ResearchCycle.status.in_(("completed", "partial")),
            AssetAssessment.price_eur.is_not(None),
        )
        .order_by(AssetAssessment.cycle_id.desc())
    ).all()
    out: dict[str, Quote] = {}
    now = utcnow()
    for cid, price, at in rows:
        if cid not in out:
            out[cid] = Quote(price, at, at is None or now - at > PRICE_STALE_AFTER)
    return out


def active_venue(db: Session) -> Venue | None:
    return db.scalar(select(Venue).where(Venue.is_active.is_(True)))


def _sell_fee(venue: Venue | None, value: Decimal) -> Decimal | None:
    if venue is None or value <= 0:
        return None if venue is None else ZERO
    fee = venue_svc.side_fee(venue, value, "limit" if venue.supports_limit_orders else "market")
    if fee is None:
        return None
    spread = value * (venue.spread_estimate_pct or ZERO) / 100
    return cost_up(fee + spread)


def _num(v: Decimal | None) -> str | None:
    return None if v is None else str(money(v) if abs(v) >= 1 or v == 0 else v.quantize(Decimal("0.0001")))


def summary(db: Session, user: User, record_snapshot: bool = True) -> dict[str, Any]:
    txs = transactions(db, user)
    rp = replay(txs)
    venue = active_venue(db)
    open_pos = [p for p in rp.positions.values() if p.quantity > 0]
    quotes = latest_quotes(db, [p.coingecko_id for p in open_pos if p.coingecko_id])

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
        holdings.append(
            {
                "symbol": p.symbol,
                "coingecko_id": p.coingecko_id,
                "quantity": _fmt_qty(p.quantity),
                "cost_eur": _num(p.cost),
                "avg_cost_eur": _num(p.cost / p.quantity),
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
        (t.cash for t in txs if t.kind == "buy" and not t.from_fund and month_key(t.executed_at) == this_month),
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

    dd = drawdown(db, user, total_value, rp, record_snapshot and total_value is not None)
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
            "value": total_value,
            "regular_month": regular_month,
            "realized_this_month": realized_this_month,
        },
    }


def drawdown(
    db: Session, user: User, value: Decimal | None, rp: Replay, record: bool
) -> dict[str, Any]:
    if rp.invested <= 0:
        return {"pct": 0.0, "index": None, "peak_index": None, "known": True}
    if value is None:
        return {"pct": None, "index": None, "peak_index": None, "known": False}
    index = (value + rp.received) / rp.invested
    today = athens_local(utcnow()).date()
    snaps = db.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.user_id == user.id)).all()
    peak = max([Decimal("1")] + [_d(s.data.get("index", "0")) for s in snaps] + [index])
    if record:
        row = next((s for s in snaps if s.day == today), None)
        payload = {"index": str(index), "value": str(value), "invested": str(rp.invested), "received": str(rp.received)}
        if row is None:
            db.add(PortfolioSnapshot(user_id=user.id, day=today, data=payload))
        else:
            best = max(_d(row.data.get("index", "0")), index)
            row.data = {**payload, "index": str(best)}  # keep today's best reading for the peak
            row.updated_at = utcnow()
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
                str(t.price_eur),
                str(t.fee_eur),
                str(money(t.cash)),
                t.venue_key or "",
                "yes" if t.from_fund else "",
                str(money(r.pnl)) if r else "",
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
        "price_eur": str(t.price_eur),
        "fee_eur": str(t.fee_eur),
        "total_eur": str(money(t.cash)),
        "note": t.note,
        "from_fund": t.from_fund,
    }
