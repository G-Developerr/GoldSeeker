# ruff: noqa: E501
"""Phase 6: paper trading. Virtual euros, real prices, real fees.

The plan's first two months are paper only: this is where the owner rehearses. A buy or sell
fills at the live Binance price of the coin's research pair (converted to euro with EURUSDT),
worsened by half the venue's spread estimate, and pays the venue's own fee (taker: an immediate
fill is a market order). Unknown fees refuse
the trade: a rehearsal with invented costs would teach the wrong lesson.

Stops and targets set by the owner close the virtual position automatically (checked every few
minutes from hourly candles and the live price; a gap fills at the candle's open, and a candle
that touches both counts as the stop). This happens in paper only: real money is never touched.

"Follow the app's rule" (services/rule.py) needs a first stop and then manages the position like the
backtest: the stop trails 3 x ATR under the highest high (it only rises, after each daily close) and
the position closes at the open after Bitcoin closes below its EMA200. The schedule is rebuilt from
the daily candles at every check, so days with the app closed are not missed.

Amounts are stored encrypted like the real portfolio and never logged or sent to an AI.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.timeutil import athens_local
from app.models import (
    AssetAssessment,
    PaperAccount,
    PaperSnapshot,
    PaperTrade,
    SignalLedgerEntry,
    User,
    Venue,
)
from app.providers.base import ProviderError
from app.providers.binance import Binance
from app.services import audit, history, rule
from app.services import portfolio as port
from app.services import venues as venue_svc

log = logging.getLogger("goldseeker.paper")

ZERO = Decimal("0")
MIN_START, MAX_START = Decimal("10"), Decimal("1000000")
MIN_TRADE = Decimal("1")
CHECK_EVERY = timedelta(minutes=5)
MAX_LOOKBACK = timedelta(days=7)
REASON_EL = {"manual": "Χειροκίνητα", "stop": "Stop (αυτόματα)", "target": "Στόχος (αυτόματα)",
             "trail": "Κινούμενο stop (αυτόματα)", "regime": "BTC κάτω από EMA200 (αυτόματα)"}


class PaperError(ValueError):
    pass


class PriceSource(Protocol):
    def price(self, pair: str) -> float | None: ...
    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]: ...


@dataclass
class BinancePrices:
    binance: Binance

    def price(self, pair: str) -> float | None:
        try:
            return self.binance.price(pair)
        except ProviderError:
            return None

    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
        return history.safe(lambda: history.binance_source(self.binance)(pair, interval, start, end)) or []


PriceFactory = Callable[[], tuple[PriceSource, Callable[[], None]]]


def default_prices() -> tuple[PriceSource, Callable[[], None]]:
    from app.providers.registry import record_status

    b = Binance(on_status=record_status)
    return BinancePrices(b), b.close


def _d(v: Any) -> Decimal:
    return Decimal(str(v))


def _m(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def eur_per_quote(src: PriceSource, pair: str) -> Decimal | None:
    q = history.quote_of(pair)
    if q == "EUR":
        return Decimal("1")
    if q in history.USD_QUOTES:
        fx = src.price(history.EURUSDT)
        return Decimal("1") / _d(fx) if fx else None
    return None


def price_eur(src: PriceSource, pair: str) -> Decimal | None:
    p, rate = src.price(pair), eur_per_quote(src, pair)
    return _d(p) * rate if p and rate else None


# ---------------------------------------------------------------- account


def active_account(db: Session, user: User) -> PaperAccount | None:
    return db.scalar(
        select(PaperAccount).where(PaperAccount.user_id == user.id, PaperAccount.closed_at.is_(None))
        .order_by(PaperAccount.id.desc()).limit(1)
    )


def open_account(db: Session, user: User, start_eur: Decimal, src: PriceSource) -> PaperAccount:
    if not (MIN_START <= start_eur <= MAX_START):
        raise PaperError("Το αρχικό εικονικό ποσό πρέπει να είναι από 10 € έως 1.000.000 €")
    venue = port.active_venue(db)
    now = utcnow()
    old = active_account(db, user)
    if old is not None:
        old.closed_at = now
    btc = price_eur(src, "BTCUSDT")
    acc = PaperAccount(
        user_id=user.id, created_at=now, venue_key=venue.key if venue else None, checked_at=now,
        data={"start_eur": str(_m(start_eur)), "stops": {}, "btc_start_eur": str(btc) if btc else None},
    )
    db.add(acc)
    audit.record(db, "paper.account_opened", user_id=user.id, reset=old is not None)
    db.commit()
    return acc


def _venue(db: Session, acc: PaperAccount) -> Venue | None:
    return db.scalar(select(Venue).where(Venue.key == acc.venue_key)) if acc.venue_key else None


def _fee(venue: Venue | None, gross: Decimal) -> Decimal:
    if venue is None:
        raise PaperError("Δεν υπάρχει ενεργή πλατφόρμα: διάλεξε μία στις Πλατφόρμες")
    # Paper fills are immediate at the live price, like a market order: taker fee (the higher one).
    fee = venue_svc.side_fee(venue, gross, "market")
    if fee is None:
        raise PaperError(f"Οι χρεώσεις της πλατφόρμας {venue.name} είναι άγνωστες: συμπλήρωσέ τες στις Πλατφόρμες. Δεν κάνουμε εικονικές κινήσεις με μαντεμένες χρεώσεις.")
    return port.cost_up(fee)


def _half_spread(venue: Venue | None) -> Decimal:
    return (venue.spread_estimate_pct or ZERO) / 200 if venue else ZERO


def _tx(t: PaperTrade) -> port.Tx:
    d = t.data or {}
    return port.Tx(t.id, t.kind, t.symbol, t.coingecko_id, None, t.executed_at, _d(d["quantity"]), _d(d["price_eur"]), _d(d["fee_eur"]), d.get("note"), False)


def trades(db: Session, acc: PaperAccount) -> list[PaperTrade]:
    return list(db.scalars(select(PaperTrade).where(PaperTrade.account_id == acc.id).order_by(PaperTrade.executed_at, PaperTrade.id)).all())


def cash(acc: PaperAccount, rows: list[PaperTrade]) -> Decimal:
    c = _d(acc.data["start_eur"])
    for t in rows:
        tx = _tx(t)
        c += -tx.cash if t.kind == "buy" else tx.cash
    return c


def _pair_for(db: Session, coingecko_id: str) -> tuple[str, str]:
    a = db.scalars(
        select(AssetAssessment).where(AssetAssessment.coingecko_id == coingecko_id, AssetAssessment.candle_pair.is_not(None))
        .order_by(AssetAssessment.cycle_id.desc()).limit(1)
    ).first()
    if a is None or not a.candle_pair:
        raise PaperError("Δεν υπάρχει ζεύγος Binance για αυτό το νόμισμα: πρέπει πρώτα να το έχει αναλύσει η έρευνα")
    return a.candle_pair, a.symbol


def _check_levels(price: Decimal, stop: Decimal | None, target: Decimal | None) -> None:
    if stop is not None and (stop <= 0 or stop >= price):
        raise PaperError("Το stop πρέπει να είναι κάτω από την τρέχουσα τιμή")
    if target is not None and target <= price:
        raise PaperError("Ο στόχος πρέπει να είναι πάνω από την τρέχουσα τιμή")


def buy(
    db: Session, user: User, src: PriceSource, *, coingecko_id: str, amount_eur: Decimal,
    stop_eur: Decimal | None = None, target_eur: Decimal | None = None, signal_id: int | None = None, note: str | None = None,
    follow_rule: bool = False,
) -> PaperTrade:
    acc = active_account(db, user)
    if acc is None:
        raise PaperError("Άνοιξε πρώτα εικονικό λογαριασμό")
    if amount_eur < MIN_TRADE:
        raise PaperError("Το ποσό πρέπει να είναι τουλάχιστον 1 €")
    if signal_id is not None and db.get(SignalLedgerEntry, signal_id) is None:
        raise PaperError("Άγνωστο σήμα")
    pair, symbol = _pair_for(db, coingecko_id)
    market = price_eur(src, pair)
    if market is None:
        raise PaperError("Η τιμή δεν είναι διαθέσιμη αυτή τη στιγμή (Binance). Δοκίμασε ξανά σε λίγο.")
    _check_levels(market, stop_eur, target_eur)
    if follow_rule:
        _check_rule(src, stop_eur, target_eur)
    venue = _venue(db, acc)
    fee = _fee(venue, amount_eur)
    rows = trades(db, acc)
    if amount_eur + fee > cash(acc, rows):
        raise PaperError(f"Δεν φτάνουν τα εικονικά μετρητά: διαθέσιμα {eur(float(cash(acc, rows)))} (μαζί με χρέωση {eur(float(fee))})")
    fill = market * (1 + _half_spread(venue))
    qty = (amount_eur / fill).quantize(Decimal("0.000000001"), rounding=ROUND_DOWN)
    if qty <= 0:
        raise PaperError("Πολύ μικρό ποσό")
    t = PaperTrade(
        account_id=acc.id, kind="buy", symbol=symbol, coingecko_id=coingecko_id, pair=pair, reason="manual",
        signal_id=signal_id, executed_at=utcnow(),
        data={"quantity": str(qty), "price_eur": str(fill), "fee_eur": str(fee), "market_price_eur": str(market), "note": (note or "").strip()[:300] or None},
    )
    db.add(t)
    if stop_eur is not None or target_eur is not None:
        _set_levels(acc, symbol, stop_eur, target_eur, fill if follow_rule else None)
    audit.record(db, "paper.buy", user_id=user.id, symbol=symbol)
    db.commit()
    return t


def _btc_candles(src: PriceSource, start: datetime, now: datetime) -> list[Any]:
    begin = history.ceil_to(start - timedelta(days=rule.WINDOW), "1d")
    return history.closed_in(src.candles("BTCUSDT", "1d", begin, now), "1d", begin, now)


def _check_rule(src: PriceSource, stop: Decimal | None, target: Decimal | None) -> None:
    if stop is None:
        raise PaperError("Ο κανόνας της εφαρμογής χρειάζεται αρχικό stop")
    if target is not None:
        raise PaperError("Ο κανόνας της εφαρμογής δεν έχει στόχο: το κινούμενο stop αφήνει το κέρδος να τρέξει. Άφησε τον στόχο κενό.")
    now = utcnow()
    state = rule.btc_trend([c.close for c in _btc_candles(src, now, now)])["state"]
    if state == "below":
        raise PaperError("Το Bitcoin έκλεισε κάτω από τον EMA200: ο κανόνας της εφαρμογής δεν ανοίγει θέσεις τώρα")
    if state == "unknown":
        raise PaperError("Η τάση του Bitcoin είναι άγνωστη αυτή τη στιγμή: ο κανόνας δεν ανοίγει θέσεις χωρίς δεδομένα")


def _set_levels(acc: PaperAccount, symbol: str, stop: Decimal | None, target: Decimal | None, rule_entry: Decimal | None = None) -> None:
    """rule_entry: the euro price from which the app's rule manages the position (None = fixed levels)."""
    stops = dict((acc.data or {}).get("stops") or {})
    if stop is None and target is None:
        stops.pop(symbol, None)
    else:
        stops[symbol] = {"stop_eur": str(stop) if stop is not None else None, "target_eur": str(target) if target is not None else None}
        if rule_entry is not None:
            stops[symbol]["rule"] = {"from": utcnow().isoformat(), "price_eur": str(rule_entry)}
    acc.data = {**acc.data, "stops": stops}


