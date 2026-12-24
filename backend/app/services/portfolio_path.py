# ruff: noqa: E501
"""The course of the owner's real portfolio, day by day, and what each coin brought in a stretch of time.

Two lines: what everything is worth (the coins at that day's closing price, and what sales brought that was
not used again), and the money the owner had put in until then. Their distance is the result; new money moves
both lines by the same amount, so it never looks like a gain.

Prices are Binance's daily closes in euro (`benchmark.Prices`); the last point uses the price that the rest of
the app shows now. A coin without a past price leaves its days unknown, unless the app itself wrote down what
the portfolio was worth on that day. Nothing is stored and nothing is filled in by guessing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import User
from app.services import benchmark, paper
from app.services import portfolio as port

ZERO = Decimal(0)
CENT = Decimal("0.01")
STRETCHES = (("7", 7), ("30", 30), ("90", 90), ("365", 365))
FULL = 370  # the last days that are drawn one by one; older ones are thinned out


@dataclass
class Path:
    now: datetime
    days: list[date]
    txs: list[port.Tx]
    worth: list[dict[str, Decimal | None]]  # per day: what each held coin was worth (None: price not known)
    pool: list[Decimal]  # per day: what sales brought that was not used again
    put_in: list[Decimal]  # per day: the owner's own money until then
    total: list[Decimal | None]  # per day: all coins together
    coin: dict[int, str] = field(default_factory=dict)  # transaction -> key of its coin
    ids: dict[str, str | None] = field(default_factory=dict)  # key -> CoinGecko id
    names: dict[str, str] = field(default_factory=dict)  # key -> symbol
    unknown: list[str] = field(default_factory=list)  # coins without past prices

    def gain(self, i: int) -> Decimal | None:
        t = self.total[i]
        return None if t is None else t + self.pool[i] - self.put_in[i]


def _day(t: port.Tx) -> date:
    return t.executed_at.astimezone(UTC).date()


def _coins(txs: list[port.Tx]) -> tuple[dict[int, str], dict[str, str | None], dict[str, str]]:
    """Which coin each movement is about. Two coins may have carried the same ticker one after the other
    (`portfolio.check_same_coin`): each keeps its own days and its own prices."""
    coin: dict[int, str] = {}
    ids: dict[str, str | None] = {}
    names: dict[str, str] = {}
    for sym in {t.symbol for t in txs}:
        rows = [t for t in txs if t.symbol == sym]
        known = {t.coingecko_id for t in rows if t.coingecko_id}
        runs: list[tuple[str | None, list[int]]] = []  # from nothing held to nothing held
        held = ZERO
        for t in rows:
            if held <= port.QTY_EPS or not runs:
                runs.append((t.coingecko_id, []))
            elif runs[-1][0] is None:
                runs[-1] = (t.coingecko_id, runs[-1][1])
            runs[-1][1].append(t.id)
            held += t.quantity if t.kind == "buy" else -min(t.quantity, held)
        for cid, members in runs:
            cid = cid or (next(iter(known)) if len(known) == 1 else None)
            key = cid or f"?{sym}"
            ids[key], names[key] = cid, sym
            coin.update(dict.fromkeys(members, key))
    return coin, ids, names


def _stored(db: Session, user: User, txs: list[port.Tx]) -> dict[date, Decimal]:
    """What the app wrote down on each day, when nothing was bought or sold after it was written."""
    out = {}
    for s in port._readings(db, user):  # noqa: SLF001 - the same readings as the fall from the top
        if "pending" in s.data or "value" not in s.data:
            continue
        if any(_day(t) == s.day and t.executed_at > s.updated_at for t in txs):
            continue
        out[s.day] = Decimal(str(s.data["value"]))
    return out


def build(db: Session, user: User, src: paper.PriceSource, now: datetime | None = None) -> Path | None:
    """None when nothing was ever bought."""
    now = now or utcnow()
    txs = sorted((t for t in port.transactions(db, user) if t.executed_at <= now), key=lambda t: (t.executed_at, t.kind == "buy"))
    if not txs:
        return None
    first, last = _day(txs[0]), now.astimezone(UTC).date()
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    coin, ids, names = _coins(txs)
    pairs = benchmark._pairs(db, {i for i in ids.values() if i})  # noqa: SLF001
    prices, stored = benchmark.Prices(src, first, now), _stored(db, user, txs)
    quotes = port.latest_quotes(db, [i for i in ids.values() if i])
    p = Path(now, days, txs, [], [], [], [], coin, ids, names, sorted({names[k] for k, i in ids.items() if (i or "") not in pairs}))
    held: dict[str, Decimal] = {}
    cost: dict[str, Decimal] = {}  # by average cost: only to tell what a sale left behind from a coin without a price
    pool = put_in = ZERO
    n = 0
    for day in days:
        while n < len(txs) and _day(txs[n]) <= day:
            t = txs[n]
            n += 1
            key = coin[t.id]
            had = held.get(key, ZERO)
            if t.kind == "sell":
                left = max(ZERO, had - t.quantity)
                cost[key] = cost.get(key, ZERO) * (left / had) if had > 0 else ZERO
                held[key] = left
                pool += t.cash
                continue
            held[key], cost[key] = had + t.quantity, cost.get(key, ZERO) + t.cash
            put_in += max(ZERO, t.cash - pool)
            pool = max(ZERO, pool - t.cash)
        worth: dict[str, Decimal | None] = {}
        for key, qty in held.items():
            if qty <= port.QTY_EPS:
                continue
            cid = ids[key] or ""
            q = quotes.get(cid) if day == last else None
            price = Decimal(str(q.price_eur)) if q and not q.stale else prices.eur(pairs[cid], day) if cid in pairs else None
            if price is None and cost[key] < CENT:
                continue  # dust of a coin that nobody prices: under a cent when it was bought
            worth[key] = None if price is None else port.money(qty * price)
        known = [v for v in worth.values() if v is not None]
        p.worth.append(worth)
        p.pool.append(pool)
        p.put_in.append(put_in)
        p.total.append(sum(known, ZERO) if len(known) == len(worth) else stored.get(day))
    return p


def between(p: Path, since: date | None, until: date | None = None) -> dict[str, Any]:
    """What happened from the close of `since` to the close of `until` (now, when it is not given).
    `since` None, or before the first purchase: from the beginning."""
    end = len(p.days) - 1 if until is None else min(len(p.days) - 1, (until - p.days[0]).days)
    start = None if since is None or since < p.days[0] else (since - p.days[0]).days
    out: dict[str, Any] = {"since": (p.days[0] if start is None else p.days[start]).isoformat(), "from_start": start is None,
                           "days": end - start if start is not None else end, "eur": None, "pct": None, "new_money_eur": "0.00", "coins": [], "missing": []}  # fmt: skip
    if end < 0 or (start is not None and start >= end):
        return out
    at0: dict[str, Decimal | None] = p.worth[start] if start is not None else {}
    at1 = p.worth[end]
    moves = [t for t in p.txs if (start is None or _day(t) > p.days[start]) and _day(t) <= p.days[end]]
    for key in sorted({*at0, *at1, *(p.coin[t.id] for t in moves)}):
        v0, v1 = at0.get(key, ZERO), at1.get(key, ZERO)
        if v0 is None or v1 is None:
            out["missing"].append(p.names[key])
            continue
        cash = sum((t.cash if t.kind == "buy" else -t.cash for t in moves if p.coin[t.id] == key), ZERO)
        eur = v1 - v0 - cash
        if abs(eur) < CENT and max(v0, v1) < CENT:
            continue  # what a sale left behind
        out["coins"].append({"symbol": p.names[key], "coingecko_id": p.ids[key], "eur": str(port.shown(eur)), "value_eur": str(port.money(v1))})
    out["coins"].sort(key=lambda c: -abs(Decimal(c["eur"])))
    out["new_money_eur"] = str(port.shown(p.put_in[end] - (p.put_in[start] if start is not None else ZERO)))
    g0, g1 = (p.gain(start) if start is not None else ZERO), p.gain(end)
    base = p.total[start] if start is not None else ZERO
    if g0 is None or g1 is None or base is None:
        return out
    # The money that was at work: what stood there, and the most new money that was in at any moment.
    new = most = ZERO
    for t in moves:
        new += t.cash if t.kind == "buy" else -t.cash
        most = max(most, new)
    out["eur"] = str(port.shown(g1 - g0))
    out["pct"] = float(round((g1 - g0) / (base + most) * 100, 2)) if base + most > 0 else None
    return out


def view(db: Session, user: User, src: paper.PriceSource, now: datetime | None = None) -> dict[str, Any] | None:
    p = build(db, user, src, now)
    if p is None:
        return None
    rows = []
    for i, day in enumerate(p.days):
        t, g = p.total[i], p.gain(i)
        rows.append({"day": day.isoformat(), "have": None if t is None else float(port.money(t + p.pool[i])), "put_in": float(port.money(p.put_in[i])),
                     "gain": None if g is None else float(port.shown(g))})  # fmt: skip
    last = p.days[-1]
    stretches = [{"key": k, **between(p, last - timedelta(days=n))} for k, n in STRETCHES if last - timedelta(days=n) > p.days[0]]
    return {
        "since": p.days[0].isoformat(), "days": len(p.days) - 1, "known": any(r["have"] is not None for r in rows),
        "points": [*(benchmark._thin(rows[:-FULL]) if len(rows) > FULL else []), *rows[-FULL:]],  # noqa: SLF001
        "from_sales_eur": str(port.money(p.pool[-1])), "no_history": p.unknown, "gaps": sum(r["have"] is None for r in rows),
        "stretches": [*stretches, {"key": "all", **between(p, None)}],
    }  # fmt: skip
