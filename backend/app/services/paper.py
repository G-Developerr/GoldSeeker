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
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.locks import paper_lock
from app.core.timeutil import athens_local
from app.models import (
    PaperAccount,
    PaperSnapshot,
    PaperTrade,
    SignalLedgerEntry,
    User,
    Venue,
)
from app.providers.base import ProviderError
from app.providers.binance import Binance
from app.services import audit, history, live_prices, rule
from app.services import portfolio as port
from app.services import venues as venue_svc

log = logging.getLogger("goldseeker.paper")

ZERO = Decimal("0")
MIN_START, MAX_START = Decimal("10"), Decimal("1000000")
MIN_TRADE = Decimal("1")
CHECK_EVERY = timedelta(minutes=5)
MAX_LOOKBACK = timedelta(days=90)  # a longer time with the app closed is not searched for hits
REASON_EL = {"manual": "Χειροκίνητα", "auto": "Αυτόματος πιλότος", "stop": "Stop (αυτόματα)", "target": "Στόχος (αυτόματα)",
             "trail": "Κινούμενο stop (αυτόματα)", "regime": "Bitcoin κάτω από τον μέσο όρο 200 ημερών (αυτόματα)"}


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

    def prices(self, pairs: list[str]) -> dict[str, float]:
        return self.binance.prices(pairs)

    def closes(self, pairs: list[str], at: datetime) -> dict[str, float]:
        return self.binance.closes(pairs, at)

    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
        return history.safe(lambda: history.binance_source(self.binance)(pair, interval, start, end)) or []


PriceFactory = Callable[[], tuple[PriceSource, Callable[[], None]]]


def default_prices() -> tuple[PriceSource, Callable[[], None]]:
    from app.providers.registry import record_status

    b = Binance(on_status=record_status)
    return BinancePrices(b), b.close


class ViewCache:
    """Prices for a screen that is only looked at, kept for a moment so that going back and forth
    between pages (above all on a phone) does not ask the exchange again every time.
    Never used for a buy, a sale or the check of the levels: those always ask now."""

    PRICE_SECONDS = 20.0
    CANDLE_SECONDS = 120.0
    MOST = 300

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._kept: dict[tuple, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: tuple, seconds: float, ask: Callable[[], Any]) -> Any:
        now = self._clock()
        with self._lock:
            hit = self._kept.get(key)
        if hit and now - hit[0] < seconds:
            return hit[1]
        value = ask()
        if value:  # no answer is not an answer: ask again next time
            with self._lock:
                if len(self._kept) >= self.MOST:
                    self._kept.clear()
                self._kept[key] = (now, value)
        return value


@dataclass
class ViewPrices:
    src: PriceSource
    cache: ViewCache

    def price(self, pair: str) -> float | None:
        """At the last full five minutes, so that the computer and the phone show the same worth."""
        closes, at = getattr(self.src, "closes", None), live_prices.mark(utcnow())

        def then() -> float | None:
            try:
                return closes([pair], at).get(pair) if closes else None
            except ProviderError:
                return None

        return self.cache.get(("price", pair, at if closes else None), ViewCache.PRICE_SECONDS, lambda: then() or self.src.price(pair))

    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
        # `end` is "now" on most screens, so it only counts to the minute that the entry lives. A question about
        # an older moment is another question: its last candle is not today's.
        key = ("candles", pair, interval, start, end if utcnow() - end > timedelta(minutes=5) else None)
        return self.cache.get(key, ViewCache.CANDLE_SECONDS, lambda: self.src.candles(pair, interval, start, end))


_VIEW = ViewCache()


def view_prices() -> tuple[PriceSource, Callable[[], None]]:
    src, close = default_prices()
    return ViewPrices(src, _VIEW), close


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
        .order_by(PaperAccount.id.desc()).limit(1).execution_options(populate_existing=True)
    )


def open_account(db: Session, user: User, start_eur: Decimal, src: PriceSource) -> PaperAccount:
    if not (MIN_START <= start_eur <= MAX_START):
        raise PaperError("Το αρχικό εικονικό ποσό πρέπει να είναι από 10 € έως 1.000.000 €")
    venue = port.active_venue(db)
    btc = price_eur(src, "BTCUSDT")
    with paper_lock:
        return _open_locked(db, user, start_eur, venue, btc)


