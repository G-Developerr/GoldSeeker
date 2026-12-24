# ruff: noqa: E501
"""Does the research beat the simple alternative: a fixed monthly purchase of Bitcoin and Ethereum?

Two comparisons, computed when asked and never stored:

- Paper account: the same starting money, but a fixed amount goes to BTC/ETH on the same date
  every month until it runs out. What has not been spent stays cash on both sides.
- Real portfolio: the same euros on the same days, but into BTC/ETH and left there. Money from a
  sale that was used again for a later buy is not counted as new money.

Both sides use the same daily closing prices (Binance, converted to euro with EURUSDT), pay the
same venue's fee and half its spread, and are worth what selling everything would bring. An
unknown fee or a missing price makes the comparison unknown: nothing is filled in by guessing.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.locks import paper_lock
from app.models import PaperAccount, User, Venue
from app.services import audit, history, live_prices, paper
from app.services import portfolio as port

ZERO = Decimal("0")
PAIRS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT"}
COIN_IDS = {"bitcoin": "BTCUSDT", "ethereum": "ETHUSDT"}
CARRY = 3  # days: a missing candle may be covered by the last known price, never for longer
MIN_DAYS = 90  # before that the difference is mostly luck
EVEN_PCT = 1.0
MAX_POINTS = 400
DEFAULT_BTC_PCT = 50


class BenchmarkError(ValueError):
    """The comparison cannot be made; the text says why (Greek)."""


# ---------------------------------------------------------------- prices


@dataclass
class Prices:
    """Daily closes in euro. Today's candle is still open: its close is the latest price.
    `exact`: `now` may be hours ago, when that day's candle has moved on: its price then is read
    from the hourly candles."""

    src: paper.PriceSource
    since: date
    now: datetime
    exact: bool = False
    _closes: dict[str, dict[date, float]] = field(default_factory=dict)

    def _load(self, pair: str) -> dict[date, float]:
        if pair not in self._closes:
            start = datetime.combine(self.since - timedelta(days=CARRY), time(), UTC)
            rows = self.src.candles(pair, "1d", start, self.now)
            closes = {c.open_time.date(): c.close for c in rows}
            if self.exact:
                midnight = self.now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
                closes.pop(midnight.date(), None)
                if hours := self.src.candles(pair, "1h", midnight, self.now):
                    closes[midnight.date()] = hours[-1].close
            self._closes[pair] = closes
        return self._closes[pair]

    def _close(self, pair: str, day: date) -> Decimal | None:
        closes = self._load(pair)
        v = next((closes[d] for i in range(CARRY + 1) if (d := day - timedelta(days=i)) in closes), None)
        return Decimal(str(v)) if v else None

    def eur(self, pair: str, day: date) -> Decimal | None:
        price, quote = self._close(pair, day), history.quote_of(pair)
        if price is None or quote == "EUR":
            return price
        rate = self._close(history.EURUSDT, day) if quote in history.USD_QUOTES else None
        return price / rate if rate else None


# ---------------------------------------------------------------- the simple alternative


@dataclass
class Simple:
    """Buys BTC and ETH and never sells."""

    venue: Venue | None
    btc_pct: int
    units: dict[str, Decimal] = field(default_factory=dict)
    fees: Decimal = ZERO
    spent: Decimal = ZERO
    purchases: int = 0
    waiting: dict[str, Decimal] = field(default_factory=dict)  # too little to buy with: stays in cash until the next purchase

    def buy(self, amount: Decimal, prices: Prices, day: date, *, regular: bool = False) -> None:
        """Spend `amount`, fees included. `regular`: the full monthly amount, which must be enough by itself."""
        for sym, share in (("BTC", self.btc_pct), ("ETH", 100 - self.btc_pct)):
            part = amount * share / 100 + self.waiting.get(sym, ZERO)
            if part <= 0:
                continue
            price = prices.eur(PAIRS[sym], day)
            if price is None:
                raise BenchmarkError(f"Δεν υπάρχει τιμή του {sym} για τις {day:%d/%m/%Y} αυτή τη στιγμή (Binance).")
            fee = _fee(self.venue, part)
            if fee >= part and not regular:
                self.waiting[sym] = part
                continue
            if fee >= part:
                raise BenchmarkError("Το μηνιαίο ποσό είναι τόσο μικρό που το τρώει η χρέωση της πλατφόρμας.")
            fill = price * (1 + paper._half_spread(self.venue))  # noqa: SLF001 - the paper account's own costs
            self.units[sym] = self.units.get(sym, ZERO) + (part - fee) / fill
            self.fees += fee
            self.waiting[sym] = ZERO
        self.spent += amount
        self.purchases += 1

    def value(self, prices: Prices, day: date) -> Decimal | None:
        coins = _worth({PAIRS[s]: q for s, q in self.units.items()}, self.venue, prices, day)
        return None if coins is None else coins + self.cash

    @property
    def cash(self) -> Decimal:
        return sum(self.waiting.values(), ZERO)


def _fee(venue: Venue | None, amount: Decimal) -> Decimal:
    try:
        return paper._fee(venue, amount)  # noqa: SLF001
    except paper.PaperError as e:
        raise BenchmarkError(str(e)) from e


def _worth(held: dict[str, Decimal], venue: Venue | None, prices: Prices, day: date) -> Decimal | None:
    """What selling these quantities (per pair) on `day` would bring."""
    total = ZERO
    for pair, qty in held.items():
        if qty <= 0:
            continue
        price = prices.eur(pair, day)
        net = paper._after_costs(venue, qty * price) if price is not None else None  # noqa: SLF001
        if net is None:
            return None
        total += net
    return total


def monthly_dates(first: date, last: date) -> list[date]:
    """The same day of every month (the last day when a month is shorter)."""
    out, y, m = [], first.year, first.month
    while True:
        d = date(y, m, min(first.day, calendar.monthrange(y, m)[1]))
        if d > last:
            return out
        out.append(d)
        y, m = y + (m == 12), m % 12 + 1


# ---------------------------------------------------------------- what was really done


def _held_by_day(events: list[tuple[datetime, str, str, Decimal]], days: list[date]) -> list[dict[str, Decimal]]:
    """Quantity per pair at the end of each day. events: (when, kind, pair, quantity), oldest first."""
    out: list[dict[str, Decimal]] = []
    held: dict[str, Decimal] = {}
    i = 0
    for day in days:
        while i < len(events) and events[i][0].astimezone(UTC).date() <= day:
            _, kind, pair, qty = events[i]
            held[pair] = held.get(pair, ZERO) + (qty if kind == "buy" else -qty)
            i += 1
        out.append({p: q for p, q in held.items() if q > port.QTY_EPS})
    return out


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _drawdown(values: list[Decimal | None], start: Decimal) -> float | None:
    peak, worst, seen = start, ZERO, False
    for v in values:
        if v is None:
            continue
        seen, peak = True, max(peak, v)
        worst = max(worst, (1 - v / peak) * 100 if peak > 0 else ZERO)
    return round(float(worst), 2) if seen else None


def _pct(v: Decimal, base: Decimal) -> float | None:
    return round(float((v / base - 1) * 100), 2) if base > 0 else None


def _side(value: Decimal, put_in: Decimal, fees: Decimal, **more: Any) -> dict[str, Any]:
    return {"value_eur": str(port.money(value)), "profit_eur": str(port.money(value - put_in)),
            "return_pct": _pct(value, put_in), "fees_eur": str(port.money(fees)), **more}


def _thin(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    step = -(-len(rows) // MAX_POINTS)
    return rows if step <= 1 else [r for i, r in enumerate(rows) if i % step == 0 or i == len(rows) - 1]


def _verdict(mine: float, simple: float, diff: Decimal, days: int, acted: bool) -> dict[str, str]:
    amount = eur(abs(diff))
    if not acted:
        return {"code": "idle", "text": "Δεν έχεις κάνει ακόμα καμία εικονική αγορά, οπότε δεν υπάρχει κάτι να συγκριθεί."}
    gap = mine - simple
    if abs(gap) < EVEN_PCT:
        code, text = "even", "Μέχρι στιγμής είναι σχεδόν ισόπαλα"
    elif gap > 0:
        code, text = "ahead", f"Μέχρι στιγμής οι κινήσεις σου είναι μπροστά κατά {amount}"
    else:
        code, text = "behind", f"Μέχρι στιγμής η σταθερή αγορά BTC/ETH είναι μπροστά κατά {amount}"
    if days < MIN_DAYS:
        return {"code": "early", "text": f"{text}. Είναι νωρίς: με λιγότερες από {MIN_DAYS} ημέρες η διαφορά είναι κυρίως τύχη."}
    return {"code": code, "text": f"{text}. Δείχνει τι έγινε, όχι τι θα γίνει."}


def _unknown(reason: str, **more: Any) -> dict[str, Any]:
    return {"known": False, "reason": reason, **more}


# ---------------------------------------------------------------- paper account


def plan_of(acc: PaperAccount) -> dict[str, Any]:
    """The owner's fixed monthly purchase; by default a tenth of the starting money, half BTC half ETH."""
    start = Decimal(str(acc.data["start_eur"]))
    saved = (acc.data or {}).get("dca") or {}
    default = max(Decimal("1"), (start / 10).quantize(Decimal("1") if start >= 100 else Decimal("0.01")))
    return {"monthly_eur": str(saved.get("monthly_eur") or default), "btc_pct": int(saved.get("btc_pct", DEFAULT_BTC_PCT)),
            "chosen": bool(saved)}


