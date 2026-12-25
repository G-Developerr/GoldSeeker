"""Research cycle — the scanning funnel.

1. Universe: top assets by market cap (CoinGecko, EUR prices).
2. Filters: stablecoins, wrapped tokens, size, liquidity, manipulation signs, stale data,
   availability on the owner's venue(s).
3. Deep analysis (capped): daily + 4h candles from Binance -> deterministic technicals.
4. Live spread check for the best few.
5. Multi-factor evaluation (Phase 4): technical, liquidity, fundamentals, news, market climate,
   with risk vetoes. Only then may an asset become POTENTIAL OPPORTUNITY or STRONG RESEARCH
   CANDIDATE; a veto removes it from the candidates.
6. Candidates: at most N; zero is valid.
The owner's own coins (services/own_coins.py) are analysed in every scan too, whatever the filters say,
so that they can be followed. That never makes one a candidate and never moves a market figure.
Every asset's outcome is stored (immutable). Candidates are written to the signal ledger.

Failures never produce made-up results: missing sources become data warnings and lower
the data-quality score; without a universe the cycle fails openly.
"""

from __future__ import annotations

import logging
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.agents import deterministic_summary, market_regime, narrate
from app.ai.llm import LLMProvider
from app.core.db import utcnow
from app.models import (
    AssetAssessment,
    AssetFundamentals,
    AssetPriceHistory,
    ResearchCycle,
    SignalLedgerEntry,
    Venue,
)
from app.providers.base import ProviderError
from app.providers.coingecko import MarketRow
from app.providers.registry import Providers
from app.services import flows, own_coins, rule, scoring
from app.services import fundamentals as fundamentals_svc
from app.services import listings as listing_svc
from app.services import news as news_svc
from app.services.correlation import contiguous_closes
from app.services.filters import FilterConfig, reject_reasons
from app.services.technical import TechnicalAssessment, analyse, technical_status
from app.services.venues import get_mode

log = logging.getLogger(__name__)

ENGINE_VERSION = "4.0.0"
PRICE_HISTORY_DAYS = 120
NEWS_FRESH_FOR = timedelta(hours=24)
MAX_PRICE_AGE = timedelta(minutes=30)
STALE_LOCK = timedelta(minutes=30)
PAIR_QUOTES = ("USDT", "USDC", "FDUSD", "EUR")
MAX_SPREAD_PCT = 0.5
ALWAYS_ANALYSE = {"BTC", "ETH"}  # needed for the market regime
# Annualised volatility below this means the price is pegged (a stablecoin under any name).
PEGGED_MAX_VOLATILITY_PCT = 5.0
# New candidates only while Bitcoin's last daily close is above its EMA200 (services/rule.py).
# Unknown Bitcoin data counts as "no": the reason is recorded on every asset held back.
TREND_REASON = {"below": "btc_below_ema200", "unknown": "btc_trend_unknown"}
LISTING_MAX_AGE = timedelta(hours=24)
# CoinGecko EUR price vs Binance price converted at the market FX rate: beyond this
# relative gap the two sources are not describing the same coin (or one is stale).
PRICE_MISMATCH_TOLERANCE = 0.08
FX_MIN_SAMPLES = 3
OWN = "own_coin"  # on a filtered row: analysed all the same, because it is the owner's
NOTHING_TO_ANALYSE = {"stablecoin", "missing_data"}


class CycleAlreadyRunning(Exception):
    pass


class CycleLostLock(Exception):
    """Another process marked this cycle as no longer running; stop without writing."""


@dataclass
class CycleConfig:
    universe_pages: int = 1
    max_deep: int = 40
    max_candidates: int = 10
    filters: FilterConfig = FilterConfig()


def release_stale(db: Session) -> None:
    """A cycle without a heartbeat for 30 minutes stopped with its process. It ended at its last
    heartbeat, so the scheduler's retry after a failure counts from there."""
    now = utcnow()
    for c in db.scalars(select(ResearchCycle).where(ResearchCycle.status == "running")):
        if now - c.heartbeat_at > STALE_LOCK:
            c.status = "failed"
            c.finished_at = c.heartbeat_at
            c.error = "Διακόπηκε (κανένα σημάδι λειτουργίας για 30 λεπτά)"
    db.commit()


