# ruff: noqa: E501
"""Phase 6: did the published signals work? Outcomes, MAE/MFE, benchmarks, Brier score.

For every signal in the immutable ledger and every horizon (1/7/30/90/180 days), once the horizon
has passed, the price path is read from the signal's own Binance pair and stored once:

- entry = open of the first candle after publication (what could actually have been bought);
  exit = close of the last candle that ends before the horizon;
- return in the pair's quote and in euro (USD-stablecoin pairs via Binance EURUSDT);
- MAE / MFE = worst / best move inside the window (from lows / highs);
- stop / target: whether the invalidation or the resistance was touched, and which came first
  (both inside one candle = "both": the order is unknowable from candles, so not guessed);
- benchmarks over the same window: BTC and ETH in euro, cash = 0 %.

Missing candles are retried for a few days; after that the outcome is stored as "unavailable"
with the reason. Nothing is estimated. An outcome is never changed later, so a failed request is
not stored as "no data": while Binance as a whole does not answer (offline computer, outage)
nothing is stored at all, and a pair that fails while Binance answers is retried for three days
counted from its first failure (`outcomes.failing_since` in the settings table).

Statistics count "episodes" by default: the research runs every 3 hours, so the same coin can be
published many times in a row. An episode is a signal with no earlier signal for that coin in the
previous 7 days; counting every repeat would make a few coins look like many independent wins.

Brier score: the multi-factor score (technical score where missing) divided by 100 is read as the
confidence that the coin ends the horizon above the entry in euro. It is not a calibrated
probability; the Brier score and the calibration table show how far it is from behaving like one.
"""

from __future__ import annotations

import logging
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import SignalLedgerEntry, SignalOutcome
from app.providers.binance import Candle
from app.services import history
from app.services.app_settings import get_setting, set_setting

log = logging.getLogger("goldseeker.outcomes")

ENGINE_VERSION = "1.0.0"
HORIZONS = (1, 7, 30, 90, 180)
INTERVAL_FOR = {1: "1h", 7: "1h", 30: "4h", 90: "4h", 180: "1d"}
SETTLE = timedelta(hours=1)  # the last candle must be closed and published
GIVE_UP_AFTER = timedelta(days=3)
FAILING_KEY = "outcomes.failing_since"
MIN_COVERAGE = 0.9
EPISODE_GAP = timedelta(days=7)
BATCH = 40
MIN_SAMPLE = 20
BUCKETS = ((0, 50), (50, 60), (60, 70), (70, 80), (80, 101))
BENCHMARKS = {"btc": "BTCUSDT", "eth": "ETHUSDT"}

REASON_EL = {
    "no_pair": "Το σήμα δεν έχει ζεύγος Binance",
    "candles_missing": "Λείπουν κεριά (π.χ. το ζεύγος σταμάτησε να διαπραγματεύεται)",
    "provider_error": "Η Binance δεν απάντησε",
}


@dataclass
class PathResult:
    entry: float
    exit: float
    ret: float
    mae: float
    mfe: float
    start: datetime
    end: datetime


def _pair(sig: SignalLedgerEntry) -> str | None:
    basis = (sig.thesis or {}).get("levels_basis") or ""
    if not isinstance(basis, str) or not basis.startswith("binance:"):
        return None
    pair = basis.split(":", 1)[1].strip().upper()
    return pair or None


def _pct(a: float, b: float) -> float:
    return (b / a - 1) * 100


def _path(candles: list[Candle]) -> PathResult:
    entry, exit_ = candles[0].open, candles[-1].close
    low, high = min(c.low for c in candles), max(c.high for c in candles)
    return PathResult(
        entry, exit_, _pct(entry, exit_), min(0.0, _pct(entry, low)), max(0.0, _pct(entry, high)),
        candles[0].open_time, candles[-1].open_time,
    )


