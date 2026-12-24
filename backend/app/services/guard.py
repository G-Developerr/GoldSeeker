# ruff: noqa: E501
"""Φύλακας: what protects the coins the owner really bought, worked out by itself.

- For each bought coin the trailing stop of the app's own rule (services/rule.py): it starts where the research
  had put the invalidation level on the day of the purchase, or 3 x ATR under the price when there was none, and only
  moves up. The app never sells: it says when the price is under it.
- What would be left if every stop was hit together, next to the month's loss limit.
- What a fall of Bitcoin would do to all of them together, next to the drawdown at which buying freezes.
- A pause after three losing sales in a row.

Everything here can only make the owner more careful: nothing raises a limit or proposes a purchase. The stops are
kept in memory and worked out again from daily candles, so days with the app closed are not missed. Amounts stay
on this computer: the messages have words and percentages only.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import User
from app.providers.base import ProviderError, ProviderUnavailable
from app.providers.binance import Candle
from app.services import correlation, history, journal, live_prices, portfolio, rule, sizing
from app.services import indicators as ind
from app.services.filters import is_stable

EVERY = timedelta(hours=1)
FRESH_FOR = timedelta(hours=26)  # the stop moves once a day: an answer of yesterday still stands
NEWS_FOR = timedelta(days=2)  # a stop that broke before that is told on the page, not as a message, and may start again
NEAR = 3.0  # percent above the stop
FALLS = (10, 20, 30, 50)  # percent, Bitcoin
MIN_BETA = 1.0  # in a crash the calm ones fall too
UNKNOWN_BETA = 2.0
MOST_FALL = 0.95
LOSSES_IN_A_ROW = 3
PAUSE = timedelta(days=2)
FEE_SHARE = Decimal("0.01")  # a sale this small next to another trade of the same moment is its fee
MOST_DAYS = 180  # drawn on the page
ZERO = Decimal("0")


@dataclass(frozen=True)
class Stop:
    """One open position. Prices in euro."""

    coingecko_id: str
    symbol: str
    since: datetime
    entry_eur: float
    first_eur: float
    start: str  # research | atr: where the first stop came from
    stop_eur: float  # where it stands, or stood when it broke
    raised_at: datetime | None  # the last time it moved up
    broken_at: datetime | None
    at: datetime
    path: tuple[tuple[str, float, float], ...] = ()  # (day, close, stop of that day) since `leg`
    leg: datetime | None = None  # when this stop began, if an earlier one broke and the coin was kept


_lock = threading.Lock()
_kept: dict[tuple[int, str], Stop] = {}
_tried: set[tuple[int, str, datetime]] = set()  # purchases whose candles have been asked for


def reset() -> None:
    with _lock:
        _kept.clear()
        _tried.clear()


def stops(db: Session, user: User, now: datetime) -> dict[str, Stop]:
    """The stop of each position that is open now, by coin. One worked out for an earlier purchase does not count."""
    out = {}
    for o in opened(portfolio.transactions(db, user)):
        with _lock:
            s = _kept.get((user.id, o.coingecko_id))
        if s and s.since == o.at and timedelta(0) <= now - s.at < FRESH_FOR:
            out[o.coingecko_id] = s
    return out


def waiting(db: Session, user: User) -> bool:
    """Was something bought that nobody has looked at yet?"""
    mine = {(user.id, o.coingecko_id, o.at) for o in opened(portfolio.transactions(db, user))}
    with _lock:
        return bool(mine - _tried)


# ---------------------------------------------------------------- the stop


@dataclass(frozen=True)
class Opened:
    coingecko_id: str
    symbol: str
    at: datetime
    price_eur: float


def opened(txs: Iterable[portfolio.Tx]) -> list[Opened]:
    """When each position that is open now began: the first purchase after the coin was last sold out.
    What a sale leaves behind (under a cent) counts as sold out. Stablecoins need no stop."""
    txs = sorted(txs, key=lambda t: (t.executed_at, t.id))
    begun: dict[str, portfolio.Tx] = {}
    left: dict[str, Decimal] = {}
    cost: dict[str, Decimal] = {}

    def nothing(symbol: str, price: Decimal) -> bool:
        q = left.get(symbol, ZERO)
        return q <= portfolio.QTY_EPS or (cost[symbol] < portfolio.CENT and q * price < portfolio.CENT)

    last: dict[str, Decimal] = {}
    for t in txs:
        q = left.get(t.symbol, ZERO)
        if t.kind == "buy":
            if nothing(t.symbol, t.price_eur):
                begun[t.symbol] = t
            left[t.symbol], cost[t.symbol] = q + t.quantity, cost.get(t.symbol, ZERO) + t.cash
        elif q > 0:
            left[t.symbol] = max(ZERO, q - t.quantity)
            cost[t.symbol] *= left[t.symbol] / q
        last[t.symbol] = t.price_eur
    ids = {t.symbol: t.coingecko_id for t in txs if t.coingecko_id}
    return [
        Opened(ids[s], s, t.executed_at, float(t.price_eur))
        for s, t in begun.items() if not nothing(s, last[s]) and s in ids and t.price_eur > 0 and not is_stable(s)
    ]  # fmt: skip


def in_euro(candles: list[Candle], pair: str, fx: list[Candle]) -> list[Candle]:
    """Daily candles in euro, each day at its own exchange rate. Days without a rate are left out."""
    quote = history.quote_of(pair)
    if quote == "EUR":
        return candles
    if quote not in history.USD_QUOTES:
        return []
    rate = {c.open_time: 1 / c.close for c in fx if c.close}
    return [replace(c, open=c.open * r, high=c.high * r, low=c.low * r, close=c.close * r) for c in candles if (r := rate.get(c.open_time))]


def follow(o: Opened, daily: list[Candle], planned: float | None, now: datetime) -> Stop | None:
    """The stop of a purchase as it stands. One that broke while the coin was kept starts again once the price has
    closed above it, two days later or more: without this a coin held for a year would have nothing under it."""
    s = _leg(o, daily, planned, now)
    while s is not None and s.broken_at is not None:
        since, level = s.broken_at + NEWS_FOR, s.stop_eur
        again = next((c for c in daily if c.open_time >= since and c.open_time + timedelta(days=1) <= now and c.close > level), None)
        if again is None:
            break
        at = again.open_time + timedelta(days=1)
        new = _leg(Opened(o.coingecko_id, o.symbol, at, again.close), daily, None, now, floor=level)
        if new is None:
            break
        s = replace(new, since=o.at, entry_eur=o.price_eur, start="again", leg=at)
    return s


def _leg(o: Opened, daily: list[Candle], planned: float | None, now: datetime, floor: float = 0) -> Stop | None:
    """`daily`: euro candles from two months before the purchase to today, today's unfinished one last.
    `planned`: the invalidation level the research gave when it was bought. None when there is too little history.
    `floor`: the level that broke before; a stop that starts again never stands lower than it."""
    done = [c for c in daily if c.open_time + timedelta(days=1) <= now]
    before = [c for c in done if c.open_time + timedelta(days=1) <= o.at]
    atrs = ind.atr([c.high for c in before], [c.low for c in before], [c.close for c in before])
    atr = atrs[-1] if atrs else None
    if planned is not None and 0 < planned < o.price_eur:
        first, start = planned, "research"
    elif atr and o.price_eur > rule.TRAIL_ATR * atr:
        first, start = o.price_eur - rule.TRAIL_ATR * atr, "atr"
    else:
        return None
    first = max(first, floor)
    steps = rule.trail_schedule(done, o.at, o.price_eur, first)
    broken: datetime | None = None
    stop, i, raised = first, 0, None
    path: list[tuple[str, float, float]] = []
    for c in daily:
        if c.open_time < o.at:
            continue  # the low of the day of the purchase may be older than the purchase
        while i < len(steps) and steps[i][0] <= c.open_time:
            if steps[i][1] > stop:
                stop, raised = steps[i][1], steps[i][0]
            i += 1
        path.append((c.open_time.date().isoformat(), c.close, stop))
        if c.low <= stop:
            broken = c.open_time
            break
    if broken is None:
        for at, level in steps[i:]:
            if level > stop:
                stop, raised = level, at
    return Stop(o.coingecko_id, o.symbol, o.at, o.price_eur, first, start, stop, raised, broken, now, tuple(path[-MOST_DAYS:]))


def refresh(db: Session, users: Iterable[User], src: Any, now: datetime | None = None) -> int:
    """Reads the candles of what was bought. A coin that does not answer keeps its last stop."""
    now = now or utcnow()
    mine = [(u.id, o) for u in users for o in opened(portfolio.transactions(db, u))]
    with _lock:
        for gone in set(_kept) - {(u, o.coingecko_id) for u, o in mine}:
            _kept.pop(gone)
    if not mine:
        return 0
    with _lock:
        _tried.clear()
        _tried.update((u, o.coingecko_id, o.at) for u, o in mine)
    first = min(o.at for _, o in mine) - timedelta(days=60)
    begin = history.ceil_to(first, "1d")
    fx = src.candles(history.EURUSDT, "1d", begin, now)
    found = 0
    failed: ProviderError | None = None
    for user_id, o in mine:
        pair = live_prices.pair_of(db, o.coingecko_id)
        if pair is None:
            continue
        try:
            raw = src.candles(pair[0], "1d", history.ceil_to(o.at - timedelta(days=60), "1d"), now)
        except ProviderError as e:
            failed = e
            continue
        if not raw or (not fx and history.quote_of(pair[0]) != "EUR"):
            failed = ProviderUnavailable("Η Binance δεν έδωσε ημερήσιες τιμές")  # its wrapper hides why
            continue
        daily = sorted(in_euro(raw, pair[0], fx), key=lambda c: c.open_time)
        a = journal._assessment(db, o.coingecko_id, o.at)  # noqa: SLF001
        got = follow(o, daily, (a.technical or {}).get("invalidation_eur") if a else None, now) if daily else None
        if got is not None:
            with _lock:
                _kept[(user_id, o.coingecko_id)] = got
            found += 1
    if failed and not found:
        raise failed
    return found


@dataclass(frozen=True)
class News:
    key: str
    symbol: str
    coingecko_id: str
    code: str  # broken | safe
    text: str


def news(db: Session, user: User, now: datetime | None = None) -> list[News]:
    """What the owner should hear about now. The keys belong to the purchase: each is told once."""
    now = now or utcnow()
    out = []
    mine = stops(db, user, now)
    for h in portfolio.summary(db, user, record_snapshot=False)["holdings"]:
        s = mine.get(h["coingecko_id"] or "")
        if s is None:
            continue
        key = f"{s.coingecko_id}:{s.leg or s.since:%Y%m%d%H%M}"
        price = h["price_eur"] if not h["price_stale"] else None
        under = s.broken_at is None and price is not None and price <= s.stop_eur
        if under or (s.broken_at is not None and now - s.broken_at < NEWS_FOR):
            out.append(News(f"guard:broken:{key}", s.symbol, s.coingecko_id, "broken", "έπεσε κάτω από το κινούμενο stop"))
        elif s.broken_at is None and _locked(h, s, portfolio.active_venue(db)):
            out.append(News(f"guard:safe:{key}", s.symbol, s.coingecko_id, "safe", "το stop πέρασε πάνω από όσα πλήρωσες"))
    return out


def net_of(quantity: Decimal, stop: float, venue: Any) -> Decimal | None:
    """What selling at the stop (or at any price) would bring, costs taken off. None = the venue's costs are not known."""
    gross = portfolio.money(quantity * Decimal(str(stop)))
    fee = portfolio._sell_fee(venue, gross, "market")  # noqa: SLF001 - a stop sells at the market
    return None if fee is None else gross - fee


