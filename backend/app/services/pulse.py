# ruff: noqa: E501
"""The owner's own coins, between two scans: their picture every hour, big moves and broken levels at once.

Every hour the technical engine reads the candles of these few coins again (Binance, free, no key). Every
five minutes, when `live_prices` brings a price, it is compared with what the last reading knows:

- a big move: more than usual *for this coin*. The bar is 1.5 of its usual days inside one hour (at least
  4 %), or 2.5 of them inside a day (at least 8 %). On a year of data that is three to four a month;
- a broken level: support or resistance from completed days only, so it cannot move with the price it is
  compared with; the price has to be half a usual day beyond it, in two checks in a row.

It is kept in memory: a scan stays the record, and nothing it wrote is touched. Nothing here says buy or sell.
"""

from __future__ import annotations

import logging
import statistics
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.providers.base import ProviderError, ProviderUnavailable
from app.services import history, live_prices
from app.services.technical import analyse, technical_status

log = logging.getLogger("goldseeker.pulse")

EVERY = timedelta(hours=1)
FRESH_FOR = timedelta(hours=2)  # an older reading is not shown and not compared with
HOUR_MOVE, HOUR_DAYS = 4.0, 1.5
DAY_MOVE, DAY_DAYS = 8.0, 2.5
BEYOND = 0.5  # usual days past a level
VOL_DAYS = 90
CONFIRM = timedelta(minutes=12)  # two checks of five minutes


@dataclass(frozen=True)
class Reading:
    symbol: str
    at: datetime
    price_eur: float
    usual_day_pct: float  # how much this coin moves on an ordinary day
    recent: tuple[tuple[datetime, float], ...]  # finished quarters of an hour of the last day, in euro
    support_eur: float | None  # from completed days: what the price is compared with until the next day
    resistance_eur: float | None
    now: dict[str, Any] = field(default_factory=dict)  # the engine's picture with the running day included


@dataclass(frozen=True)
class Event:
    coingecko_id: str
    symbol: str
    kind: str  # move | level
    up: bool
    key: str
    text: str  # no amounts: it may leave the app
    also: tuple[str, ...] = ()  # keys of what this message says too, so that nobody says it again
    again: tuple[str, ...] = ()  # the same, in the words of the digest


_lock = threading.Lock()
_kept: dict[str, Reading] = {}
_beyond: dict[str, tuple[datetime, datetime]] = {}  # first and last check past a level


def reset() -> None:
    with _lock:
        _kept.clear()
        _beyond.clear()


def of(coingecko_id: str | None, now: datetime) -> Reading | None:
    with _lock:
        r = _kept.get(coingecko_id or "")
    return r if r and timedelta(0) <= now - r.at < FRESH_FOR else None


def _eur(v: float | None, rate: float) -> float | None:
    return v * rate if v is not None else None


def read(symbol: str, pair: str, src: Any, rate: float, now: datetime) -> Reading | None:
    """One coin. None when a piece is missing: then its last reading stays until it is too old."""
    daily = src.candles(pair, "1d", now - timedelta(days=365), now)
    done = history.closed_in(daily, "1d", now - timedelta(days=366), now)
    if len(done) < 30 or not daily:
        return None
    quarters = src.candles(pair, "15m", now - timedelta(hours=25, minutes=15), now)
    if not quarters:
        return None
    closes = [c.close for c in done[-VOL_DAYS - 1 :]]
    usual = statistics.pstdev([b / a - 1 for a, b in zip(closes, closes[1:], strict=False)]) * 100
    then, t = analyse(done), analyse(daily, src.candles(pair, "4h", now - timedelta(hours=800), now))
    step = history.INTERVALS["15m"]
    return Reading(
        symbol=symbol, at=now, price_eur=quarters[-1].close * rate, usual_day_pct=usual,
        recent=tuple((c.open_time + step, c.close * rate) for c in quarters if c.open_time + step <= now),
        support_eur=_eur(then.support, rate), resistance_eur=_eur(then.resistance, rate),
        now={
            "sufficient_data": t.sufficient_data, "status": technical_status(t), "score": t.score, "rsi_14": t.rsi_14,
            "support_eur": _eur(t.support, rate), "resistance_eur": _eur(t.resistance, rate),
            "above_ema200": t.price > t.ema_200 if t.price and t.ema_200 else None, "change_30d_pct": t.change_30d_pct,
        },
    )  # fmt: skip


