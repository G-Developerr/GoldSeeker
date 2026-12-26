# ruff: noqa: E501
"""The larger picture: networks (ecosystems), sectors, ETH against BTC, and how broad a rise is.

Free sources only (DeFiLlama, CoinGecko, Binance's public data). It describes; it enters no score, signal or limit.
Fetching everything takes about two minutes, inside the free limits, so it runs on its own thread after a scan
or when the page finds it old; the page always shows the last complete reading with its time. What a source did
not say stays unknown.
"""

from __future__ import annotations

import logging
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import session_factory, utcnow
from app.models import AssetAssessment, MarketPicture, ResearchCycle
from app.providers.base import ProviderError, time_of_reading
from app.providers.binance import Binance
from app.providers.coingecko import CoinGecko, MarketRow
from app.providers.defillama import Activity, ChainSize, DefiLlama
from app.providers.futures import BinanceFutures, KrakenFutures
from app.services import jobs
from app.services.indicators import ema

log = logging.getLogger("goldseeker.landscape")

FRESH_FOR = timedelta(hours=12)
FUNDING_FRESH = timedelta(hours=3)  # it is paid every few hours
RETRY_AFTER = timedelta(hours=1)
CHAINS = 10  # the largest; Ethereum and Solana are always among those shown
ALWAYS = ("Ethereum", "Solana")
GROWTH_PCT = 5.0  # less than this either way is called steady
MIN_COINS = 5
SECTOR_COINS = 100
MIN_VOLUME_EUR = 100_000  # a coin nobody trades has no real price

# CoinGecko category -> what the owner reads.
SECTORS: dict[str, str] = {
    "layer-1": "Βασικά δίκτυα (Layer 1)",
    "layer-2": "Δίκτυα δεύτερου επιπέδου (Layer 2)",
    "decentralized-finance-defi": "DeFi",
    "decentralized-exchange": "Αποκεντρωμένα ανταλλακτήρια (DEX)",
    "lending-borrowing": "Δανεισμός",
    "decentralized-perpetuals": "Παράγωγα on-chain (Perpetuals)",
    "real-world-assets-rwa": "Πραγματικά στοιχεία (RWA)",
    "artificial-intelligence": "Τεχνητή νοημοσύνη",
    "meme-token": "Meme",
    "gaming": "Παιχνίδια",
    "depin": "Υποδομές DePIN",
    "privacy-coins": "Ιδιωτικότητα",
    "oracle": "Oracles",
    "exchange-based-tokens": "Tokens ανταλλακτηρίων",
}


@dataclass
class Sources:
    llama: DefiLlama
    gecko: CoinGecko
    binance: Binance
    kraken_futures: KrakenFutures
    binance_futures: BinanceFutures

    def close(self) -> None:
        for p in (self.llama, self.gecko, self.binance, self.kraken_futures, self.binance_futures):
            p.close()


SourcesFactory = Callable[[], Sources]


def default_sources() -> Sources:
    from app.core.config import get_settings
    from app.providers.registry import record_status

    # Slower than the free limit: a scan may be asking CoinGecko at the same time, and nobody is waiting here.
    gecko = CoinGecko(api_key=get_settings().coingecko_api_key or None, on_status=record_status, requests_per_second=0.12)
    return Sources(
        DefiLlama(on_status=record_status), gecko, Binance(on_status=record_status),
        KrakenFutures(on_status=record_status), BinanceFutures(on_status=record_status),
    )  # fmt: skip


def pct(now: float | None, before: float | None) -> float | None:
    return round((now / before - 1) * 100, 1) if now is not None and before else None


# ---------------------------------------------------------------- networks


def _at(history: list[tuple[datetime, float]], when: datetime) -> float | None:
    """The reading of that day; None when the source has a hole there."""
    near = [(abs(at - when), tvl) for at, tvl in history if abs(at - when) <= timedelta(days=2)]
    return min(near)[1] if near else None


