# ruff: noqa: E501
"""The table of truth: every signal the app has published and what came of it, losses first and foremost.

`outcomes.py` measures signals at fixed distances (1 to 180 days). This follows each one as the rule itself
would have: bought at the first hour after publication, the stop trailing behind it, out when Bitcoin closes
below its EMA200, after 120 days at the latest. Fee and spread are taken off, and Bitcoin over the same
hours stands next to it.

Nothing is left out. A signal that repeats within seven days is the same idea and is counted once, and the
page says how many those were; one that could not be measured is listed as unknown. A finished result is
never worked out again.
"""

from __future__ import annotations

import logging
import statistics
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import MarketPicture, SignalLedgerEntry
from app.providers.base import ProviderError
from app.services import history, jobs, outcomes, rule, slow_trend
from app.services.backtest import EXIT_EL

log = logging.getLogger("goldseeker.truth")

KEY = "truth"
EVERY = timedelta(hours=6)
RETRY = timedelta(minutes=30)
SILENT = "silent"
MAX_HOLD = timedelta(days=rule.LIVE_RULE["max_hold"])
GIVE_UP_AFTER = timedelta(days=7)  # from the first time that nothing came
UNKNOWN_EL = {
    "no_pair": "Δεν έχει ζεύγος στη Binance",
    "no_stop": "Δημοσιεύτηκε χωρίς επίπεδο ακύρωσης",
    "missed": "Η τιμή ήταν ήδη κάτω από το stop την ώρα της αγοράς: δεν θα είχε αγοραστεί",
    "candles_missing": "Λείπουν τιμές (π.χ. το ζεύγος σταμάτησε)",
}

SourceFactory = Callable[[], tuple[history.CandleSource, Callable[[], None]]]


def _hours(source: history.CandleSource, pair: str, start: datetime, end: datetime) -> list[Any]:
    return history.closed_in(source(pair, "1h", start, end), "1h", start, end)


def follow(sig: SignalLedgerEntry, source: history.CandleSource, now: datetime) -> dict[str, Any]:
    """The life of one signal under the rule. Raises ProviderError when a request fails."""
    def unknown(why: str) -> dict[str, Any]:
        return {"state": "unknown", "why": why}

    pair = outcomes._pair(sig)  # noqa: SLF001
    if pair is None:
        return unknown("no_pair")
    rate = (sig.thesis or {}).get("eur_per_quote")
    if not sig.invalidation or not rate:
        return unknown("no_stop")
    first_stop = sig.invalidation / rate
    start = history.ceil_to(sig.created_at, "1h")
    end = min(now, start + MAX_HOLD)
    hours = _hours(source, pair, start, end)
    if not hours:
        return {"state": "waiting"} if now - start < timedelta(days=2) else unknown("candles_missing")
    if len(hours) < history.expected_count("1h", start, min(end, hours[-1].open_time + timedelta(hours=1))) * outcomes.MIN_COVERAGE:
        return unknown("candles_missing")
    entry_at, entry = hours[0].open_time, hours[0].open
    if entry <= first_stop:
        return unknown("missed")
    before = entry_at - timedelta(days=60)
    daily = history.closed_in(source(pair, "1d", before, end), "1d", before, end)
    schedule = rule.trail_schedule(daily, entry_at, entry, first_stop)
    memory = entry_at - timedelta(days=rule.WINDOW + 5)
    leave = rule.regime_exit(history.closed_in(source("BTCUSDT", "1d", memory, end), "1d", memory, end), entry_at)

    out_at, out, why = None, hours[-1].close, None
    low, high, stop, step = entry, entry, first_stop, 0
    for c in hours:
        while step < len(schedule) and schedule[step][0] <= c.open_time:
            stop, step = schedule[step][1], step + 1
        if leave is not None and c.open_time >= leave:
            out_at, out, why = c.open_time, c.open, "regime"
        elif c.low <= stop:
            out_at, out, why = c.open_time, min(stop, c.open), "trail" if stop > first_stop else "stop"
        if why:
            low, high = min(low, out), max(high, out)
            break
        low, high = min(low, c.low), max(high, c.high)
    if why is None and now >= start + MAX_HOLD + timedelta(hours=1):
        out_at, why = hours[-1].open_time + timedelta(hours=1), "time"
    until = out_at or hours[-1].open_time + timedelta(hours=1)
    if (why is None or why == "time") and end - until > timedelta(days=2):
        return unknown("candles_missing")  # the pair stopped while the signal was still open

    # In euro, with Bitcoin over the same hours.
    fx = _hours(source, history.EURUSDT, entry_at, until + timedelta(hours=1))
    btc = _hours(source, "BTCUSDT", entry_at, until + timedelta(hours=1))
    quote = history.quote_of(pair)
    drift = fx[0].open / fx[-1].open if fx else None
    if quote != "EUR" and (drift is None or quote not in history.USD_QUOTES):
        return unknown("candles_missing")
    paid = (1 - slow_trend.COST) / (1 + slow_trend.COST)
    turn = out / entry * (drift if quote != "EUR" and drift else 1.0)
    return {
        "state": "closed" if why else "open", "entry_at": entry_at.isoformat(), "until": until.isoformat(),
        "days": round((until - entry_at) / timedelta(days=1), 1), "return_pct": round((turn * paid - 1) * 100, 2),
        "btc_pct": round((btc[-1].open / btc[0].open * drift - 1) * 100, 2) if btc and drift else None,
        "worst_pct": round((low / entry - 1) * 100, 2), "best_pct": round((high / entry - 1) * 100, 2),
        "why": why,
    }  # fmt: skip