def set_levels(db: Session, user: User, src: PriceSource, symbol: str, stop: Decimal | None, target: Decimal | None, follow_rule: bool = False) -> None:
    acc = active_account(db, user)
    if acc is None:
        raise PaperError("Δεν υπάρχει εικονικός λογαριασμός")
    symbol = symbol.upper()
    pos = port.replay([_tx(t) for t in trades(db, acc)]).positions.get(symbol)
    if pos is None or pos.quantity <= 0:
        raise PaperError("Δεν έχεις εικονική θέση σε αυτό το νόμισμα")
    market: Decimal | None = None
    if stop is not None or target is not None:
        pair = next(t.pair for t in trades(db, acc) if t.symbol == symbol)
        market = price_eur(src, pair)
        if market is None:
            raise PaperError("Η τιμή δεν είναι διαθέσιμη αυτή τη στιγμή (Binance). Δοκίμασε ξανά σε λίγο.")
        _check_levels(market, stop, target)
    if follow_rule:
        _check_rule(src, stop, target)
    _set_levels(acc, symbol, stop, target, market if follow_rule else None)
    audit.record(db, "paper.levels_set", user_id=user.id, symbol=symbol)
    db.commit()


def _sell(db: Session, acc: PaperAccount, symbol: str, qty: Decimal, fill: Decimal, market: Decimal, reason: str, at: datetime) -> PaperTrade:
    venue = _venue(db, acc)
    gross = qty * fill
    fee = min(_fee(venue, gross), gross)
    rows = trades(db, acc)
    pair = next(t.pair for t in reversed(rows) if t.symbol == symbol)
    cg = next((t.coingecko_id for t in reversed(rows) if t.symbol == symbol), None)
    t = PaperTrade(
        account_id=acc.id, kind="sell", symbol=symbol, coingecko_id=cg, pair=pair, reason=reason, executed_at=at,
        data={"quantity": str(qty), "price_eur": str(fill), "fee_eur": str(fee), "market_price_eur": str(market), "note": None},
    )
    db.add(t)
    return t


