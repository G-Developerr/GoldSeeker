# ruff: noqa: E501
"""Scenario simulation: what an amount becomes if the price moves, after the venue's fees.

These are "if the price moves X%" calculations, NOT predictions: no probability is attached.
Fees: buy fee on the amount, sell fee on the exit value, spread estimate on the amount; all
rounded up. Leaving at the stop pays the market (taker) fee. Unknown venue fees -> no numbers at all.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_UP, Decimal
from typing import Any

from app.core.format import eur
from app.models import Venue
from app.services.venues import side_fee

DEFAULT_AMOUNTS = (50, 100, 250, 500, 1000)
DEFAULT_MOVES = (-50, -20, -10, -5, 5, 10, 20, 50)
CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("100000")
AT_STOP, AT_TARGET = "Στο επίπεδο ακύρωσης (stop)", "Στην αντίσταση (στόχος έρευνας)"


def _up(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_UP)


def _row(v: Venue, amount: Decimal, move_pct: Decimal, order: str, label: str, exit_order: str | None = None) -> dict[str, Any] | None:
    buy_fee = side_fee(v, amount, order)
    if buy_fee is None:
        return None
    buy_fee = _up(buy_fee)
    spread = _up(amount * (v.spread_estimate_pct or Decimal("0")) / 100)
    coins_value = amount - buy_fee
    exit_value = max(Decimal("0"), coins_value * (1 + move_pct / 100)).quantize(CENT)
    sell_fee = side_fee(v, exit_value, exit_order or order) if exit_value > 0 else Decimal("0")
    if sell_fee is None:
        return None
    sell_fee = min(_up(sell_fee), exit_value)
    net = max(exit_value - sell_fee - spread, Decimal("0")) - amount  # you cannot lose more than you put in
    return {
        "label": label,
        "move_pct": float(move_pct),
        "exit_value_eur": str(exit_value),
        "fees_eur": str(buy_fee + sell_fee + spread),
        "net_eur": str(net),
        "net_pct": float(round(net / amount * 100, 2)),
    }


def _breakeven(v: Venue, amount: Decimal, order: str) -> float | None:
    """Smallest price rise (in steps of 0.01%) after which nothing is lost, sell fee on the higher value included."""
    coins_value = amount - _up(side_fee(v, amount, order) or Decimal("0"))
    if coins_value <= 0:
        return None
    need = amount + _up(amount * (v.spread_estimate_pct or Decimal("0")) / 100)
    exit_value = need
    for _ in range(50):  # the fee depends on the exit value: repeat until it settles
        nxt = need + _up(side_fee(v, exit_value, order) or Decimal("0"))
        if nxt <= exit_value:
            break
        exit_value = nxt
    pct = (exit_value / coins_value - 1) * 100
    return float(max(Decimal("0"), pct).quantize(CENT, rounding=ROUND_UP))


def simulate(
    v: Venue,
    amount: Decimal,
    *,
    entry: float | None = None,
    stop: float | None = None,
    target: float | None = None,
    max_loss_eur: Decimal | None = None,
    moves: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Results after fees. `moves` replaces the default price moves and the stop / target rows."""
    if amount <= 0 or amount > MAX_AMOUNT:
        raise ValueError(f"Το ποσό πρέπει να είναι από 0,01 € έως {eur(MAX_AMOUNT)}")
    order = "limit" if v.supports_limit_orders else "market"
    rows: list[dict[str, Any]] = []
    specials: list[tuple[str, Decimal]] = []
    if moves is None and entry and stop and 0 < stop < entry:
        specials.append((AT_STOP, (Decimal(str(stop)) / Decimal(str(entry)) - 1) * 100))
    if moves is None and entry and target and target > entry:
        specials.append((AT_TARGET, (Decimal(str(target)) / Decimal(str(entry)) - 1) * 100))
    for label, mv in specials:
        r = _row(v, amount, mv.quantize(Decimal("0.01")), order, label, "market" if label == AT_STOP else None)
        if r is None:
            return _unknown(v, amount)
        rows.append(r)
    for mv in DEFAULT_MOVES if moves is None else moves:
        step = Decimal(str(round(mv, 2)))
        r = _row(v, amount, step, order, f"{step.normalize():+f}%".replace(".", ","))
        if r is None:
            return _unknown(v, amount)
        rows.append(r)
    zero = _row(v, amount, Decimal("0"), order, "0%")
    assert zero is not None
    cost = -Decimal(zero["net_eur"])  # what a round trip costs with no price change
    breakeven = _breakeven(v, amount, order)
    if max_loss_eur is not None:
        for r in rows:
            r["exceeds_limit"] = Decimal(r["net_eur"]) < -max_loss_eur
    return {
        "known": True,
        "venue_key": v.key,
        "venue_name": v.name,
        "order_type": order,
        "amount_eur": str(amount),
        "round_trip_cost_eur": str(cost),
        "breakeven_move_pct": breakeven,
        "spread_included": v.spread_estimate_pct is not None,
        "rows": rows,
        "max_loss_eur": str(max_loss_eur) if max_loss_eur is not None else None,
        "note": "Υπολογισμοί «αν η τιμή κινηθεί Χ%», όχι προβλέψεις. Δεν δίνουμε πιθανότητες χωρίς ιστορικά στοιχεία.",
    }


def _unknown(v: Venue, amount: Decimal) -> dict[str, Any]:
    return {
        "known": False,
        "venue_key": v.key,
        "venue_name": v.name,
        "amount_eur": str(amount),
        "rows": [],
        "reason": "Άγνωστες χρεώσεις πλατφόρμας: δεν υπολογίζουμε σενάρια χωρίς αυτές.",
    }