def _eur_return(quote_ret: float, quote: str | None, fx: list[Candle] | None) -> float | None:
    """Euro return from a quote-currency return. fx = EURUSDT candles over the same window."""
    if quote == "EUR":
        return quote_ret
    if quote not in history.USD_QUOTES or not fx:
        return None
    # price_eur = price_usd / EURUSDT  =>  (1+r_eur) = (1+r_usd) * fx_entry / fx_exit
    return ((1 + quote_ret / 100) * fx[0].open / fx[-1].close - 1) * 100


def _touches(candles: list[Candle], stop: float | None, target: float | None) -> tuple[bool | None, bool | None, str | None]:
    stop_hit = False if stop is not None else None
    target_hit = False if target is not None else None
    first = None
    for c in candles:
        s = stop is not None and c.low <= stop
        t = target is not None and c.high >= target
        if s:
            stop_hit = True
        if t:
            target_hit = True
        if first is None and (s or t):
            first = "both" if s and t else "stop" if s else "target"
    return stop_hit, target_hit, first


def _due(db: Session, now: datetime, limit: int) -> list[tuple[SignalLedgerEntry, int]]:
    out: list[tuple[SignalLedgerEntry, int]] = []
    for h in HORIZONS:
        if len(out) >= limit:
            break
        cutoff = now - timedelta(days=h) - SETTLE
        rows = db.scalars(
            select(SignalLedgerEntry)
            .outerjoin(
                SignalOutcome,
                and_(SignalOutcome.signal_id == SignalLedgerEntry.id, SignalOutcome.horizon_days == h),
            )
            .where(SignalLedgerEntry.created_at <= cutoff, SignalOutcome.id.is_(None))
            .order_by(SignalLedgerEntry.created_at)
            .limit(limit - len(out))
        ).all()
        out.extend((r, h) for r in rows)
    return out


def pending_count(db: Session, now: datetime | None = None) -> int:
    return len(_due(db, now or utcnow(), 10_000))


class RequestFailed(Exception):
    """A request the outcome needs did not get an answer: nothing is known yet."""


def _ask(source: history.CandleSource, pair: str, interval: str, start: datetime, end: datetime, final: bool) -> list[Candle] | None:
    raw = history.safe(lambda: source(pair, interval, start, end))
    if raw is None and not final:
        raise RequestFailed(pair)
    return raw


def evaluate(sig: SignalLedgerEntry, horizon: int, source: history.CandleSource, now: datetime, final: bool = False) -> SignalOutcome | None:
    """The outcome of one signal at one horizon, or None to retry later.

    Raises RequestFailed when a request fails, unless `final`: then what failed is stored as unknown."""
    base: dict[str, Any] = {"signal_id": sig.id, "horizon_days": horizon, "engine_version": ENGINE_VERSION, "evaluated_at": now}
    due = sig.created_at + timedelta(days=horizon)
    give_up = now >= due + GIVE_UP_AFTER
    pair = _pair(sig)
    if pair is None:
        return SignalOutcome(**base, status="unavailable", reason="no_pair")
    interval = INTERVAL_FOR[horizon]
    start, end = history.ceil_to(sig.created_at, interval), due
    expected = history.expected_count(interval, start, end)
    raw = _ask(source, pair, interval, start, end, final)
    if raw is None:
        return SignalOutcome(**base, status="unavailable", reason="provider_error", pair=pair)
    candles = history.closed_in(raw, interval, start, end)
    if expected == 0 or len(candles) < max(1, int(expected * MIN_COVERAGE)):
        return SignalOutcome(**base, status="unavailable", reason="candles_missing", pair=pair, interval=interval) if give_up else None

    p = _path(candles)
    quote = history.quote_of(pair)
    # EURUSDT: converts USD-stablecoin pairs and the BTC/ETH benchmarks (needed for EUR pairs too).
    fx_raw = _ask(source, history.EURUSDT, interval, start, end, final)
    fx = history.closed_in(fx_raw, interval, start, end) if fx_raw else None
    if fx and len(fx) < expected * MIN_COVERAGE:
        fx = None
    eur_ret = _eur_return(p.ret, quote, fx)

    rate = (sig.thesis or {}).get("eur_per_quote")
    stop_q = sig.invalidation / rate if sig.invalidation and rate else None
    target_q = sig.resistance / rate if sig.resistance and rate else None
    stop_hit, target_hit, first = _touches(candles, stop_q, target_q)

    bench: dict[str, float | None] = {}
    for name, bpair in BENCHMARKS.items():
        b = None
        if bpair == pair:
            b = eur_ret
        else:
            braw = _ask(source, bpair, interval, start, end, final)
            bc = history.closed_in(braw, interval, start, end) if braw else []
            if len(bc) >= expected * MIN_COVERAGE:
                b = _eur_return(_path(bc).ret, "USDT", fx)
        bench[name] = b

    return SignalOutcome(
        **base,
        status="done",
        pair=pair,
        interval=interval,
        window_start=p.start,
        window_end=end,
        entry_quote=p.entry,
        exit_quote=p.exit,
        return_pct=round(p.ret, 4),
        return_eur_pct=round(eur_ret, 4) if eur_ret is not None else None,
        mae_pct=round(p.mae, 4),
        mfe_pct=round(p.mfe, 4),
        stop_hit=stop_hit,
        target_hit=target_hit,
        first_touch=first,
        btc_return_eur_pct=round(bench["btc"], 4) if bench["btc"] is not None else None,
        eth_return_eur_pct=round(bench["eth"], 4) if bench["eth"] is not None else None,
    )