def _trend(*changes: float | None) -> str | None:
    """Only when every measure is known: they agree, or they do not."""
    if any(c is None for c in changes):
        return None
    if all(c > GROWTH_PCT for c in changes if c is not None):
        return "growing"
    if all(c < -GROWTH_PCT for c in changes if c is not None):
        return "shrinking"
    return "steady" if all(abs(c) <= GROWTH_PCT for c in changes if c is not None) else "mixed"


def networks(src: Sources, now: datetime) -> list[dict[str, Any]]:
    every = src.llama.chains()
    chosen = every[:CHAINS] + [c for c in every[CHAINS:] if c.name in ALWAYS]
    out = [_network(src, c, now) for c in chosen]
    if all(n["tvl_30d_pct"] is None and n["volume_30d_pct"] is None for n in out):
        raise ProviderError("only the list of networks answered")  # the last full picture stays, and it is asked again soon
    return out


def _network(src: Sources, c: ChainSize, now: datetime) -> dict[str, Any]:
    def ask(get: Callable[[], Any], otherwise: Any) -> Any:
        try:
            return get()
        except ProviderError:
            return otherwise

    unknown = Activity(None, None, None)
    history = ask(lambda: src.llama.chain_history(c.name), [])
    volume = ask(lambda: src.llama.chain_activity(c.name, "dexs"), unknown)
    fees = ask(lambda: src.llama.chain_activity(c.name, "fees"), unknown)
    tvl_30 = pct(c.tvl, _at(history, now - timedelta(days=30)))
    volume_30, fees_30 = pct(volume.month, volume.month_before), pct(fees.month, fees.month_before)
    return {
        "name": c.name, "coin_id": c.coin_id, "tvl_usd": c.tvl, "tvl_7d_pct": pct(c.tvl, _at(history, now - timedelta(days=7))),
        "tvl_30d_pct": tvl_30, "volume_30d_usd": volume.month, "volume_30d_pct": volume_30,
        "fees_30d_usd": fees.month, "fees_30d_pct": fees_30, "trend": _trend(tvl_30, volume_30, fees_30),
        "history": [round(tvl) for _, tvl in history[-90:]],
    }  # fmt: skip


# ---------------------------------------------------------------- sectors


def _weighted(rows: list[MarketRow], change: Callable[[MarketRow], float | None]) -> float | None:
    """The change of the whole sector's value, from coins whose change is known."""
    now = before = 0.0
    for r in rows:
        c = change(r)
        if c is None or c <= -100 or not r.market_cap_eur:
            continue
        now += r.market_cap_eur
        before += r.market_cap_eur / (1 + c / 100)
    return pct(now, before)


def sector(key: str, rows: list[MarketRow]) -> dict[str, Any] | None:
    """Without Bitcoin: with it, "Layer 1" would only repeat Bitcoin's own change."""
    rows = [r for r in rows if r.coingecko_id != "bitcoin" and r.market_cap_eur and (r.volume_24h_eur or 0) >= MIN_VOLUME_EUR]
    week = [r.change_7d_pct for r in rows if r.change_7d_pct is not None]
    if len(week) < MIN_COINS:
        return None
    best = sorted((r for r in rows[:30] if (r.change_30d_pct or 0) > 0), key=lambda r: -(r.change_30d_pct or 0))[:3]
    return {
        "key": key, "coins": len(rows), "cap_eur": sum(r.market_cap_eur or 0 for r in rows),
        "change_24h_pct": _weighted(rows, lambda r: r.change_24h_pct), "change_7d_pct": _weighted(rows, lambda r: r.change_7d_pct),
        "change_30d_pct": _weighted(rows, lambda r: r.change_30d_pct), "median_7d_pct": round(statistics.median(week), 1),
        "rising_7d": sum(c > 0 for c in week), "counted_7d": len(week),
        "best": [{"id": r.coingecko_id, "symbol": r.symbol, "change_30d_pct": round(r.change_30d_pct or 0, 1)} for r in best],
    }  # fmt: skip