def _open_locked(db: Session, user: User, start_eur: Decimal, venue: Venue | None, btc: Decimal | None) -> PaperAccount:
    now = utcnow()
    old = active_account(db, user)
    if old is not None:
        old.closed_at = now
    acc = PaperAccount(
        user_id=user.id, created_at=now, venue_key=venue.key if venue else None, checked_at=now,
        data={"start_eur": str(_m(start_eur)), "stops": {}, "btc_start_eur": str(btc) if btc else None},
    )
    db.add(acc)
    audit.record(db, "paper.account_opened", user_id=user.id, reset=old is not None)
    db.commit()
    return acc


def _venue(db: Session, acc: PaperAccount) -> Venue | None:
    """The platform whose fees count: the active one until the first trade, and from then on the same."""
    if db.scalar(select(PaperTrade.id).where(PaperTrade.account_id == acc.id).limit(1)) is None:
        return port.active_venue(db)
    return db.scalar(select(Venue).where(Venue.key == acc.venue_key)) if acc.venue_key else None


def _fee(venue: Venue | None, gross: Decimal) -> Decimal:
    if venue is None:
        raise PaperError("Δεν υπάρχει ενεργή πλατφόρμα: διάλεξε μία στις Πλατφόρμες")
    # Paper fills are immediate at the live price, like a market order: taker fee (the higher one).
    fee = venue_svc.side_fee(venue, gross, "market")
    if fee is None:
        raise PaperError(f"Οι χρεώσεις της πλατφόρμας {venue.name} είναι άγνωστες: συμπλήρωσέ τες στις Πλατφόρμες Αγοράς. Δεν κάνουμε εικονικές κινήσεις με μαντεμένες χρεώσεις.")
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
    found = live_prices.pair_of(db, coingecko_id)
    if found is None:
        raise PaperError("Δεν υπάρχει ζεύγος Binance για αυτό το νόμισμα: πρέπει πρώτα να το έχει αναλύσει η έρευνα")
    return found


def _check_levels(price: Decimal, stop: Decimal | None, target: Decimal | None) -> None:
    if stop is not None and (stop <= 0 or stop >= price):
        raise PaperError("Το stop πρέπει να είναι κάτω από την τρέχουσα τιμή")
    if target is not None and target <= price:
        raise PaperError("Ο στόχος πρέπει να είναι πάνω από την τρέχουσα τιμή")