def evaluate_due(db: Session, source: history.CandleSource, now: datetime | None = None, limit: int = BATCH) -> int:
    """Evaluate up to `limit` due outcomes; commits each one. Returns how many were stored."""
    now = now or utcnow()
    stored = 0
    failing: dict[str, str] = dict(get_setting(db, FAILING_KEY, {}) or {})
    for n, (sig, h) in enumerate(_due(db, now, limit)):
        key = f"{sig.id}:{h}"
        try:
            out = evaluate(sig, h, source, now)
        except RequestFailed as e:
            # A different window each time, so a cached answer never stands in for a live one.
            probe_from = now - timedelta(days=3 + n)
            if history.safe(lambda t=probe_from: source(BENCHMARKS["btc"], "1d", t, now)) is None:
                log.info("Binance does not answer: outcomes wait")
                break
            since = failing.get(key)
            if since is None or now - datetime.fromisoformat(since) < GIVE_UP_AFTER:
                if since is None:
                    log.info("Outcome %s: no answer for %s, retrying for %s", key, e, GIVE_UP_AFTER)
                    failing[key] = now.isoformat()
                    set_setting(db, FAILING_KEY, dict(failing))
                    db.commit()
                continue
            out = evaluate(sig, h, source, now, final=True)
        if out is None:
            continue
        db.add(out)
        if failing.pop(key, None) is not None:
            set_setting(db, FAILING_KEY, dict(failing))
        db.commit()
        stored += 1
    return stored


# ---------------------------------------------------------------- statistics


def _confidence(sig: SignalLedgerEntry) -> float | None:
    th = sig.thesis or {}
    s = th.get("composite_score")
    if not isinstance(s, (int, float)):
        s = sig.technical_score
    if not isinstance(s, (int, float)):
        return None
    return max(0.0, min(1.0, float(s) / 100))


def episode_ids(signals: list[SignalLedgerEntry]) -> set[int]:
    last: dict[str, datetime] = {}
    out: set[int] = set()
    for s in sorted(signals, key=lambda s: (s.created_at, s.id)):
        prev = last.get(s.coingecko_id)
        if prev is None or s.created_at - prev >= EPISODE_GAP:
            out.add(s.id)
        last[s.coingecko_id] = s.created_at
    return out


def _r(v: float | None, n: int = 2) -> float | None:
    return None if v is None else round(v, n)