def release_interrupted(db: Session) -> None:
    """At startup: a cycle still marked as running belongs to a process that is gone (computer turned
    off, app closed completely). It ended at its last heartbeat and is retried like any failure."""
    for c in db.scalars(select(ResearchCycle).where(ResearchCycle.status == "running")):
        c.status, c.finished_at = "failed", c.heartbeat_at
        c.error = "Διακόπηκε: η εφαρμογή ή ο υπολογιστής έκλεισε πριν τελειώσει"
    db.commit()


def running(db: Session) -> ResearchCycle | None:
    return db.scalar(select(ResearchCycle).where(ResearchCycle.status == "running").limit(1))


def start_cycle(db: Session, trigger: str) -> ResearchCycle:
    """Create a running cycle, refusing to overlap with another one."""
    release_stale(db)
    if db.scalar(select(ResearchCycle).where(ResearchCycle.status == "running")):
        raise CycleAlreadyRunning("A research cycle is already running")
    active = db.scalar(select(Venue).where(Venue.is_active.is_(True)))
    c = ResearchCycle(
        trigger=trigger,
        engine_version=ENGINE_VERSION,
        venue_key=active.key if active else None,
        venue_mode=get_mode(db),
    )
    db.add(c)
    try:
        db.commit()
    except IntegrityError as e:  # a concurrent start won the race (one running cycle at most)
        db.rollback()
        raise CycleAlreadyRunning("A research cycle is already running") from e
    return c


def cycle_venue_keys(db: Session, cycle: ResearchCycle) -> list[str]:
    """Venues the owner may buy on in this cycle (per the venue mode)."""
    if cycle.venue_mode == "cheapest_enabled":
        return [v.key for v in db.scalars(select(Venue).where(Venue.enabled.is_(True)))]
    return [cycle.venue_key] if cycle.venue_key else []


class VenueAvailability:
    """Is an asset buyable on the owner's venue(s)? True / False / None (unknown).

    A symbol in any known list is available. A symbol in none of them is only
    "unavailable" when every venue's list is known; otherwise it is unknown.
    """

    def __init__(self, known: set[str], any_unknown: bool) -> None:
        self.known, self.any_unknown = known, any_unknown

    def __call__(self, symbol: str) -> bool | None:
        if symbol in self.known:
            return True
        return None if self.any_unknown else False


def _target_listing(db: Session, cycle: ResearchCycle) -> tuple[VenueAvailability, list[str]]:
    warnings: list[str] = []
    keys = cycle_venue_keys(db, cycle)
    union: set[str] = set()
    unknown = []
    for k in keys:
        s = listing_svc.get_listed(db, k)
        if s is None:
            unknown.append(k)
        else:
            union |= s
    if unknown:
        warnings.append(f"venue_listing_unknown:{','.join(unknown)}")
    return VenueAvailability(union, any_unknown=bool(unknown) or not keys), warnings


def _best_pairs(providers: Providers) -> tuple[dict[str, str], dict[str, str]]:
    """(base symbol -> Binance pair, pair -> quote), preferring the most liquid quotes."""
    rank = {q: i for i, q in enumerate(PAIR_QUOTES)}
    best: dict[str, tuple[int, str, str]] = {}
    for p in providers.binance.exchange_info():
        if not p.trading or p.quote not in rank:
            continue
        cur = best.get(p.base)
        if cur is None or rank[p.quote] < cur[0]:
            best[p.base] = (rank[p.quote], p.symbol, p.quote)
    return {b: sym for b, (_, sym, _) in best.items()}, {sym: q for _, sym, q in best.values()}


def _quote_group(quote: str) -> str:
    return "EUR" if quote == "EUR" else "USD"  # USDT, USDC, FDUSD trade within a fraction of a cent


def _fx_reference(
    fetched: list[tuple[MarketRow, bool | None, str, TechnicalAssessment]], pairs_quote: dict[str, str]
) -> dict[str, float | None]:
    """EUR per unit of quote currency, from the median across assets (needs >= 3 samples)."""
    ratios: dict[str, list[float]] = {"USD": [], "EUR": []}
    for row, _, pair, ta in fetched:
        if _pegged(ta):
            continue
        if row.price_eur and ta.price:
            ratios[_quote_group(pairs_quote[pair])].append(row.price_eur / ta.price)
    out: dict[str, float | None] = {}
    for group, vals in ratios.items():
        out[group] = statistics.median(vals) if len(vals) >= FX_MIN_SAMPLES else None
    if out["EUR"] is None:
        out["EUR"] = 1.0  # an EUR pair is already in euros
    return out


