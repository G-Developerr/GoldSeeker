# ruff: noqa: E501
"""What the owner's real coins did in the last 24 hours, in euro and coin by coin.

The value now, less the value 24 hours ago, less what was bought and plus what was sold in between. So new money
never looks like a gain, and the fee of a purchase counts against the day. The price of 24 hours ago comes from
the change that is shown next to each coin. A coin without a fresh price or without that change is named in
`missing` and left out of the sum: it is never counted as zero in silence.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.services import portfolio

ZERO = Decimal(0)
DAY = timedelta(hours=24)
CENT = Decimal("0.01")

# symbol, coingecko id -> (fresh price or None, change since the start in percent or None)
Quote = Callable[[str, str | None], tuple[float | None, float | None]]


def _before(price: float | None, change: float | None) -> Decimal | None:
    if price is None or change is None or change <= -100:
        return None
    return Decimal(str(price)) / (1 + Decimal(str(change)) / 100)


def of(txs: list[portfolio.Tx], quote: Quote, now: datetime, since: datetime | None = None) -> dict[str, Any] | None:
    """None when there was nothing in the portfolio during these 24 hours. `since`: another moment to count
    from; the change that `quote` gives is then the change since that moment."""
    since = since or now - DAY
    old = [t for t in txs if t.executed_at <= since]
    then, end = portfolio.replay(old).positions, portfolio.replay(txs).positions
    rows, missing = [], []
    start_value = total = ZERO
    trades: list[portfolio.Tx] = []
    for symbol, p in end.items():
        q0, q1 = then[symbol].quantity if symbol in then else ZERO, p.quantity
        moved = [t for t in txs if t.symbol == symbol and t.executed_at > since]
        if not moved and not q1:
            continue
        if not moved and p.cost < CENT:
            continue  # what a sale left behind
        price, change = quote(symbol, p.coingecko_id)
        before = _before(price, change)
        if (q1 and price is None) or (q0 and before is None):
            missing.append(symbol)
            continue
        v0, v1 = q0 * (before or ZERO), q1 * Decimal(str(price)) if q1 else ZERO
        cash = sum((t.cash if t.kind == "buy" else -t.cash for t in moved), ZERO)
        eur = v1 - v0 - cash
        start_value, total = start_value + v0, total + eur
        trades += moved
        rows.append({"symbol": symbol, "coingecko_id": p.coingecko_id, "eur": str(portfolio.shown(eur)), "change_pct": change, "traded": bool(moved)})
    if not rows:
        return {"since": since, "eur": None, "pct": None, "coins": [], "missing": missing} if missing else None
    # The money that was at work: what stood there, and the most new money that was in at any moment of the day.
    # A purchase paid by an earlier sale of the same day is not new money.
    new = most = ZERO
    for t in sorted(trades, key=lambda t: (t.executed_at, t.id)):
        new += t.cash if t.kind == "buy" else -t.cash
        most = max(most, new)
    at_work = start_value + most
    rows.sort(key=lambda r: -abs(Decimal(r["eur"])))
    return {
        "since": since, "eur": str(portfolio.shown(total)), "pct": float(round(total / at_work * 100, 2)) if at_work > 0 else None,
        "coins": rows, "missing": missing,
    }  # fmt: skip