def sectors(src: Sources, _: datetime) -> list[dict[str, Any]]:
    out = []
    for key in SECTORS:
        try:
            rows, _at_ = src.gecko.markets(per_page=SECTOR_COINS, sector=key)
        except ProviderError:
            continue  # the page says how many are missing
        if (s := sector(key, rows)) is not None:
            out.append(s)
    if not out:
        raise ProviderError("no sector answered")
    return out


# ---------------------------------------------------------------- ETH against BTC


def eth_btc(src: Sources, _: datetime) -> dict[str, Any]:
    closes = [c.close for c in src.binance.klines("ETHBTC", "1d", 400)]
    if len(closes) < 200:
        raise ProviderError("not enough ETHBTC history")
    trend = ema(closes, 200)[-1]
    now = closes[-1]
    return {
        "ratio": now, "above_ema200": now > trend if trend else None,
        **{f"change_{n}d_pct": pct(now, closes[-1 - n]) for n in (7, 30, 90)},
        "low_1y": min(closes[-365:]), "high_1y": max(closes[-365:]), "history": closes[-180:],
    }  # fmt: skip


def breadth(db: Session) -> dict[str, Any] | None:
    """From our own last scan: how many analysed coins did better than Bitcoin in 30 days."""
    c = db.scalar(select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial"))).order_by(ResearchCycle.id.desc()).limit(1))
    if c is None:
        return None
    rows = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == c.id, AssetAssessment.stage != "filtered")).all()
    month = {a.coingecko_id: (a.technical or {}).get("change_30d_pct") for a in rows}
    btc = month.pop("bitcoin", None)
    others = [m for m in month.values() if m is not None]
    if btc is None or len(others) < MIN_COINS:
        return None
    return {"beat_btc": sum(m > btc for m in others), "coins": len(others), "btc_30d_pct": round(btc, 1), "scanned_at": c.started_at}


# ---------------------------------------------------------------- futures


def futures(src: Sources, _: datetime) -> dict[str, dict[str, Any]]:
    """Ticker -> what each exchange says. Which coin the ticker means is checked later, against its price."""
    out: dict[str, dict[str, Any]] = {}
    failed = 0
    for name, ask in (("kraken", src.kraken_futures.perpetuals), ("binance", src.binance_futures.perpetuals)):
        try:
            for p in ask():
                out.setdefault(p.base, {})[name] = {"mark_usd": p.mark_usd, "funding_8h_pct": p.funding_8h_pct, "open_usd": p.open_usd}
        except ProviderError:
            failed += 1
    if failed == 2:
        raise ProviderError("no futures exchange answered")
    return out


SAME_COIN = 0.10  # a ticker whose price is further away than this belongs to another coin


def price_usd(db: Session, a: AssetAssessment) -> float | None:
    """Our own price in dollars, with the rate the same scan measured on Bitcoin's pair."""
    btc = select(AssetAssessment).where(AssetAssessment.cycle_id == a.cycle_id, AssetAssessment.coingecko_id == "bitcoin").limit(1)
    for one in (a, db.scalar(btc)):
        t = (one.technical or {}) if one else {}
        if t.get("quote") in ("USDT", "USDC") and t.get("eur_per_quote") and a.price_eur:
            return float(a.price_eur) / float(t["eur_per_quote"])
    return None