def sell(db: Session, user: User, src: PriceSource, *, symbol: str, fraction: Decimal = Decimal("1")) -> PaperTrade:
    acc = active_account(db, user)
    if acc is None:
        raise PaperError("Δεν υπάρχει εικονικός λογαριασμός")
    if not (ZERO < fraction <= 1):
        raise PaperError("Το ποσοστό πώλησης πρέπει να είναι από 1% έως 100%")
    symbol = symbol.upper()
    rows = trades(db, acc)
    pos = port.replay([_tx(t) for t in rows]).positions.get(symbol)
    if pos is None or pos.quantity <= 0:
        raise PaperError("Δεν έχεις εικονική θέση σε αυτό το νόμισμα")
    pair = next(t.pair for t in reversed(rows) if t.symbol == symbol)
    market = price_eur(src, pair)
    if market is None:
        raise PaperError("Η τιμή δεν είναι διαθέσιμη αυτή τη στιγμή (Binance). Δοκίμασε ξανά σε λίγο.")
    qty = pos.quantity if fraction == 1 else (pos.quantity * fraction).quantize(Decimal("0.000000001"), rounding=ROUND_DOWN)
    fill = market * (1 - _half_spread(_venue(db, acc)))
    t = _sell(db, acc, symbol, qty, fill, market, "manual", utcnow())
    if fraction == 1:
        _set_levels(acc, symbol, None, None)
    audit.record(db, "paper.sell", user_id=user.id, symbol=symbol)
    db.commit()
    return t