def set_plan(db: Session, user: User, monthly: Decimal, btc_pct: int) -> None:
    with paper_lock:
        acc = paper.active_account(db, user)
        if acc is None:
            raise BenchmarkError("Άνοιξε πρώτα εικονικό λογαριασμό")
        if not Decimal("1") <= monthly <= Decimal(str(acc.data["start_eur"])):
            raise BenchmarkError(f"Το μηνιαίο ποσό πρέπει να είναι από 1 € έως το αρχικό σου ποσό ({eur(acc.data['start_eur'])})")
        if not 0 <= btc_pct <= 100:
            raise BenchmarkError("Το μερίδιο του BTC πρέπει να είναι από 0% έως 100%")
        acc.data = {**acc.data, "dca": {"monthly_eur": str(monthly), "btc_pct": btc_pct}}
        audit.record(db, "paper.benchmark_set", user_id=user.id)
        db.commit()


def paper_comparison(db: Session, user: User, src: paper.PriceSource, now: datetime | None = None, exact: bool = False) -> dict[str, Any] | None:
    acc = paper.active_account(db, user)
    if acc is None:
        return None
    now = now or utcnow()
    first, last = acc.created_at.astimezone(UTC).date(), now.astimezone(UTC).date()
    plan, start = plan_of(acc), Decimal(str(acc.data["start_eur"]))
    head = {"since": first.isoformat(), "days": (last - first).days, "plan": plan, "start_eur": str(start)}
    rows = [t for t in paper.trades(db, acc) if t.executed_at <= now]
    venue = paper._venue(db, acc)  # noqa: SLF001
    prices, days = Prices(src, first, now, exact), _days(first, last)
    txs = [(t, paper._tx(t)) for t in rows]  # noqa: SLF001
    held = _held_by_day([(t.executed_at, t.kind, t.pair, x.quantity) for t, x in txs], days)
    try:
        simple, left = Simple(venue, plan["btc_pct"]), start
        due = set(monthly_dates(first, last))
        monthly = Decimal(plan["monthly_eur"])
        mine_v: list[Decimal | None] = []
        simple_v: list[Decimal | None] = []
        exposure: dict[str, list[float]] = defaultdict(list)
        cash, i = start, 0
        for day, h in zip(days, held, strict=True):
            while i < len(txs) and txs[i][1].executed_at.astimezone(UTC).date() <= day:
                x = txs[i][1]
                cash += -x.cash if x.kind == "buy" else x.cash
                i += 1
            if day in due and left >= 1:
                amount = min(monthly, left)
                simple.buy(amount, prices, day, regular=amount == monthly)
                left -= amount
            for name, out, coins, money in (("mine", mine_v, _worth(h, venue, prices, day), cash), ("simple", simple_v, simple.value(prices, day), left)):
                out.append(None if coins is None else coins + money)
                if coins is not None and coins + money > 0:
                    exposure[name].append(float(coins / (coins + money) * 100))
    except BenchmarkError as e:
        return {**head, **_unknown(str(e))}
    a, b = mine_v[-1], simple_v[-1]
    if a is None or b is None:
        return {**head, **_unknown("Κάποια τιμή δεν είναι διαθέσιμη αυτή τη στιγμή (Binance). Δοκίμασε ξανά σε λίγο.")}

    def avg(name: str) -> float | None:
        return round(sum(exposure[name]) / len(exposure[name]), 1) if exposure[name] else None

    mine = _side(a, start, sum((x.fee_eur for _, x in txs), ZERO), max_drawdown_pct=_drawdown(mine_v, start), avg_in_market_pct=avg("mine"), trades=len(txs))
    other = _side(b, start, simple.fees, max_drawdown_pct=_drawdown(simple_v, start), avg_in_market_pct=avg("simple"),
                  purchases=simple.purchases, spent_eur=str(port.money(simple.spent)), cash_eur=str(port.money(left + simple.cash)))
    return {
        **head, "known": True, "reason": None, "venue_name": venue.name if venue else None, "mine": mine, "simple": other,
        "diff_eur": str(port.money(a - b)), "verdict": _verdict(mine["return_pct"] or 0, other["return_pct"] or 0, a - b, head["days"], bool(txs)),
        "curve": _thin([{"day": d.isoformat(), "mine": _pct(x, start) if x is not None else None, "simple": _pct(y, start) if y is not None else None}
                        for d, x, y in zip(days, mine_v, simple_v, strict=True)]),
    }  # fmt: skip