def _signals(db: Session) -> tuple[list[SignalLedgerEntry], int]:
    """(one for each idea, newest first; how many were published in all)."""
    every = list(db.scalars(select(SignalLedgerEntry)))
    first = outcomes.episode_ids(every)
    return sorted((s for s in every if s.id in first), key=lambda s: (s.created_at, s.id), reverse=True), len(every)


def _finished(r: dict[str, Any] | None) -> bool:
    return bool(r) and r["state"] in ("closed", "unknown")  # type: ignore[index]


def refresh(db: Session, factory: SourceFactory = outcomes.default_source, now: datetime | None = None) -> object:
    now = now or utcnow()
    row = db.get(MarketPicture, KEY)
    if row is not None and timedelta(0) <= now - row.attempted_at < (RETRY if row.error else EVERY):
        return jobs.SKIPPED
    known: dict[str, Any] = dict((row.data or {}) if row else {})
    waiting = [s for s in _signals(db)[0] if not _finished(known.get(str(s.id)))]
    if not waiting:
        return jobs.SKIPPED
    down = None
    silent: dict[str, str] = dict(known.pop(SILENT, {}))  # signal -> when its own prices first failed to come
    source, close = factory()
    try:
        for n, s in enumerate(waiting):
            key = str(s.id)
            try:
                got = follow(s, source, now)
            except ProviderError as e:
                # A different window each time, so that a kept answer never stands in for a live one.
                if history.safe(lambda n=n: source("BTCUSDT", "1d", now - timedelta(days=3 + n), now)) is None:
                    down = e
                    break  # nobody answers: the rest would fail too
                if now - datetime.fromisoformat(silent.setdefault(key, now.isoformat())) < GIVE_UP_AFTER:
                    continue
                got = {"state": "unknown", "why": "candles_missing"}
            known[key] = got
            silent.pop(key, None)
    finally:
        close()
    if silent:
        known[SILENT] = silent
    row = row or MarketPicture(key=KEY)
    row.data, row.attempted_at, row.error = known, now, type(down).__name__ if down else None
    if down is None:
        row.retrieved_at = now
    db.add(row)
    db.commit()
    if down is not None:
        raise down  # what was measured is kept; the page of the system's health must see it
    return len(waiting)


def _r(v: float | None) -> float | None:
    return round(v, 2) if v is not None else None