# ---------------------------------------------------------------- automatic stops / targets


def check_levels(db: Session, acc: PaperAccount, src: PriceSource, now: datetime) -> list[PaperTrade]:
    """Close positions whose stop or target was crossed since the last check. Commits."""
    stops = (acc.data or {}).get("stops") or {}
    if not stops:
        acc.checked_at = now
        db.commit()
        return []
    rows = trades(db, acc)
    positions = port.replay([_tx(t) for t in rows]).positions
    since = max(acc.checked_at or acc.created_at, now - MAX_LOOKBACK)
    venue = _venue(db, acc)
    closed: list[PaperTrade] = []
    btc: list[Any] | None = None
    for symbol, lv in list(stops.items()):
        pos = positions.get(symbol)
        if pos is None or pos.quantity <= 0:
            _set_levels(acc, symbol, None, None)
            continue
        pair = next(t.pair for t in reversed(rows) if t.symbol == symbol)
        last_buy = max(t.executed_at for t in rows if t.symbol == symbol and t.kind == "buy")
        rate = eur_per_quote(src, pair)
        if rate is None:
            continue
        stop = _d(lv["stop_eur"]) if lv.get("stop_eur") else None
        target = _d(lv["target_eur"]) if lv.get("target_eur") else None
        start = history.ceil_to(max(since, last_buy), "1h")
        schedule: list[tuple[datetime, Decimal]] = []
        out_at: datetime | None = None
        if lv.get("rule") and stop is not None:
            entered, entry = datetime.fromisoformat(lv["rule"]["from"]), _d(lv["rule"]["price_eur"])
            if btc is None:
                btc = _btc_candles(src, min(t.executed_at for t in rows), now)
            out_at = rule.regime_exit(btc, entered)
            begin = history.ceil_to(entered - timedelta(days=rule.WINDOW), "1d")
            daily = history.closed_in(src.candles(pair, "1d", begin, now), "1d", begin, now)
            schedule = [(at, _d(v) * rate) for at, v in rule.trail_schedule(daily, entered, float(entry / rate), float(stop / rate))]
            _note_trail(acc, symbol, schedule[-1][1])
        first_stop = stop

        def stop_at(at: datetime, fixed: Decimal | None = first_stop, steps: list[tuple[datetime, Decimal]] = schedule) -> Decimal | None:
            return next((v for since_, v in reversed(steps) if since_ <= at), fixed)

        hit: tuple[str, Decimal, datetime] | None = None
        for c in sorted(src.candles(pair, "1h", start, now + timedelta(hours=1)), key=lambda c: c.open_time):
            if c.open_time < start:
                continue
            o, lo, hi = _d(c.open) * rate, _d(c.low) * rate, _d(c.high) * rate
            if out_at is not None and c.open_time >= out_at:
                hit = ("regime", o, c.open_time)
                break
            stop = stop_at(c.open_time)
            if stop is not None and lo <= stop:
                hit = ("stop", min(stop, o), max(c.open_time, last_buy))
                break
            if target is not None and hi >= target:
                hit = ("target", max(target, o), max(c.open_time, last_buy))
                break
        if hit is None:
            p = src.price(pair)
            if p:
                live = _d(p) * rate
                stop = stop_at(now)
                if out_at is not None and now >= out_at:
                    hit = ("regime", live, now)
                elif stop is not None and live <= stop:
                    hit = ("stop", live, now)
                elif target is not None and live >= target:
                    hit = ("target", live, now)
        if hit is None:
            continue
        reason, market, at = hit
        if reason == "stop" and stop is not None and first_stop is not None and stop > first_stop:
            reason = "trail"
        fill = market * (1 - _half_spread(venue))
        try:
            closed.append(_sell(db, acc, symbol, pos.quantity, fill, market, reason, min(at, now)))
        except PaperError:
            continue  # fees became unknown: leave it open, the owner sees the error when trading
        _set_levels(acc, symbol, None, None)
    acc.checked_at = now
    db.commit()
    return closed


