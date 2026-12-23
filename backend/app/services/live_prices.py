"""Fresh prices, every few minutes, for the coins the owner holds or follows.

The research cycle runs every three hours. Between two cycles only these few coins are asked for,
in one request to Binance's public data (free, no key, nothing about the owner in it).
Kept in memory only: after a restart the last cycle's prices count until the next check.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AssetAssessment
from app.providers.base import ProviderDataError, ProviderRefused, ProviderUnavailable
from app.services import history

log = logging.getLogger("goldseeker.live_prices")

CHECK_EVERY = timedelta(minutes=5)
# A move this big since the last known price must show in two checks in a row before it counts:
# one odd trade, or a renamed pair, is not a crash.
ODD_MOVE = 0.30
ODD_SAME = 0.10
OTHER_COIN = "price_mismatch"  # the pair belongs to another coin with the same ticker


@dataclass(frozen=True)
class Live:
    price_eur: float
    at: datetime


_lock = threading.Lock()
_kept: dict[str, Live] = {}
_odd: dict[str, float] = {}


def reset() -> None:
    with _lock:
        _kept.clear()
        _odd.clear()


def newest(coingecko_id: str | None, than: datetime | None = None) -> Live | None:
    """The last checked price, when it is newer than `than` (the time of the cycle's price)."""
    with _lock:
        live = _kept.get(coingecko_id or "")
    return live if live and (than is None or live.at > than) else None


def of(a: AssetAssessment) -> tuple[float | None, datetime | None]:
    """(price, when) of a researched coin now: the five-minute check when it is newer than the research."""
    live = newest(a.coingecko_id, a.price_retrieved_at)
    return (live.price_eur, live.at) if live else (a.price_eur, a.price_retrieved_at)


def pair_of(db: Session, coingecko_id: str) -> tuple[str, str] | None:
    """(Binance pair, symbol) that the research matched to this coin; never the pair of another coin
    behind the same ticker.

    The newest research that could compare the two prices decides: when it found another coin there is no
    pair, whatever an older one said. A pair that was only written down, without that comparison, does not
    count: its price could be anything, and one wrong price in the portfolio freezes the buys for good."""
    rows = db.execute(
        select(AssetAssessment.candle_pair, AssetAssessment.symbol, AssetAssessment.reasons,
               AssetAssessment.technical["eur_per_quote"].as_float())
        .where(AssetAssessment.coingecko_id == coingecko_id)
        .order_by(AssetAssessment.cycle_id.desc())
        .limit(200)
    )
    for pair, symbol, reasons, rate in rows:
        if OTHER_COIN in (reasons or []):
            return None
        if pair and rate:
            return pair, symbol
    return None


def _ask(src: Any, pairs: list[str]) -> dict[str, float]:
    """One request for all; one by one when the exchange refuses the list (a pair was removed), not when it
    does not answer at all: asking each pair again would hold up everything else for minutes."""
    many = getattr(src, "prices", None)
    if many is not None:
        try:
            return dict(many(pairs))
        except (ProviderRefused, ProviderDataError):
            log.info("The list of pairs was refused; asking one by one")
    out = {}
    for p in pairs:
        price = src.price(p)
        if price:
            out[p] = price
    return out


def refresh(db: Session, coins: Iterable[str], src: Any, known: dict[str, float], now: datetime) -> int:
    """Asks for the coins and keeps what was found. `known` = the last price of each in euro.
    Returns how many have a fresh price. Raises when the exchange does not answer at all."""
    pairs = {c: found[0] for c in sorted(set(coins)) if (found := pair_of(db, c))}
    if not pairs:
        return 0
    wanted = sorted({*pairs.values(), history.EURUSDT})
    got = _ask(src, wanted)
    if not got:
        raise ProviderUnavailable("Η Binance δεν απάντησε για καμία τιμή")
    eurusdt = got.get(history.EURUSDT)
    fresh = 0
    for coin, pair in pairs.items():
        price, quote = got.get(pair), history.quote_of(pair)
        rate = 1.0 if quote == "EUR" else (1 / eurusdt if eurusdt and quote in history.USD_QUOTES else None)
        if not price or rate is None:
            continue
        eur = price * rate
        before = known.get(coin)
        with _lock:
            if before and abs(eur / before - 1) > ODD_MOVE:
                first = _odd.get(coin)
                _odd[coin] = eur
                if not first or abs(eur / first - 1) > ODD_SAME:
                    continue
            _odd.pop(coin, None)
            _kept[coin] = Live(eur, now)
        fresh += 1
    return fresh