def _pegged(ta: TechnicalAssessment) -> bool:
    calm = ta.volatility_annual_pct
    return bool(ta.sufficient_data and calm is not None and calm < PEGGED_MAX_VOLATILITY_PCT)


def _round_price(v: float) -> float:
    return round(v, 8 if abs(v) < 1 else 4)


def _assessment(
    cycle: ResearchCycle,
    row: MarketRow,
    retrieved_at,
    stage: str,
    reasons: list[str],
    venue_available: bool | None,
    **kw: Any,
) -> AssetAssessment:
    return AssetAssessment(
        cycle_id=cycle.id,
        coingecko_id=row.coingecko_id,
        symbol=row.symbol,
        name=row.name,
        rank=row.rank,
        stage=stage,
        reasons=reasons,
        price_eur=row.price_eur,
        market_cap_eur=row.market_cap_eur,
        volume_24h_eur=row.volume_24h_eur,
        change_24h_pct=row.change_24h_pct,
        change_7d_pct=row.change_7d_pct,
        price_retrieved_at=retrieved_at,
        venue_available=venue_available,
        **kw,
    )


def record_price_history(db: Session, hist: dict[str, tuple[str, Any, list[float]]]) -> None:
    """Replace the cached daily closes of the analysed assets (for correlations). Flush only."""
    now = utcnow()
    rows = {
        r.coingecko_id: r
        for r in db.scalars(select(AssetPriceHistory).where(AssetPriceHistory.coingecko_id.in_(list(hist))))
    }
    for cid, (symbol, last_day, closes) in hist.items():
        r = rows.get(cid)
        if r is None:
            r = AssetPriceHistory(coingecko_id=cid)
            db.add(r)
        r.symbol, r.last_day, r.closes, r.updated_at = symbol, last_day, closes, now
    db.flush()


def _fundamental_flags(
    db: Session, coingecko_id: str, phase3: fundamentals_svc.Phase3Factory | None
) -> tuple[list[dict[str, str]] | None, list[str]]:
    """Non-news red flags of an asset, or None when its fundamentals are unknown."""
    try:
        if phase3 is not None:
            row = fundamentals_svc.get_or_refresh(db, coingecko_id, phase3)
        else:
            row = db.get(AssetFundamentals, coingecko_id)
    except Exception:  # noqa: BLE001 - unknown fundamentals, never a crash
        db.rollback()
        log.warning("Fundamentals unavailable for %s", coingecko_id, exc_info=True)
        return None, []
    if row is None or not (row.data or {}).get("detail"):
        return None, []
    flags = [f for f in fundamentals_svc.view(db, row)["red_flags"] if not f["code"].startswith("news_")]
    # A source that never answered could hide a red flag, so the factor is unknown, not "clean".
    # A veto that is already known still applies.
    vetoed = any(f["code"] in scoring.FUNDAMENTAL_VETOES for f in flags)
    if fundamentals_svc.unknown_sources(row) and not vetoed:
        return None, list(row.errors or [])
    return flags, list(row.errors or [])


class PricesTooOld(RuntimeError):
    """The computer slept in the middle of a scan: its prices and its candles are hours apart."""


def _still_fresh(retrieved_at: datetime) -> None:
    if utcnow() - retrieved_at > MAX_PRICE_AGE:
        raise PricesTooOld


def _own_coins(db: Session) -> list[str]:
    try:
        return own_coins.to_analyse(db)
    except Exception:  # noqa: BLE001 - the scan of the market goes on without them
        db.rollback()
        log.warning("Could not read the owner's coins", exc_info=True)
        return []