def _note_trail(acc: PaperAccount, symbol: str, stop: Decimal) -> None:
    """Remember where the trailing stop stands now, for the screen."""
    stops = dict((acc.data or {}).get("stops") or {})
    stops[symbol] = {**stops[symbol], "trail_stop_eur": str(stop)}
    acc.data = {**acc.data, "stops": stops}


def run(db: Session, factory: PriceFactory = default_prices, now: datetime | None = None) -> list[tuple[PaperAccount, PaperTrade]]:
    """Scheduler hook: every CHECK_EVERY, for open accounts that have stops or targets."""
    now = now or utcnow()
    accounts = [
        a for a in db.scalars(select(PaperAccount).where(PaperAccount.closed_at.is_(None))).all()
        if (a.data or {}).get("stops") and (a.checked_at is None or now - a.checked_at >= CHECK_EVERY)
    ]
    if not accounts:
        return []
    src, close = factory()
    out = []
    try:
        for a in accounts:
            out.extend((a, t) for t in check_levels(db, a, src, now))
    finally:
        close()
    return out


# ---------------------------------------------------------------- summary


def _n(v: Decimal | None) -> str | None:
    return port._num(v)


def summary(db: Session, user: User, src: PriceSource | None, record_snapshot: bool = True) -> dict[str, Any] | None:
    acc = active_account(db, user)
    if acc is None:
        return None
    rows = trades(db, acc)
    rp = port.replay([_tx(t) for t in rows])
    venue = _venue(db, acc)
    stops = (acc.data or {}).get("stops") or {}
    start = _d(acc.data["start_eur"])
    c = cash(acc, rows)
    positions = []
    value: Decimal | None = ZERO
    for p in sorted((p for p in rp.positions.values() if p.quantity > 0), key=lambda p: -p.cost):
        pair = next(t.pair for t in reversed(rows) if t.symbol == p.symbol)
        market = price_eur(src, pair) if src else None
        v = _m(p.quantity * market * (1 - _half_spread(venue))) if market is not None else None
        fee = None
        if v is not None:
            try:
                fee = _fee(venue, v) if v > 0 else ZERO
            except PaperError:
                fee = None
        net = v - fee if v is not None and fee is not None else None
        if net is None:
            value = None
        elif value is not None:
            value += net
        lv = stops.get(p.symbol) or {}
        stop = _d(lv.get("trail_stop_eur") or lv["stop_eur"]) if lv.get("stop_eur") else None
        risk = (p.quantity * stop * (1 - _half_spread(venue))) if stop is not None else None
        positions.append({
            "symbol": p.symbol,
            "coingecko_id": p.coingecko_id,
            "pair": pair,
            "quantity": port._fmt_qty(p.quantity),
            "cost_eur": _n(p.cost),
            "avg_cost_eur": _n(p.cost / p.quantity),
            "price_eur": float(market) if market is not None else None,
            "value_eur": _n(net),
            "unrealized_eur": _n(net - p.cost) if net is not None else None,
            "unrealized_pct": float(round((net - p.cost) / p.cost * 100, 2)) if net is not None and p.cost else None,
            "stop_eur": lv.get("stop_eur"),
            "target_eur": lv.get("target_eur"),
            "follow_rule": bool(lv.get("rule")),
            "trail_stop_eur": lv.get("trail_stop_eur"),
            "loss_at_stop_eur": _n(p.cost - risk) if risk is not None else None,
        })
    equity = c + value if value is not None else None
    ret = (equity / start - 1) * 100 if equity is not None and start else None

    btc_start = (acc.data or {}).get("btc_start_eur")
    btc_now = price_eur(src, "BTCUSDT") if src and btc_start else None
    btc_ret = (btc_now / _d(btc_start) - 1) * 100 if btc_now and btc_start else None

    closed = rp.realized
    wins = [r for r in closed if r.pnl > 0]
    snaps = _snapshots(db, acc, equity, c, value, record_snapshot)
    peak = max([start] + [_d(s["equity"]) for s in snaps if s.get("equity")])
    dd = float(round(max(ZERO, (1 - equity / peak) * 100), 2)) if equity is not None and peak > 0 else None
    worst = ZERO
    run_peak = start
    for s in snaps:
        e = _d(s["equity"])
        run_peak = max(run_peak, e)
        worst = max(worst, (1 - e / run_peak) * 100)

    by_id = {t.id: t for t in rows}
    return {
        "account": {
            "id": acc.id,
            "created_at": acc.created_at,
            "days": (utcnow() - acc.created_at).days,
            "venue_key": acc.venue_key,
            "venue_name": venue.name if venue else None,
            "checked_at": acc.checked_at,
        },
        "start_eur": _n(start),
        "cash_eur": _n(c),
        "positions_value_eur": _n(value),
        "equity_eur": _n(equity),
        "return_pct": float(round(ret, 2)) if ret is not None else None,
        "btc_return_pct": float(round(btc_ret, 2)) if btc_ret is not None else None,
        "realized_eur": _n(sum((r.pnl for r in closed), ZERO)),
        "fees_paid_eur": _n(sum((_tx(t).fee_eur for t in rows), ZERO)),
        "closed_trades": len(closed),
        "win_rate_pct": round(len(wins) / len(closed) * 100, 1) if closed else None,
        "avg_win_eur": _n(sum((r.pnl for r in wins), ZERO) / len(wins)) if wins else None,
        "avg_loss_eur": _n(sum((r.pnl for r in closed if r.pnl <= 0), ZERO) / (len(closed) - len(wins))) if len(closed) > len(wins) else None,
        "drawdown_pct": dd,
        "max_drawdown_pct": float(round(worst, 2)) if snaps else None,
        "positions": positions,
        "trades": [
            {
                "id": t.id,
                "kind": t.kind,
                "symbol": t.symbol,
                "reason": t.reason,
                "reason_label": REASON_EL.get(t.reason, t.reason),
                "executed_at": t.executed_at,
                "quantity": port._fmt_qty(_tx(t).quantity),
                "price_eur": _n(_tx(t).price_eur),
                "fee_eur": _n(_tx(t).fee_eur),
                "total_eur": _n(_tx(t).cash),
                "signal_id": t.signal_id,
                "note": (t.data or {}).get("note"),
            }
            for t in reversed(rows)
        ],
        "realized": [
            {"tx_id": r.tx_id, "symbol": r.symbol, "at": r.at, "pnl_eur": _n(r.pnl), "reason": by_id[r.tx_id].reason if r.tx_id in by_id else None}
            for r in reversed(closed)
        ],
        "equity_curve": snaps,
        "prices_live": src is not None,
    }