def _mean(xs: list[float]) -> float | None:
    return statistics.fmean(xs) if xs else None


def brier(pairs: list[tuple[float, int]]) -> dict[str, Any]:
    """Brier score, the base-rate reference and skill, and calibration buckets."""
    if not pairs:
        return {"n": 0, "brier": None, "reference": None, "skill": None, "buckets": []}
    b = statistics.fmean((p - y) ** 2 for p, y in pairs)
    base = statistics.fmean(y for _, y in pairs)
    ref = statistics.fmean((base - y) ** 2 for _, y in pairs)
    buckets = []
    for lo, hi in BUCKETS:
        sel = [(p, y) for p, y in pairs if lo <= p * 100 < hi]
        if sel:
            buckets.append({
                "range": f"{lo}–{min(hi, 100)}",
                "n": len(sel),
                "predicted_pct": round(statistics.fmean(p for p, _ in sel) * 100, 1),
                "observed_pct": round(statistics.fmean(y for _, y in sel) * 100, 1),
            })
    return {
        "n": len(pairs),
        "brier": round(b, 4),
        "reference": round(ref, 4),
        "skill": round(1 - b / ref, 4) if ref > 0 else None,
        "base_rate_pct": round(base * 100, 1),
        "buckets": buckets,
    }


def _summary(rows: list[tuple[SignalLedgerEntry, SignalOutcome]]) -> dict[str, Any]:
    done = [(s, o) for s, o in rows if o.status == "done"]
    eur = [(s, o) for s, o in done if o.return_eur_pct is not None]
    rets = [o.return_eur_pct for _, o in eur]
    excess = [o.return_eur_pct - o.btc_return_eur_pct for _, o in eur if o.btc_return_eur_pct is not None]
    with_stop = [o for _, o in done if o.stop_hit is not None]
    with_both = [o for _, o in done if o.stop_hit is not None and o.target_hit is not None]
    pairs = [(c, 1 if o.return_eur_pct > 0 else 0) for s, o in eur if (c := _confidence(s)) is not None]
    return {
        "n": len(rows),
        "n_done": len(done),
        "n_unavailable": len(rows) - len(done),
        "n_eur": len(eur),
        "hit_rate_pct": _r(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else None,
        "avg_return_pct": _r(_mean(rets)),
        "median_return_pct": _r(statistics.median(rets)) if rets else None,
        "best_pct": _r(max(rets)) if rets else None,
        "worst_pct": _r(min(rets)) if rets else None,
        "avg_mae_pct": _r(_mean([o.mae_pct for _, o in done if o.mae_pct is not None])),
        "avg_mfe_pct": _r(_mean([o.mfe_pct for _, o in done if o.mfe_pct is not None])),
        "beat_btc_pct": _r(sum(1 for x in excess if x > 0) / len(excess) * 100, 1) if excess else None,
        "avg_excess_vs_btc_pct": _r(_mean(excess)),
        "avg_btc_pct": _r(_mean([o.btc_return_eur_pct for _, o in eur if o.btc_return_eur_pct is not None])),
        "avg_eth_pct": _r(_mean([o.eth_return_eur_pct for _, o in eur if o.eth_return_eur_pct is not None])),
        "stop_hit_pct": _r(sum(1 for o in with_stop if o.stop_hit) / len(with_stop) * 100, 1) if with_stop else None,
        "target_first_pct": _r(sum(1 for o in with_both if o.first_touch == "target") / len(with_both) * 100, 1) if with_both else None,
        "calibration": brier(pairs),
        "small_sample": len(eur) < MIN_SAMPLE,
    }


def stats(db: Session, scope: str = "episodes") -> dict[str, Any]:
    signals = list(db.scalars(select(SignalLedgerEntry)).all())
    eps = episode_ids(signals)
    by_id = {s.id: s for s in signals}
    outs = db.scalars(select(SignalOutcome)).all()
    per_h: dict[int, list[tuple[SignalLedgerEntry, SignalOutcome]]] = {h: [] for h in HORIZONS}
    for o in outs:
        s = by_id.get(o.signal_id)
        if s is None or (scope == "episodes" and s.id not in eps):
            continue
        per_h.setdefault(o.horizon_days, []).append((s, o))
    horizons = []
    for h in HORIZONS:
        rows = per_h.get(h, [])
        by_status: dict[str, list[tuple[SignalLedgerEntry, SignalOutcome]]] = {}
        for s, o in rows:
            by_status.setdefault(s.status, []).append((s, o))
        horizons.append({
            "days": h,
            **_summary(rows),
            "by_status": {k: {kk: vv for kk, vv in _summary(v).items() if kk != "calibration"} for k, v in sorted(by_status.items())},
        })
    return {
        "scope": scope,
        "signals": len(signals),
        "episodes": len(eps),
        "pending": pending_count(db),
        "horizons": horizons,
        "engine_version": ENGINE_VERSION,
    }


def outcome_out(o: SignalOutcome) -> dict[str, Any]:
    return {
        "horizon_days": o.horizon_days,
        "status": o.status,
        "reason": o.reason,
        "reason_label": REASON_EL.get(o.reason or "") if o.reason else None,
        "pair": o.pair,
        "interval": o.interval,
        "entry_quote": o.entry_quote,
        "exit_quote": o.exit_quote,
        "return_pct": o.return_pct,
        "return_eur_pct": o.return_eur_pct,
        "mae_pct": o.mae_pct,
        "mfe_pct": o.mfe_pct,
        "stop_hit": o.stop_hit,
        "target_hit": o.target_hit,
        "first_touch": o.first_touch,
        "btc_return_eur_pct": o.btc_return_eur_pct,
        "eth_return_eur_pct": o.eth_return_eur_pct,
        "evaluated_at": o.evaluated_at,
    }


def signals_with_outcomes(db: Session, limit: int = 100, offset: int = 0, only_episodes: bool = False) -> dict[str, Any]:
    all_sigs = list(db.scalars(select(SignalLedgerEntry)).all())
    eps = episode_ids(all_sigs)
    sigs = sorted(all_sigs, key=lambda s: (s.created_at, s.id), reverse=True)
    if only_episodes:
        sigs = [s for s in sigs if s.id in eps]
    total = len(sigs)
    page = sigs[offset : offset + limit]
    ids = [s.id for s in page]
    outs: dict[int, list[SignalOutcome]] = {}
    if ids:
        for o in db.scalars(select(SignalOutcome).where(SignalOutcome.signal_id.in_(ids))):
            outs.setdefault(o.signal_id, []).append(o)
    items = []
    for s in page:
        items.append({
            "id": s.id,
            "created_at": s.created_at,
            "symbol": s.symbol,
            "coingecko_id": s.coingecko_id,
            "status": s.status,
            "price_eur": s.price_eur_at_publication,
            "invalidation": s.invalidation,
            "resistance": s.resistance,
            "score": (s.thesis or {}).get("composite_score") or s.technical_score,
            "episode": s.id in eps,
            "outcomes": {str(o.horizon_days): outcome_out(o) for o in sorted(outs.get(s.id, []), key=lambda o: o.horizon_days)},
        })
    return {"total": total, "items": items}


SourceFactory = Callable[[], tuple[history.CandleSource, Callable[[], None]]]


def default_source() -> tuple[history.CandleSource, Callable[[], None]]:
    from app.providers.binance import Binance
    from app.providers.registry import record_status

    b = Binance(on_status=record_status)
    return history.binance_source(b), b.close


def run(db: Session, factory: SourceFactory = default_source, now: datetime | None = None) -> int:
    """Scheduler hook: opens a Binance client only when something is due."""
    now = now or utcnow()
    if not _due(db, now, 1):
        return 0
    source, close = factory()
    try:
        return evaluate_due(db, source, now)
    finally:
        close()