def _locked(h: dict[str, Any], s: Stop, venue: Any) -> bool:
    left = net_of(Decimal(h["quantity"].replace(",", "")), s.stop_eur, venue)
    return left is not None and left > Decimal(h["cost_eur"])


# ---------------------------------------------------------------- all of them together


def beta(coin: dict[date, float] | None, btc: dict[date, float] | None) -> float | None:
    """How far the coin usually goes when Bitcoin moves 1 %, from the last 90 common days."""
    if not coin or not btc:
        return None
    days = sorted(set(coin) & set(btc))[-correlation.VOL_DAYS :]
    if len(days) < correlation.MIN_OVERLAP:
        return None
    x, y = [btc[d] for d in days], [coin[d] for d in days]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    var = sum((a - mx) ** 2 for a in x)
    return sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True)) / var if var else None


def _fallen(value: float, b: float, fall: float) -> float:
    return value * min(MOST_FALL, b * fall)


def _payments(rp: portfolio.Replay, txs: Iterable[portfolio.Tx]) -> set[int]:
    """Sales that only paid for something: a stablecoin spent, or the fee of another trade taken in a coin."""
    at: dict[datetime, list[portfolio.Tx]] = {}
    for t in txs:
        at.setdefault(t.executed_at, []).append(t)
    out = set()
    for r in rp.realized:
        most = max((t.gross for t in at.get(r.at, []) if t.id != r.tx_id and t.symbol != r.symbol), default=ZERO)
        if is_stable(r.symbol) or (most and r.proceeds <= most * FEE_SHARE):
            out.add(r.tx_id)
    return out