def _snapshots(db: Session, acc: PaperAccount, equity: Decimal | None, c: Decimal, value: Decimal | None, record: bool) -> list[dict[str, Any]]:
    rows = list(db.scalars(select(PaperSnapshot).where(PaperSnapshot.account_id == acc.id).order_by(PaperSnapshot.day)).all())
    if record and equity is not None:
        today = athens_local(utcnow()).date()
        payload = {"equity": str(_m(equity)), "cash": str(_m(c)), "value": str(_m(value or ZERO))}
        row = next((r for r in rows if r.day == today), None)
        if row is None:
            row = PaperSnapshot(account_id=acc.id, day=today, data=payload)
            db.add(row)
            rows.append(row)
        else:
            row.data, row.updated_at = payload, utcnow()
        db.commit()
    return [{"day": r.day.isoformat(), **(r.data or {})} for r in rows]


def history_accounts(db: Session, user: User) -> list[dict[str, Any]]:
    out = []
    for a in db.scalars(select(PaperAccount).where(PaperAccount.user_id == user.id).order_by(PaperAccount.id.desc())).all():
        rows = trades(db, a)
        out.append({"id": a.id, "created_at": a.created_at, "closed_at": a.closed_at, "start_eur": a.data.get("start_eur"), "trades": len(rows)})
    return out