def refresh(db: Session, coins: Iterable[str], src: Any, now: datetime) -> int:
    pairs = {c: found for c in coins if (found := live_prices.pair_of(db, c))}
    if not pairs:
        return 0
    eurusdt = src.price(history.EURUSDT)
    if eurusdt is None:  # the real source answers "nothing" instead of raising
        raise ProviderUnavailable("Η Binance δεν απάντησε")
    done, failed = 0, None
    for coin, (pair, symbol) in pairs.items():
        quote = history.quote_of(pair)
        rate = 1.0 if quote == "EUR" else (1 / eurusdt if eurusdt and quote in history.USD_QUOTES else None)
        try:
            got = read(symbol, pair, src, rate, now) if rate else None
        except ProviderError as e:  # one pair that does not answer must not hide the others
            got, failed = None, e
        if got is not None:
            with _lock:
                _kept[coin] = got
            done += 1
    with _lock:
        for gone in set(_kept) - set(pairs):
            _kept.pop(gone)
    if failed and not done:
        raise failed
    return done


def _price_then(r: Reading, at: datetime) -> float | None:
    """The last known price not later than `at`, when it is at most half an hour older."""
    past = [(t, p) for t, p in r.recent if t <= at]
    return past[-1][1] if past and at - past[-1][0] <= timedelta(minutes=30) else None


def moves(r: Reading, price: float, now: datetime) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for name, back in (("1h", 1), ("24h", 24)):
        then = _price_then(r, now - timedelta(hours=back))
        out[name] = (price / then - 1) * 100 if then else None
    return out


def bars(r: Reading) -> tuple[float, float]:
    """From how many percent a move of one hour, and of one day, is big for this coin."""
    return max(HOUR_MOVE, HOUR_DAYS * r.usual_day_pct), max(DAY_MOVE, DAY_DAYS * r.usual_day_pct)


def _pct(v: float) -> str:
    return f"{v:+.1f}%".replace(".", ",").replace("-", "−")


def events(coin: str, now: datetime) -> list[Event]:
    """What just happened to this coin, from the newest price. The keys say when it is the same event again."""
    r = of(coin, now)
    live = live_prices.newest(coin)
    if r is None or live is None or now - live.at > live_prices.CHECK_EVERY * 2:
        return []
    price, out = live.price_eur, []
    got = moves(r, price, now)
    hour, day = bars(r)
    for name, bar, words in (("1h", hour, "την τελευταία ώρα"), ("24h", day, "σε 24 ώρες")):
        move = got[name]
        if move is not None and abs(move) >= bar:
            side = "up" if move > 0 else "down"  # twice the bar is news again
            also, again = (), ()
            whole = got["24h"]
            if name == "1h" and whole is not None and whole * move > 0 and (step := int(abs(whole) / day + 0.25)):
                also = (f"move:{coin}:24h:{side}:{step}",)  # the same fall, seen from yesterday
                again = (f"{_pct(whole)} σε 24 ώρες",)
            out.append(Event(coin, r.symbol, "move", move > 0, f"move:{coin}:{name}:{side}:{int(abs(move) / bar)}", f"{_pct(move)} {words}", also, again))
            break  # one sentence about one move
    margin = BEYOND * r.usual_day_pct / 100
    for side, level, words in (("down", r.support_eur, "έσπασε προς τα κάτω τη στήριξή του"), ("up", r.resistance_eur, "ξεπέρασε την αντίστασή του")):
        key = f"level:{coin}:{side}"
        past = bool(level) and (price < level * (1 - margin) if side == "down" else price > level * (1 + margin))  # type: ignore[operator]
        with _lock:
            seen = _beyond.get(key)
            if not past:
                _beyond.pop(key, None)
                continue
            near = seen is not None and now - seen[1] <= CONFIRM
            first = seen[0] if seen and near else now
            _beyond[key] = (first, now)
            again = first < now  # the same check asked for twice (two owners) is still one check
        if again:
            out.append(Event(coin, r.symbol, "level", side == "up", f"{key}:{level:.6g}", words))
    return out


SAME_LEVEL = 0.02


def said(key: str, told: Iterable[str]) -> bool:
    """Is this event one that was already told? A move that fades is not news, one that doubles is. A level is
    news once; the next one, lower in a fall or higher in a rise, is news again."""
    *what, now = key.split(":")
    for t in told:
        *before, then = t.split(":")
        if t == key or t == ":".join(what):  # the second: written before 0.30, without the level
            return True
        if before != what:
            continue
        if what[0] == "move" and int(then) >= int(now):
            return True
        if what[0] == "level":
            old, new = float(then), float(now)
            if (new >= old * (1 - SAME_LEVEL)) if what[-1] == "down" else (new <= old * (1 + SAME_LEVEL)):
                return True
    return False