def buy(
    db: Session, user: User, src: PriceSource, *, coingecko_id: str, amount_eur: Decimal,
    stop_eur: Decimal | None = None, target_eur: Decimal | None = None, signal_id: int | None = None, note: str | None = None,
    follow_rule: bool = False, reason: str = "manual",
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
    _settle(db, acc, src, symbol)
    # The market data is in hand: from here on, one trade at a time and on fresh records.
    with paper_lock:
        return _buy_locked(db, user, coingecko_id, symbol, pair, market, amount_eur, stop_eur, target_eur, signal_id, note, follow_rule, reason)


def _buy_locked(
    db: Session, user: User, coingecko_id: str, symbol: str, pair: str, market: Decimal, amount_eur: Decimal,
    stop_eur: Decimal | None, target_eur: Decimal | None, signal_id: int | None, note: str | None, follow_rule: bool, reason: str,
) -> PaperTrade:
    acc = active_account(db, user)
    if acc is None:
        raise PaperError("Άνοιξε πρώτα εικονικό λογαριασμό")
    venue = _venue(db, acc)
    fee = _fee(venue, amount_eur)
    rows = trades(db, acc)
    held = port.replay([_tx(t) for t in rows]).positions.get(symbol)
    if held is not None and held.quantity > 0 and held.coingecko_id != coingecko_id:
        raise PaperError(f"Έχεις ήδη εικονική θέση σε άλλο νόμισμα με το σύμβολο {symbol}")
    if amount_eur + fee > cash(acc, rows):
        raise PaperError(f"Δεν φτάνουν τα εικονικά μετρητά: διαθέσιμα {eur(float(cash(acc, rows)))} (μαζί με χρέωση {eur(float(fee))})")
    fill = market * (1 + _half_spread(venue))
    qty = (amount_eur / fill).quantize(Decimal("0.000000001"), rounding=ROUND_DOWN)
    if qty <= 0:
        raise PaperError("Πολύ μικρό ποσό")
    if not rows and venue is not None:
        acc.venue_key = venue.key  # from the first trade on, the account keeps this platform
    t = PaperTrade(
        account_id=acc.id, kind="buy", symbol=symbol, coingecko_id=coingecko_id, pair=pair, reason=reason,
        signal_id=signal_id, executed_at=utcnow(),
        data={"quantity": str(qty), "price_eur": str(fill), "fee_eur": str(fee), "market_price_eur": str(market), "note": (note or "").strip()[:300] or None},
    )
    if stop_eur is not None or target_eur is not None:
        old = ((acc.data or {}).get("stops") or {}).get(symbol) if held is not None and held.quantity > 0 else None
        if old and not follow_rule:  # buying more: a level that was not given stays as it was
            if stop_eur is None and old.get("rule"):
                raise PaperError("Η θέση ακολουθεί τον κανόνα της εφαρμογής, που δεν έχει στόχο. Άφησε τον στόχο κενό ή δώσε και stop.")
            stop_eur = stop_eur if stop_eur is not None else _level(old, "stop_eur")
            target_eur = target_eur if target_eur is not None else _level(old, "target_eur")
        _set_levels(acc, symbol, stop_eur, target_eur, fill if follow_rule else None)
    db.add(t)
    audit.record(db, "paper.buy", user_id=user.id, symbol=symbol)
    db.commit()
    return t


def _settle(db: Session, acc: PaperAccount, src: PriceSource, symbol: str) -> None:
    """Before a position changes: a stop or target that was already hit (while the app was closed, or
    since the last check) counts first."""
    if symbol not in ((acc.data or {}).get("stops") or {}):
        return
    hit = next((t for t in check_levels(db, acc, src, utcnow()) if t.symbol == symbol), None)
    if hit is not None:
        raise PaperError(
            f"Η εικονική θέση σε {symbol} είχε ήδη κλείσει: {REASON_EL.get(hit.reason, hit.reason)}, "
            f"{athens_local(hit.executed_at):%d/%m %H:%M}. Δες την και ξαναδοκίμασε."
        )


def _btc_candles(src: PriceSource, start: datetime, now: datetime) -> list[Any]:
    begin = history.ceil_to(start - timedelta(days=rule.WINDOW), "1d")
    return history.closed_in(src.candles("BTCUSDT", "1d", begin, now), "1d", begin, now)


def rule_state(src: PriceSource) -> str:
    """above: the app's rule may buy now. below: it waits, because Bitcoin falls. unknown: no prices."""
    now = utcnow()
    return rule.btc_trend([c.close for c in _btc_candles(src, now, now)])["state"]


def _check_rule(src: PriceSource, stop: Decimal | None, target: Decimal | None) -> None:
    if stop is None:
        raise PaperError("Ο κανόνας της εφαρμογής χρειάζεται αρχικό stop")
    if target is not None:
        raise PaperError("Ο κανόνας της εφαρμογής δεν έχει στόχο: το κινούμενο stop αφήνει το κέρδος να τρέξει. Άφησε τον στόχο κενό.")
    state = rule_state(src)
    if state == "below":
        raise PaperError("Το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών: ο κανόνας περιμένει και δεν αγοράζει τώρα. Για δοκιμή βγάλε το τικ του κανόνα.")
    if state == "unknown":
        raise PaperError("Η τάση του Bitcoin είναι άγνωστη αυτή τη στιγμή: ο κανόνας δεν ανοίγει θέσεις χωρίς δεδομένα")


def _level(lv: dict[str, Any], key: str) -> Decimal | None:
    return _d(lv[key]) if lv.get(key) else None


def _set_levels(acc: PaperAccount, symbol: str, stop: Decimal | None, target: Decimal | None, rule_entry: Decimal | None = None) -> None:
    """rule_entry: the euro price from which the app's rule manages the position (None = fixed levels)."""
    stops = dict((acc.data or {}).get("stops") or {})
    if stop is None and target is None:
        stops.pop(symbol, None)
    else:
        stops[symbol] = {"stop_eur": str(stop) if stop is not None else None, "target_eur": str(target) if target is not None else None,
                         "set_at": utcnow().isoformat()}  # prices before this moment do not count against it
        if rule_entry is not None:
            stops[symbol]["rule"] = {"from": utcnow().isoformat(), "price_eur": str(rule_entry)}
    acc.data = {**acc.data, "stops": stops}


def _held(db: Session, user: User, symbol: str) -> tuple[PaperAccount, port.Position]:
    acc = active_account(db, user)
    if acc is None:
        raise PaperError("Δεν υπάρχει εικονικός λογαριασμός")
    pos = port.replay([_tx(t) for t in trades(db, acc)]).positions.get(symbol)
    if pos is None or pos.quantity <= 0:
        raise PaperError("Δεν έχεις εικονική θέση σε αυτό το νόμισμα")
    return acc, pos


def set_levels(db: Session, user: User, src: PriceSource, symbol: str, stop: Decimal | None, target: Decimal | None, follow_rule: bool = False) -> None:
    symbol = symbol.upper()
    acc, _ = _held(db, user, symbol)
    market: Decimal | None = None
    if stop is not None or target is not None:
        pair = next(t.pair for t in reversed(trades(db, acc)) if t.symbol == symbol)
        market = price_eur(src, pair)
        if market is None:
            raise PaperError("Η τιμή δεν είναι διαθέσιμη αυτή τη στιγμή (Binance). Δοκίμασε ξανά σε λίγο.")
        _check_levels(market, stop, target)
    if follow_rule:
        _check_rule(src, stop, target)
    _settle(db, acc, src, symbol)
    with paper_lock:
        acc, _ = _held(db, user, symbol)  # it may have been closed while the price was loading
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
    if not (ZERO < fraction <= 1):
        raise PaperError("Το ποσοστό πώλησης πρέπει να είναι από 1% έως 100%")
    symbol = symbol.upper()
    acc, _ = _held(db, user, symbol)
    pair = next(t.pair for t in reversed(trades(db, acc)) if t.symbol == symbol)
    market = price_eur(src, pair)
    if market is None:
        raise PaperError("Η τιμή δεν είναι διαθέσιμη αυτή τη στιγμή (Binance). Δοκίμασε ξανά σε λίγο.")
    _settle(db, acc, src, symbol)
    with paper_lock:
        acc, pos = _held(db, user, symbol)  # a stop may have closed it while the price was loading
        qty = pos.quantity if fraction == 1 else (pos.quantity * fraction).quantize(Decimal("0.000000001"), rounding=ROUND_DOWN)
        fill = market * (1 - _half_spread(_venue(db, acc)))
        t = _sell(db, acc, symbol, qty, fill, market, "manual", utcnow())
        if fraction == 1:
            _set_levels(acc, symbol, None, None)
        audit.record(db, "paper.sell", user_id=user.id, symbol=symbol)
        db.commit()
        return t


# ---------------------------------------------------------------- automatic stops / targets


@dataclass
class _Scan:
    """What the market did to one position since its last check."""

    symbol: str
    levels: dict[str, Any]
    quantity: Decimal
    checked_at: datetime  # everything up to here has been looked at
    trail: Decimal | None = None
    hit: tuple[str, Decimal, datetime] | None = None  # reason, market price, when


def _hour(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def check_levels(db: Session, acc: PaperAccount, src: PriceSource, now: datetime) -> list[PaperTrade]:
    """Close positions whose stop or target was crossed since the last check. Commits.

    Prices are read first, without holding anything up; then each result is applied only if the
    position is still exactly the one that was checked (the owner may have sold it meanwhile).
    """
    stops = (acc.data or {}).get("stops") or {}
    rows = trades(db, acc)
    positions = port.replay([_tx(t) for t in rows]).positions
    scans: list[_Scan] = []
    gone: list[str] = []
    btc: list[Any] = []
    if any(lv.get("rule") for lv in stops.values()):
        btc = _btc_candles(src, min(t.executed_at for t in rows), now)
    for symbol, lv in stops.items():
        pos = positions.get(symbol)
        if pos is None or pos.quantity <= 0:
            gone.append(symbol)
            continue
        scan = _scan(acc, symbol, lv, pos, rows, src, btc, now)
        if scan is not None:
            scans.append(scan)
    with paper_lock:
        return _apply(db, acc, scans, gone, now)


def _apply(db: Session, acc: PaperAccount, scans: list[_Scan], gone: list[str], now: datetime) -> list[PaperTrade]:
    db.refresh(acc)
    if acc.closed_at is not None:
        db.rollback()
        return []
    venue = _venue(db, acc)
    positions = port.replay([_tx(t) for t in trades(db, acc)]).positions
    closed: list[PaperTrade] = []
    for symbol in gone:
        if symbol not in positions or positions[symbol].quantity <= 0:
            _set_levels(acc, symbol, None, None)
    for sc in scans:
        pos = positions.get(sc.symbol)
        lv = ((acc.data or {}).get("stops") or {}).get(sc.symbol)
        if pos is None or pos.quantity != sc.quantity or lv != sc.levels:
            continue  # changed since the prices were read: the next check looks again
        if sc.hit is not None:
            reason, market, at = sc.hit
            fill = market * (1 - _half_spread(venue))
            try:
                closed.append(_sell(db, acc, sc.symbol, pos.quantity, fill, market, reason, min(at, now)))
            except PaperError:
                continue  # fees became unknown: leave it open and unchecked, the hit is found again
            _set_levels(acc, sc.symbol, None, None)
            continue
        new = {**lv, "checked_at": sc.checked_at.isoformat()}
        if sc.trail is not None:
            new["trail_stop_eur"] = str(sc.trail)  # where the trailing stop stands now, for the screen
        acc.data = {**acc.data, "stops": {**acc.data["stops"], sc.symbol: new}}
    acc.checked_at = now
    db.commit()
    return closed


def _scan(
    acc: PaperAccount, symbol: str, lv: dict[str, Any], pos: port.Position, rows: list[PaperTrade], src: PriceSource,
    btc: list[Any], now: datetime,
) -> _Scan | None:
    pair = next(t.pair for t in reversed(rows) if t.symbol == symbol)
    rate = eur_per_quote(src, pair)
    if rate is None:
        return None
    last_buy = max(t.executed_at for t in rows if t.symbol == symbol and t.kind == "buy")
    set_at = datetime.fromisoformat(lv["set_at"]) if lv.get("set_at") else acc.created_at
    checked = datetime.fromisoformat(lv["checked_at"]) if lv.get("checked_at") else set_at  # not the account's own time: that one moves even when no price came
    # Whole hours only after both the position and its levels existed (an hour that began earlier may
    # have touched the stop before it was set); the hour of the last check is read again, it was not over.
    start = max(history.ceil_to(max(last_buy, set_at), "1h"), _hour(max(checked, now - MAX_LOOKBACK)))
    stop, target = _level(lv, "stop_eur"), _level(lv, "target_eur")
    schedule: list[tuple[datetime, Decimal]] = []
    out_at: datetime | None = None
    if lv.get("rule") and stop is not None:
        entered, entry = datetime.fromisoformat(lv["rule"]["from"]), _d(lv["rule"]["price_eur"])
        out_at = rule.regime_exit(btc, entered)
        begin = history.ceil_to(entered - timedelta(days=rule.WINDOW), "1d")
        daily = history.closed_in(src.candles(pair, "1d", begin, now), "1d", begin, now)
        if not daily or not btc:
            return None  # without them the first stop would stand in for the trailing one: these hours are read again
        schedule = [(at, _d(v) * rate) for at, v in rule.trail_schedule(daily, entered, float(entry / rate), float(stop / rate))]
    first_stop = stop

    def stop_at(at: datetime) -> Decimal | None:
        return next((v for since, v in reversed(schedule) if since <= at), first_stop)

    # Fixed levels are in euro: each hour counts at the exchange rate of that hour, not today's.
    rates: list[tuple[datetime, Decimal]] = []
    if not schedule and history.quote_of(pair) in history.USD_QUOTES and now - start > timedelta(hours=6):
        fx = src.candles(history.EURUSDT, "1h", start - timedelta(hours=1), now + timedelta(hours=1))
        rates = [(c.open_time, 1 / _d(c.close)) for c in sorted(fx, key=lambda c: c.open_time) if c.close]

    def rate_at(at: datetime) -> Decimal:
        return next((r for since, r in reversed(rates) if since <= at), rate)

    scan = _Scan(symbol, lv, pos.quantity, checked, schedule[-1][1] if schedule else None)
    candles = [c for c in src.candles(pair, "1h", start, now + timedelta(hours=1)) if c.open_time >= start] if start <= now else []
    for c in sorted(candles, key=lambda c: c.open_time):
        r = rate_at(c.open_time)
        o, lo, hi = _d(c.open) * r, _d(c.low) * r, _d(c.high) * r
        stop = stop_at(c.open_time)
        if out_at is not None and c.open_time >= out_at:
            scan.hit = ("regime", o, c.open_time)
        elif stop is not None and lo <= stop:
            scan.hit = ("stop", min(stop, o), c.open_time)
        elif target is not None and hi >= target:
            scan.hit = ("target", max(target, o), c.open_time)
        if scan.hit is not None:
            break
    if candles:  # without an answer the same hours are looked at again next time
        scan.checked_at = max(checked, min(now, max(c.open_time for c in candles) + timedelta(hours=1)))
    if scan.hit is None:
        p = src.price(pair)
        if p:
            live = _d(p) * rate
            stop = stop_at(now)
            if out_at is not None and now >= out_at:
                scan.hit = ("regime", live, now)
            elif stop is not None and live <= stop:
                scan.hit = ("stop", live, now)
            elif target is not None and live >= target:
                scan.hit = ("target", live, now)
    if scan.hit and scan.hit[0] == "stop" and stop is not None and first_stop is not None and stop > first_stop:
        scan.hit = ("trail", *scan.hit[1:])
    return scan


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


def _cents(v: Decimal) -> str:
    """As the live figure is shown: rounded to the nearest cent, so the two never differ."""
    return str(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _after_costs(venue: Venue | None, gross: Decimal) -> Decimal | None:
    """What selling now would bring, after half the spread and the fee (None = unknown fee)."""
    v = _m(gross * (1 - _half_spread(venue)))
    if v <= 0:
        return ZERO
    try:
        return v - min(_fee(venue, v), v)
    except PaperError:
        return None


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
        net = _after_costs(venue, p.quantity * market) if market is not None else None
        if net is None:
            value = None
        elif value is not None:
            value += net
        lv = stops.get(p.symbol) or {}
        stop = _d(lv.get("trail_stop_eur") or lv["stop_eur"]) if lv.get("stop_eur") else None
        at_stop = _after_costs(venue, p.quantity * stop) if stop is not None else None
        positions.append({
            "symbol": p.symbol,
            "coingecko_id": p.coingecko_id,
            "pair": pair,
            "quantity": port._fmt_qty(p.quantity),
            "cost_eur": _n(p.cost),
            "avg_cost_eur": port.unit_price(p.cost / p.quantity),
            "price_eur": float(market) if market is not None else None,
            "value_eur": _n(net),
            "unrealized_eur": _n(net - p.cost) if net is not None else None,
            "unrealized_pct": float(round((net - p.cost) / p.cost * 100, 2)) if net is not None and p.cost else None,
            "stop_eur": lv.get("stop_eur"),
            "target_eur": lv.get("target_eur"),
            "follow_rule": bool(lv.get("rule")),
            "trail_stop_eur": lv.get("trail_stop_eur"),
            "loss_at_stop_eur": _n(p.cost - at_stop) if at_stop is not None else None,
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
            "venue_key": venue.key if venue else None,
            "venue_name": venue.name if venue else None,
            "active_venue_name": active.name if (active := port.active_venue(db)) else None,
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
                "price_eur": port.unit_price(_tx(t).price_eur),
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
    with paper_lock:  # two screens loading at once must not both add today's row
        return _snapshots_locked(db, acc, equity, c, value, record)


def _snapshots_locked(db: Session, acc: PaperAccount, equity: Decimal | None, c: Decimal, value: Decimal | None, record: bool) -> list[dict[str, Any]]:
    rows = list(db.scalars(select(PaperSnapshot).where(PaperSnapshot.account_id == acc.id).order_by(PaperSnapshot.day)).all())
    if record and equity is not None:
        today = athens_local(utcnow()).date()
        payload = {"equity": _cents(equity), "cash": _cents(c), "value": _cents(value or ZERO)}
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