def funding_of(db: Session, symbol: str, price_usd: float | None) -> dict[str, Any] | None:
    """None when no exchange has it, or when its price shows another coin behind the same ticker."""
    row = db.get(MarketPicture, "futures")
    found = (row.data or {}).get(symbol.upper()) if row else None
    if not row or not found or not price_usd or row.retrieved_at is None or utcnow() - row.retrieved_at > timedelta(days=1):
        return None
    same = {k: v for k, v in found.items() if abs(v["mark_usd"] / price_usd - 1) <= SAME_COIN}
    rates = [v["funding_8h_pct"] for v in same.values() if v["funding_8h_pct"] is not None]
    if not rates:
        return None
    mean = sum(rates) / len(rates)
    # 0,01 % per 8 hours is the exchanges' own resting level.
    side = "buyers" if mean >= 0.03 else "sellers" if mean <= -0.01 else "even"
    return {
        "exchanges": [{"name": k.capitalize(), "funding_8h_pct": round(v["funding_8h_pct"], 4) if v["funding_8h_pct"] is not None else None, "open_usd": v["open_usd"]} for k, v in same.items()],
        "crowded": side, "retrieved_at": row.retrieved_at,
    }  # fmt: skip


# ---------------------------------------------------------------- keeping it

PICTURES: dict[str, Callable[[Sources, datetime], Any]] = {"networks": networks, "sectors": sectors, "eth_btc": eth_btc, "futures": futures}


def _due(key: str, row: MarketPicture | None, now: datetime) -> bool:
    if row is None:
        return True
    if row.error:
        return now - row.attempted_at >= RETRY_AFTER
    return row.retrieved_at is None or now - row.retrieved_at >= (FUNDING_FRESH if key == "futures" else FRESH_FOR)


def due(db: Session, now: datetime | None = None) -> list[str]:
    return [k for k in PICTURES if _due(k, db.get(MarketPicture, k), now or utcnow())]


def refresh(db: Session, factory: SourcesFactory = default_sources, force: bool = False) -> int:
    """Fetches what is old. A part that fails keeps its last good reading, with its time."""
    now = utcnow()
    keys = list(PICTURES) if force else due(db, now)
    if not keys:
        return 0
    src = factory()
    done = 0
    try:
        for key in keys:
            data, error = None, None
            with time_of_reading() as read_at:
                try:
                    data = PICTURES[key](src, now)
                except ProviderError as e:
                    error = type(e).__name__
                    log.warning("Market picture %s failed: %s", key, e)
            row = db.get(MarketPicture, key) or MarketPicture(key=key)
            row.attempted_at, row.error = now, error
            if data is not None:
                row.data, row.retrieved_at = data, read_at(now)
                done += 1
            db.add(row)
            db.commit()
    finally:
        src.close()
    return done


_running = threading.Lock()


def refreshing() -> bool:
    return _running.locked()


def refresh_in_background(force: bool = False, factory: SourcesFactory = default_sources) -> threading.Thread | None:
    """None when one is already on its way."""
    if not _running.acquire(blocking=False):
        return None

    def work() -> None:
        try:
            with session_factory()() as db:
                jobs.run(db, "landscape", refresh, factory, force)
        finally:
            _running.release()

    t = threading.Thread(target=work, name="landscape", daemon=True)
    t.start()
    return t


def view(db: Session) -> dict[str, Any]:
    now = utcnow()
    out: dict[str, Any] = {"refreshing": refreshing(), "breadth": breadth(db), "sector_names": SECTORS}
    latest = db.scalar(select(ResearchCycle.id).where(ResearchCycle.status.in_(("completed", "partial"))).order_by(ResearchCycle.id.desc()).limit(1))
    for key in ("networks", "sectors", "eth_btc"):
        row = db.get(MarketPicture, key)
        out[key] = {
            "data": row.data if row else None, "retrieved_at": row.retrieved_at if row else None,
            "failed": bool(row and row.error), "old": bool(row and row.retrieved_at and now - row.retrieved_at > 2 * FRESH_FOR),
        }  # fmt: skip
    ids = {n["coin_id"] for n in out["networks"]["data"] or [] if n["coin_id"]} | {b["id"] for s in out["sectors"]["data"] or [] for b in s["best"]}
    known = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == latest, AssetAssessment.coingecko_id.in_(ids))).all() if latest else []
    # Only coins of the last scan have a page to open.
    out["coins"] = {a.coingecko_id: {"symbol": a.symbol, "change_7d_pct": a.change_7d_pct} for a in known}
    return out