def _totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    closed = [r for r in rows if r["state"] == "closed"]
    wins, losses = ([r["return_pct"] for r in closed if (r["return_pct"] > 0) is side] for side in (True, False))
    both = [r for r in closed if r["btc_pct"] is not None]
    return {
        "closed": len(closed), "won": len(wins), "lost": len(losses), "open": sum(r["state"] in ("open", "waiting") for r in rows),
        "unknown": sum(r["state"] == "unknown" for r in rows),
        "avg_win_pct": _r(statistics.fmean(wins)) if wins else None, "avg_loss_pct": _r(statistics.fmean(losses)) if losses else None,
        "avg_pct": _r(statistics.fmean([*wins, *losses])) if closed else None,
        "best_pct": max(wins, default=None), "worst_pct": min(losses, default=None),
        "beat_btc": sum(r["return_pct"] > r["btc_pct"] for r in both), "with_btc": len(both),
        "avg_btc_pct": _r(statistics.fmean(r["btc_pct"] for r in both)) if both else None,
    }  # fmt: skip


def verdict(t: dict[str, Any]) -> str:
    n = t["closed"]
    if n == 0:
        return "Κανένα σήμα δεν έχει τελειώσει ακόμα. Όσο το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών, ο κανόνας δεν δίνει σήματα." if not t["open"] else "Κανένα σήμα δεν έχει τελειώσει ακόμα."
    words = f"Από {n} σήματα που τελείωσαν, {t['won']} με κέρδος και {t['lost']} με ζημιά." if n > 1 else f"Ένα σήμα τελείωσε, με {'κέρδος' if t['won'] else 'ζημιά'}."
    if n < outcomes.MIN_SAMPLE:
        return f"{words} Κάτω από {outcomes.MIN_SAMPLE} είναι πολύ λίγα για να βγει συμπέρασμα."
    return f"{words} Ο μέσος όρος μετά τα έξοδα είναι {'θετικός' if t['avg_pct'] > 0 else 'αρνητικός'}."


# The same rule on past prices, from its study (docs/SIGNAL_STUDY.md): what to expect, not what was signalled.
PAST: list[dict[str, Any]] = [
    {"year": "2024", "trades": 459, "won": 148, "avg_win_pct": 28.3, "avg_loss_pct": -9.0, "avg_pct": 3.0, "best_pct": 207.9, "worst_pct": -24.2},
    {"year": "2025", "trades": 259, "won": 64, "avg_win_pct": 14.3, "avg_loss_pct": -8.2, "avg_pct": -2.6, "best_pct": 156.8, "worst_pct": -19.3},
    {"year": "2026", "trades": 108, "won": 27, "avg_win_pct": 22.2, "avg_loss_pct": -8.7, "avg_pct": -1.0, "best_pct": 128.3, "worst_pct": -18.2},
]


def view(db: Session) -> dict[str, Any]:
    signals, published = _signals(db)
    row = db.get(MarketPicture, KEY)
    known = (row.data or {}) if row else {}
    rows = []
    for s in signals:
        r = known.get(str(s.id)) or {"state": "waiting"}
        rows.append({
            "id": s.id, "symbol": s.symbol, "coingecko_id": s.coingecko_id, "at": s.created_at, "price_eur": s.price_eur_at_publication,
            "score": (s.thesis or {}).get("composite_score") or s.technical_score, "state": r["state"],
            **{k: r.get(k) for k in ("return_pct", "btc_pct", "worst_pct", "best_pct", "days")}, "until": r.get("until"),
            "why": UNKNOWN_EL.get(r.get("why") or "") if r["state"] == "unknown" else EXIT_EL.get(r.get("why") or ""),
        })  # fmt: skip
    totals = _totals(rows)
    return {
        "rows": rows, "totals": totals, "verdict": verdict(totals), "published": published, "repeats": published - len(signals),
        "past": PAST, "measured_at": row.retrieved_at if row else None, "failed": bool(row and row.error), "min_sample": outcomes.MIN_SAMPLE,
    }  # fmt: skip