def _follow(
    db: Session, a: AssetAssessment, spread: float | None, regime: str, weights: dict[str, int]
) -> None:
    """The multi-factor picture of one of the owner's coins, for information.

    It may only make the status more careful: an upgrade belongs to the candidates of the rule."""
    f_flags, f_errors = _fundamental_flags(db, a.coingecko_id, None)  # stored ones: refreshed after each scan
    ev = scoring.evaluate(
        technical_status=a.status, technical_score=a.technical_score,
        technical_flags=list((a.technical or {}).get("flags") or []), volume_24h_eur=a.volume_24h_eur,
        spread_pct=spread, data_quality=a.data_quality,
        venue_available=a.venue_available or None,  # bought elsewhere is no danger; the row says it already
        regime=regime, fundamentals_flags=f_flags, news_flags=_own_news_flags(db, a.symbol, a.name),
        weights=weights, max_spread_pct=MAX_SPREAD_PCT,
    )
    # The technical status has already weighed its own flags: a downtrend is "avoid", not a new danger.
    ev.vetoes = [v for v in ev.vetoes if v != "technical_high_risk"]
    if ev.vetoes:
        a.status = ev.status
    else:
        ev.status, ev.status_reason = a.status or "INSUFFICIENT DATA", "followed"
    a.composite_score = ev.composite
    a.evaluation = {**ev.to_dict(), "fundamentals_errors": f_errors}


def _news_flags(db: Session, symbol: str, name: str) -> list[tuple[str, str]] | None:
    last = news_svc.last_fetch(db)
    if last is None or utcnow() - last > NEWS_FRESH_FOR:
        return None  # headlines not checked recently: unknown, not "no bad news"
    risk = news_svc.recent_risk(db, symbol, name)
    if not risk and not news_svc.recognisable(news_svc.CoinAlias(symbol, name)):
        return None  # we could not have noticed: unknown too
    return [(code, news_svc.RISK_SEVERITY.get(code, "warning")) for code, _ in risk]


def _own_news_flags(db: Session, symbol: str, name: str) -> list[tuple[str, str]] | None:
    """For following a coin: a danger is its own when a title names it. One that was only mentioned in the
    story of another project stays a warning. (A candidate is judged by `_news_flags`, more strictly.)"""
    flags = _news_flags(db, symbol, name)
    alias = news_svc.CoinAlias(symbol, name)
    its_own = {f for _, n in news_svc.recent_risk(db, symbol, name) for f in news_svc.about_coin(n, alias)}
    return flags and [(code, severity if code in its_own else "warning") for code, severity in flags]


# How far the running scan is, for the screen. Kept in memory: it matters only while this process runs it.
_progress: dict[int, dict[str, Any]] = {}


def progress(cycle_id: int | None) -> dict[str, Any] | None:
    return _progress.get(cycle_id) if cycle_id is not None else None


def market_move(rows: Sequence[MarketRow]) -> float | None:
    """What the whole market did in 24 hours, from the coins themselves.

    CoinGecko's own figure for the total is updated apart from the prices: it can say -1,5% on a day that
    nearly every coin rises. The 250 largest are about the whole market.
    """
    now = before = 0.0
    n = 0
    for r in rows:
        if r.market_cap_eur and r.change_24h_pct is not None and r.change_24h_pct > -100:
            now += r.market_cap_eur
            before += r.market_cap_eur / (1 + r.change_24h_pct / 100)
            n += 1
    return round((now / before - 1) * 100, 2) if n >= 50 and before else None