# ---------------------------------------------------------------- real portfolio


def new_money(txs: list[port.Tx]) -> tuple[list[tuple[date, Decimal]], Decimal]:
    """Money the owner added, per buy, and what sales brought that was not used again."""
    added, pool = [], ZERO
    # A sale first when both have the same time: in an exchange it is what pays for the buy.
    for t in sorted(txs, key=lambda t: (t.executed_at, t.kind == "buy")):
        if t.kind == "sell":
            pool += t.cash
            continue
        fresh = max(ZERO, t.cash - pool)
        pool = max(ZERO, pool - t.cash)
        if fresh > 0:
            added.append((t.executed_at.astimezone(UTC).date(), fresh))
    return added, pool


def _pairs(db: Session, ids: set[str]) -> dict[str, str]:
    out = {i: p for i, p in COIN_IDS.items() if i in ids}
    for cg in ids - out.keys():
        if found := live_prices.pair_of(db, cg):
            out[cg] = found[0]
    return out


def portfolio_comparison(db: Session, user: User, src: paper.PriceSource, now: datetime | None = None, exact: bool = False, btc_pct: int | None = None) -> dict[str, Any] | None:
    """What was really bought against the same euros on the same days in BTC and ETH. `btc_pct`: another mix than the owner's plan."""
    now = now or utcnow()
    txs = [t for t in port.transactions(db, user) if t.executed_at <= now]
    if not txs:
        return None
    if btc_pct is None:
        acc = paper.active_account(db, user)
        btc_pct = plan_of(acc)["btc_pct"] if acc else DEFAULT_BTC_PCT
    first, last = txs[0].executed_at.astimezone(UTC).date(), now.astimezone(UTC).date()
    head = {"since": first.isoformat(), "days": (last - first).days, "plan": {"btc_pct": btc_pct}}
    venue = port.active_venue(db)
    pairs = _pairs(db, {t.coingecko_id for t in txs if t.coingecko_id})
    lost = sorted({t.symbol for t in txs if (t.coingecko_id or "") not in pairs})
    if lost:
        return {**head, **_unknown(f"Δεν υπάρχει ιστορικό τιμών (Binance) για: {', '.join(lost)}.")}
    prices, days = Prices(src, first, now, exact), _days(first, last)
    held = _held_by_day([(t.executed_at, t.kind, pairs[t.coingecko_id or ""], t.quantity) for t in txs], days)
    try:
        simple = Simple(venue, btc_pct)
        rows: list[dict[str, Any]] = []
        bought_on = {t.executed_at.astimezone(UTC).date() for t in txs}
        a: Decimal | None = None
        b: Decimal | None = None
        put_in = ZERO
        for day, h in zip(days, held, strict=True):
            if day in bought_on:  # the first day always is
                added, pool = new_money([t for t in txs if t.executed_at.astimezone(UTC).date() <= day])
                fresh = sum((v for d, v in added if d == day), ZERO)
                put_in += fresh
                if fresh > 0:
                    simple.buy(fresh, prices, day)
            coins = _worth(h, venue, prices, day)
            a, b = coins + pool if coins is not None else None, simple.value(prices, day)
            rows.append({"day": day.isoformat(), "mine": _pct(a, put_in) if a is not None else None, "simple": _pct(b, put_in) if b is not None else None})
        if not simple.units:
            raise BenchmarkError("Τα ποσά είναι τόσο μικρά που τα τρώει η χρέωση της πλατφόρμας.")
    except BenchmarkError as e:
        return {**head, **_unknown(str(e))}
    if a is None or b is None:
        return {**head, **_unknown("Κάποια τιμή δεν είναι διαθέσιμη αυτή τη στιγμή (Binance). Δοκίμασε ξανά σε λίγο.")}
    mine = _side(a, put_in, sum((t.fee_eur for t in txs), ZERO), trades=len(txs))
    other = _side(b, put_in, simple.fees, purchases=simple.purchases)
    return {
        **head, "known": True, "reason": None, "venue_name": venue.name if venue else None, "put_in_eur": str(port.money(put_in)),
        "mine": mine, "simple": other, "diff_eur": str(port.money(a - b)),
        "verdict": _verdict(mine["return_pct"] or 0, other["return_pct"] or 0, a - b, head["days"], True), "curve": _thin(rows),
    }  # fmt: skip


def both(db: Session, user: User, src: paper.PriceSource, now: datetime | None = None) -> dict[str, Any]:
    return {"paper": paper_comparison(db, user, src, now), "portfolio": portfolio_comparison(db, user, src, now)}