def streak(rp: portfolio.Replay, txs: Iterable[portfolio.Tx] = ()) -> tuple[int, datetime | None]:
    """Losing sales in a row up to the last one, and when that was. Sales of one coin on one day count once."""
    paid = _payments(rp, txs)
    days: dict[tuple[str, date], tuple[datetime, Decimal]] = {}
    for r in rp.realized:
        if r.tx_id in paid:
            continue
        k = (r.symbol, r.at.astimezone(UTC).date())
        days[k] = (r.at, days.get(k, (r.at, ZERO))[1] + r.pnl)
    last = sorted(days.values(), reverse=True)
    n = 0
    for _, pnl in last:
        if pnl >= 0:
            break
        n += 1
    return n, last[0][0] if last else None


def pause_until(txs: list[portfolio.Tx], now: datetime) -> datetime | None:
    n, at = streak(portfolio.replay(txs), txs)
    return at + PAUSE if at and n >= LOSSES_IN_A_ROW and now < at + PAUSE else None


def view(db: Session, user: User, now: datetime | None = None) -> dict[str, Any]:
    """The page. Nothing is fetched."""
    now = now or utcnow()
    ctx = sizing.build_context(db, user)
    port, venue = ctx.portfolio, ctx.active_venue
    held = port["_raw"]["positions"]
    prices = {h["symbol"]: h for h in port["holdings"]}
    returns = correlation.histories(db, ["bitcoin", *(p.coingecko_id for p in held if p.coingecko_id)])
    rows, lost, now_after, complete = [], ZERO, ZERO, True
    txs = portfolio.transactions(db, user)
    mine = stops(db, user, now)
    worth: list[tuple[float, float]] = []
    for p in held:
        h = prices[p.symbol]
        price = h["price_eur"] if not h["price_stale"] else None
        stable = is_stable(p.symbol)
        s = mine.get(p.coingecko_id or "")
        b = 0.0 if stable else 1.0 if p.coingecko_id == "bitcoin" else beta(returns.get(p.coingecko_id or ""), returns.get("bitcoin"))
        state = "stable" if stable else "unknown"
        after = None
        if s is not None:
            under = price is not None and price <= s.stop_eur
            state = "broken" if s.broken_at or under else "stale" if price is None else "near" if price <= s.stop_eur * (1 + NEAR / 100) else "ok"
            if state != "broken":
                after = net_of(p.quantity, s.stop_eur, venue)
        # Without a stop that still stands, today's price is the best that is known.
        end = after if after is not None else net_of(p.quantity, price, venue) if price is not None else None
        if end is None:
            complete = False
        else:
            lost += max(ZERO, p.cost - end)
            now_after += end
        if price is None:
            complete = False
        else:
            worth.append((float(p.quantity) * price, 0.0 if stable else max(MIN_BETA, b) if b is not None else UNKNOWN_BETA))
        rows.append({
            "symbol": p.symbol, "coingecko_id": p.coingecko_id, "state": state, "price_eur": h["price_eur"], "price_stale": bool(h["price_stale"]) or h["price_eur"] is None,
            "value_eur": h["value_eur"], "unrealized_pct": h["unrealized_pct"],
            "stop_eur": s.stop_eur if s else None, "first_eur": s.first_eur if s else None, "start": s.start if s else None,
            "since": s.since if s else None, "leg": s.leg if s else None, "raised_at": s.raised_at if s else None, "broken_at": s.broken_at if s else None,
            "room_pct": round((1 - s.stop_eur / price) * 100, 1) if s and price else None,
            "result_at_stop_pct": float(round((after - p.cost) / p.cost * 100, 1)) if after is not None and p.cost else None,
            "path": [{"day": d, "close": c, "stop": x} for d, c, x in s.path] if s else [],
            "locked": after is not None and after > p.cost, "beta": round(b, 2) if b is not None else None,
        })  # fmt: skip
    order = {"broken": 0, "near": 1, "stale": 2, "ok": 3, "unknown": 4, "stable": 5}
    rows.sort(key=lambda r: (order[r["state"]], r["room_pct"] if r["room_pct"] is not None else 999))

    total = sum(v for v, _ in worth)
    known = complete and total > 0
    dd = port["drawdown"]["pct"] if port["drawdown"]["known"] else None
    freeze = float(ctx.summary.limits.drawdown_freeze_pct * 100) if ctx.summary else None
    falls, freezes_at = [], None
    if known:
        for f in FALLS:
            loss = sum(_fallen(v, b, f / 100) for v, b in worth)
            falls.append({"btc_pct": -f, "portfolio_pct": round(-loss / total * 100, 1), "loss_eur": round(loss, 2)})
        if freeze is not None and dd is not None:
            left = 1 - dd / 100
            freezes_at = next((f for f in range(0, 96) if (1 - left * (1 - sum(_fallen(v, b, f / 100) for v, b in worth) / total)) * 100 >= freeze), None)
    room = sizing.monthly_loss_left(ctx) if ctx.summary else None
    n, at = streak(portfolio.replay(txs), txs)
    pause = at + PAUSE if at and n >= LOSSES_IN_A_ROW and now < at + PAUSE else None
    return {
        "coins": rows,
        "at_stops": {"known": complete and bool(held), "loss_eur": str(portfolio.cost_up(lost)) if complete else None, "left_eur": str(portfolio.money(now_after)) if complete else None,
                     "loss_left_eur": str(room) if room is not None else None, "over": room is not None and lost > room},
        "falls": falls, "drawdown_pct": dd, "freeze_pct": freeze, "freezes_at_btc_pct": freezes_at,
        "losses_in_a_row": n, "pause_until": pause, "frozen": sizing.frozen(ctx),
        "checked_at": max((s.at for s in mine.values()), default=None),
        "waiting": waiting(db, user),  # the app has just opened, or something was just bought: not looked at yet
    }  # fmt: skip