def run_cycle(
    db: Session,
    providers: Providers,
    trigger: str = "manual",
    cfg: CycleConfig | None = None,
    llm: LLMProvider | None = None,
    cycle: ResearchCycle | None = None,
    phase3: fundamentals_svc.Phase3Factory | None = None,
) -> ResearchCycle:
    cfg = cfg or CycleConfig()
    cycle = cycle or start_cycle(db, trigger)
    warnings: list[str] = []

    def beat() -> None:
        """Heartbeat (keeps the lock) and stop if the cycle was released meanwhile."""
        current = db.scalar(select(ResearchCycle.status).where(ResearchCycle.id == cycle.id))
        if current != "running":
            raise CycleLostLock(f"cycle {cycle.id} is {current}")
        cycle.heartbeat_at = utcnow()
        db.commit()

    def at(pct: int, stage: str, detail: str | None = None) -> None:
        _progress.clear()  # one scan at a time
        _progress[cycle.id] = {"pct": pct, "stage": stage, "detail": detail}

    at(2, "market")
    try:
        market: dict[str, Any] = {}
        try:
            g = providers.coingecko.global_market()
            market.update(
                total_market_cap_eur=g.total_market_cap_eur,
                btc_dominance_pct=g.btc_dominance_pct,
                eth_dominance_pct=g.eth_dominance_pct,
                market_cap_change_24h_pct=g.market_cap_change_24h_pct,
                retrieved_at=g.retrieved_at.isoformat(),
            )
        except ProviderError as e:
            warnings.append(f"global_market_unavailable: {e}")
        beat()

        at(6, "coins")
        try:
            rows, retrieved_at = providers.coingecko.markets(pages=cfg.universe_pages)
        except ProviderError as e:
            cycle.status, cycle.error = "failed", f"Η λίστα των νομισμάτων δεν φορτώθηκε: {e}"
            cycle.finished_at = utcnow()
            cycle.data_warnings = warnings
            db.commit()
            return cycle
        cycle.universe_size = len(rows)
        if (moved := market_move(rows)) is not None:
            market["market_cap_change_24h_pct"] = moved
        own = _own_coins(db)
        if missing := [c for c in own if c not in {row.coingecko_id for row in rows}]:
            try:
                rows += providers.coingecko.markets(ids=missing)[0]
            except ProviderError as e:
                warnings.append(f"own_coins_unavailable: {e}")
        try:  # Phase 3 side data (supply history, sparklines): never blocks the cycle
            with db.begin_nested():
                fundamentals_svc.record_market_rows(db, rows)
        except Exception:  # noqa: BLE001
            log.warning("Could not record supply snapshots / sparklines", exc_info=True)
        beat()

        at(14, "filters")
        warnings += listing_svc.refresh_stale(db, providers, cycle_venue_keys(db, cycle), LISTING_MAX_AGE)
        availability, w = _target_listing(db, cycle)
        warnings += w
        try:
            pairs, pairs_quote = _best_pairs(providers)
        except ProviderError as e:
            pairs, pairs_quote = {}, {}
            warnings.append(f"binance_pairs_unavailable: {e}")

        seen: set[str] = set()
        passed: list[tuple[MarketRow, bool | None]] = []
        extra: list[tuple[MarketRow, bool | None, list[str]]] = []  # the owner's, outside the funnel
        for row in rows:
            if row.coingecko_id in seen:
                continue
            seen.add(row.coingecko_id)
            reasons = reject_reasons(row, retrieved_at, cfg.filters)
            avail = availability(row.symbol)
            if avail is False:
                reasons.append("not_on_venue")
            if reasons and not (row.symbol in ALWAYS_ANALYSE and reasons == ["not_on_venue"]):
                if row.coingecko_id in own and not NOTHING_TO_ANALYSE & set(reasons):
                    extra.append((row, avail, reasons))
                else:
                    db.add(_assessment(cycle, row, retrieved_at, "filtered", reasons, avail))
            elif row.coingecko_id in missing:
                extra.append((row, avail, []))  # good enough, but not one of the coins the rule looks at
            else:
                passed.append((row, avail))
        cycle.passed_filters = len(passed)
        beat()

        passed.sort(key=lambda t: (t[0].symbol not in ALWAYS_ANALYSE, -(t[0].volume_24h_eur or 0)))
        deep, rest = passed[: cfg.max_deep], passed[cfg.max_deep :]
        for row, avail in rest:
            if row.coingecko_id in own:
                extra.append((row, avail, []))
                continue
            db.add(_assessment(cycle, row, retrieved_at, "filtered", ["below_analysis_cap"], avail))

        # Pass 1: candles + technicals in the pair's quote currency.
        fetched: list[tuple[MarketRow, bool | None, str, TechnicalAssessment]] = []
        aside = {row.coingecko_id: reasons for row, _, reasons in extra}
        queue = [*deep, *((row, avail) for row, avail, _ in extra)]
        history: dict[str, tuple[str, Any, list[float]]] = {}
        pushes: dict[str, dict[str, Any] | None] = {}
        btc_trend = rule.btc_trend([])
        for i, (row, avail) in enumerate(queue):
            beat()
            at(20 + 60 * i // len(queue), "candles", f"{row.symbol} · {i + 1} από {len(queue)}")
            why = aside.get(row.coingecko_id, [])
            pair = pairs.get(row.symbol)
            if not pair:
                db.add(_assessment(cycle, row, retrieved_at, "filtered", [*why, "no_candle_source"], avail))
                continue
            try:
                daily = providers.binance.klines(pair, "1d", 365)
                h4 = providers.binance.klines(pair, "4h", 200)
            except ProviderError:
                db.add(
                    # No pair is kept: without its candles nobody checked that it is this coin.
                    _assessment(cycle, row, retrieved_at, "filtered", [*why, "candles_unavailable"], avail)
                )
                continue
            ta = analyse(daily, h4)
            done = daily[:-1]  # completed days only
            if row.symbol == "BTC":
                btc_trend = rule.btc_trend([c.close for c in done])
            pushes[row.coingecko_id] = flows.measure(done)
            if len(done) >= 30:
                history[row.coingecko_id] = (
                    row.symbol,
                    done[-1].open_time.date(),
                    contiguous_closes([(c.open_time.date(), c.close) for c in done[-PRICE_HISTORY_DAYS:]]),
                )
            fetched.append((row, avail, pair, ta))

        if history:
            try:
                with db.begin_nested():
                    record_price_history(db, history)
            except Exception:  # noqa: BLE001 - side data, never blocks the cycle
                log.warning("Could not record price history", exc_info=True)

        _still_fresh(retrieved_at)
        # Pass 2: EUR conversion. The median CoinGecko-EUR / Binance-quote ratio is the
        # market FX rate; an asset far from it is a different coin behind the same ticker
        # (or bad data) and is dropped instead of being analysed on the wrong chart.
        at(82, "scoring")
        fx = _fx_reference([f for f in fetched if f[0].coingecko_id not in aside], pairs_quote)
        if fx.get("USD") is None:
            warnings.append("fx_reference_unavailable")
        analysed: list[AssetAssessment] = []
        followed: list[AssetAssessment] = []
        tech_by_symbol: dict[str, dict[str, Any]] = {}
        for row, avail, pair, ta in fetched:
            quote = pairs_quote[pair]
            rate = fx.get(_quote_group(quote))
            if rate is not None and row.price_eur and ta.price:
                if abs(row.price_eur / ta.price / rate - 1) > PRICE_MISMATCH_TOLERANCE:
                    # No pair is kept: it belongs to another coin, and the pair is what later prices use.
                    why = aside.get(row.coingecko_id, [])
                    db.add(_assessment(cycle, row, retrieved_at, "filtered", [*why, "price_mismatch"], avail))
                    continue
            if _pegged(ta):
                # Its pair counts for the live price like every other: only after the check above.
                why, kept = [*aside.get(row.coingecko_id, []), "pegged_price"], {}
                if rate is not None:
                    checked = {"quote": quote, "eur_per_quote": round(rate, 6)}
                    kept = {"candle_pair": pair, "technical": checked}
                db.add(_assessment(cycle, row, retrieved_at, "filtered", why, avail, **kept))
                continue
            status = technical_status(ta)
            quality = 100
            if avail is None:
                quality -= 30
            if ta.candles_daily < 200:
                quality -= 20
            if "global_market_unavailable" in " ".join(warnings):
                quality -= 10
            if not ta.sufficient_data:
                quality -= 40
            if rate is None:
                quality -= 20
            tech = ta.to_dict()
            tech["quote"] = quote
            tech["eur_per_quote"] = round(rate, 6) if rate is not None else None
            for k in ("support", "resistance", "invalidation"):
                v = tech.get(k)
                tech[f"{k}_eur"] = _round_price(v * rate) if v is not None and rate is not None else None
            tech["flow"] = flows.in_eur(pushes.get(row.coingecko_id), rate)
            out_of_funnel = row.coingecko_id in aside
            if out_of_funnel:
                because = [OWN, *aside[row.coingecko_id], *ta.flags]
            else:
                tech_by_symbol[row.symbol] = tech
                because = list(ta.flags) + (["not_on_venue"] if avail is False else [])
            (followed if out_of_funnel else analysed).append(
                _assessment(
                    cycle,
                    row,
                    retrieved_at,
                    "filtered" if out_of_funnel else "analysed",
                    because,
                    avail,
                    candle_pair=pair,
                    technical=tech,
                    # Too little history is unknown, not 0.
                    technical_score=ta.score if ta.sufficient_data else None,
                    data_quality=max(0, quality),
                    status=status,
                )
            )
        cycle.analysed = len(analysed)

        above = [t for t in tech_by_symbol.values() if t.get("sufficient_data") and t.get("ema_50")]
        breadth = (sum(1 for t in above if t["price"] > t["ema_50"]) / len(above) * 100) if above else None
        market["breadth_pct"] = breadth
        market["flow"] = flows.together([t["flow"] for t in tech_by_symbol.values() if t.get("flow")])
        market["regime"] = market_regime(tech_by_symbol.get("BTC"), breadth)
        market["btc_trend"] = btc_trend
        trend_reason = TREND_REASON.get(btc_trend["state"])
        max_candidates = 0 if trend_reason else cfg.max_candidates
        market["candidate_rules"] = {
            "min_score": rule.LIVE_RULE["min_score"],
            "max_candidates": max_candidates,
        }

        # Candidate selection. Every WAIT FOR CONFIRMATION asset that is not published
        # gets the reason why; the best few get a live spread check and the multi-factor
        # evaluation (a veto drops the asset and frees its slot for the next one).
        weights = scoring.get_weights(db)
        market["scoring"] = {"weights": weights, "engine": ENGINE_VERSION}
        final: list[AssetAssessment] = []
        held = 0

        def full_check(a: AssetAssessment) -> scoring.Evaluation | None:
            """Live spread, fundamentals, news and the score of all factors. None when it fails, with the
            reason on the coin."""
            t = a.technical or {}
            try:
                spread = providers.binance.spread_pct(a.candle_pair or "")
            except ProviderError:
                a.reasons = [*a.reasons, "spread_unknown"]
                return None  # liquidity unverified: not published
            if spread is None:  # empty or one-sided order book
                a.reasons, a.status = [*a.reasons, "empty_order_book"], "HIGH RISK"
                return None
            a.technical = {**t, "spread_pct": round(spread, 4)}
            if spread > MAX_SPREAD_PCT:
                a.reasons, a.status = [*a.reasons, "wide_spread"], "HIGH RISK"
                return None
            f_flags, f_errors = _fundamental_flags(db, a.coingecko_id, phase3)
            ev = scoring.evaluate(
                technical_status=a.status,
                technical_score=a.technical_score,
                technical_flags=list(t.get("flags") or []),
                volume_24h_eur=a.volume_24h_eur,
                spread_pct=spread,
                data_quality=a.data_quality,
                venue_available=a.venue_available,
                regime=market["regime"],
                fundamentals_flags=f_flags,
                news_flags=_news_flags(db, a.symbol, a.name),
                weights=weights,
                max_spread_pct=MAX_SPREAD_PCT,
            )
            a.composite_score = ev.composite
            a.evaluation = {**ev.to_dict(), "fundamentals_errors": f_errors}
            if ev.vetoes:
                a.reasons, a.status = [*a.reasons, "risk_veto"], "HIGH RISK"
                return None
            return ev

        for a in sorted(analysed, key=lambda a: (-(a.technical_score or 0), -(a.data_quality or 0))):
            if a.status != "WAIT FOR CONFIRMATION":
                continue
            t = a.technical or {}
            if a.venue_available is False:
                continue  # reason "not_on_venue" already recorded
            if a.price_eur is None:
                a.reasons = [*a.reasons, "missing_data"]
                continue
            if t.get("eur_per_quote") is None:
                a.reasons = [*a.reasons, "fx_unavailable"]
                continue
            if trend_reason:
                # Bitcoin closes the door for all. The best few still get every other check, so that the owner
                # sees what stands behind it: the answer is kept in the evaluation, the coin stays "waiting".
                a.reasons = [*a.reasons, trend_reason]
                if held < cfg.max_candidates:
                    beat()
                    held += full_check(a) is not None
                continue
            if len(final) >= max_candidates:
                a.reasons = [*a.reasons, "below_candidate_cap"]
                continue
            beat()
            ev = full_check(a)
            if ev is None:
                continue
            a.status = ev.status
            final.append(a)

        at(88, "own")
        for a in [*(x for x in analysed if x.coingecko_id in own), *followed]:
            if a.evaluation is not None:
                continue  # it reached the candidates' own check
            beat()
            spread = (a.technical or {}).get("spread_pct")
            if spread is None:
                try:
                    spread = providers.binance.spread_pct(a.candle_pair or "")
                except ProviderError:
                    pass  # unknown: one factor less
                if spread is not None:
                    a.technical = {**(a.technical or {}), "spread_pct": round(spread, 4)}
            _follow(db, a, spread, market["regime"], weights)

        _still_fresh(retrieved_at)
        for i, a in enumerate(final, start=1):
            a.stage, a.rank_in_cycle = "candidate", i
        db.add_all([*analysed, *followed])
        db.flush()

        for a in final:
            t = a.technical or {}
            db.add(
                SignalLedgerEntry(
                    cycle_id=cycle.id,
                    symbol=a.symbol,
                    coingecko_id=a.coingecko_id,
                    venue_key=cycle.venue_key,
                    status=a.status or "",
                    price_eur_at_publication=a.price_eur,
                    price_retrieved_at=a.price_retrieved_at or retrieved_at,
                    technical_score=a.technical_score or 0,
                    support=t.get("support_eur"),
                    resistance=t.get("resistance_eur"),
                    invalidation=t.get("invalidation_eur"),
                    thesis={
                        "components": t.get("components"),
                        "flags": t.get("flags"),
                        "rsi_14": t.get("rsi_14"),
                        "venue_available": a.venue_available,
                        "data_quality": a.data_quality,
                        "price_basis": "coingecko_eur",
                        "levels_basis": f"binance:{a.candle_pair}",
                        "eur_per_quote": t.get("eur_per_quote"),
                        "composite_score": a.composite_score,
                        "evaluation": a.evaluation,
                    },
                    engine_version=ENGINE_VERSION,
                )
            )
        cycle.candidates = len(final)
        cycle.market = market

        cand_dicts = [
            {"symbol": a.symbol, "technical_score": a.technical_score, "status": a.status} for a in final
        ]
        counts = {"universe": cycle.universe_size, "passed": cycle.passed_filters, "analysed": cycle.analysed}
        cycle.summary_text = deterministic_summary(market, cand_dicts, counts)
        cycle.summary_source = "deterministic"
        beat()
        at(94, "summary")
        text, source = narrate(llm, {"market": market, "counts": counts, "candidates": cand_dicts})
        if text:
            cycle.summary_text = f"{cycle.summary_text}\n\n— Σχόλιο AI ({source}) —\n{text}"
            cycle.summary_source = f"deterministic+{source}"

        cycle.data_warnings = warnings
        current = db.scalar(select(ResearchCycle.status).where(ResearchCycle.id == cycle.id))
        if current != "running":
            raise CycleLostLock(f"cycle {cycle.id} is {current}")
        # A platform whose list the owner has not given is a setting that waits, not data that failed to come.
        cycle.status = "partial" if any(not w.startswith("venue_listing_") for w in warnings) else "completed"
        cycle.finished_at = utcnow()
        db.commit()
        return cycle
    except CycleLostLock:
        # Released as stale by another process (which recorded why): write nothing more.
        db.rollback()
        db.refresh(cycle)
        return cycle
    except Exception as e:  # noqa: BLE001 - record any unexpected failure, then re-raise
        db.rollback()
        cycle = db.get(ResearchCycle, cycle.id) or cycle
        cycle.status, cycle.error, cycle.finished_at = (
            "failed",
            "Η σάρωση κόπηκε στη μέση (αναστολή του υπολογιστή;) και οι τιμές πάλιωσαν: δεν βγήκε σήμα."
            if isinstance(e, PricesTooOld) else f"Απρόβλεπτο σφάλμα: {type(e).__name__}",
            utcnow(),
        )
        cycle.data_warnings = warnings
        db.commit()
        if isinstance(e, PricesTooOld):
            return cycle
        raise
    finally:
        _progress.clear()
