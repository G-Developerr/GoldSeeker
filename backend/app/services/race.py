# ruff: noqa: E501
"""Three rules side by side, from now on, with virtual money: ours, ours without Bitcoin's door, and the slow trend.

All start with the same virtual money on 21/12/2026, the first day neither study had seen, and are worked
out again every day from completed daily candles (Binance, free, no key). So the result does not depend on
when the app was installed, on whether the computer was open, or on anything the owner did.

- "rule": services/rule.py on the coins of its study that still trade, equal parts, no news or fundamentals;
- "open": the same rule, coins and money, but it does not wait for Bitcoin above its EMA200 and does not leave when
  Bitcoin falls below it (docs/SIGNAL_STUDY.md, "Without Bitcoin's door");
- "slow": services/slow_trend.py, half Bitcoin and half Ethereum;
- "btc": Bitcoin bought on the first day and left alone.

In euro, with 0.19 % per side for fee and spread. It is for reading only: no signal, size, limit or message
comes from here, and no rule is changed because of it.
"""

from __future__ import annotations

import logging
import statistics
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import session_factory, utcnow
from app.models import MarketPicture
from app.providers.base import ProviderError
from app.providers.binance import Candle
from app.services import backtest, history, jobs, outcomes, rule, slow_trend
from app.services.technical import analyse, technical_status

log = logging.getLogger("goldseeker.race")

KEY = "race"
VERSION = 3
START = date(2026, 12, 21)
MEMORY_FROM = datetime(2021, 1, 1, tzinfo=UTC)  # the slow lines need a long past; the same one every day
SETTLE = timedelta(minutes=20)  # after midnight UTC, until the last daily candle is surely final
RETRY = timedelta(minutes=30)
EARLY_DAYS = 90  # before this many days nobody is said to be ahead
MOST_MISSING = 4
# The coins of the rule's study (docs/SIGNAL_STUDY.md) that still traded on its last day.
COINS = (
    "BTC ETH BNB XRP ADA LTC LINK TRX XLM ETC NEO IOTA QTUM ZEC DASH ONT VET BAT ZIL DOGE ATOM ALGO XTZ BCH "
    "SOL DOT AVAX UNI AAVE FIL SAND MANA AXS NEAR THETA EGLD KSM COMP"
).split()

OPEN_RULE: dict[str, Any] = {**rule.LIVE_RULE, "btc_regime": False}

SourceFactory = Callable[[], tuple[history.CandleSource, Callable[[], None]]]


class NotReady(RuntimeError):
    """Something the comparison needs did not come: it stays as it was and is tried again."""


def last_day(now: datetime) -> date:
    """The last day whose candle is complete."""
    return (now - SETTLE).astimezone(UTC).date() - timedelta(days=1)


def _day(c: Candle) -> date:
    return c.open_time.astimezone(UTC).date()


def _daily(source: history.CandleSource, pair: str, start: datetime, end: datetime) -> list[Candle]:
    return history.closed_in(source(pair, "1d", start, end), "1d", start, end)


def _series(symbol: str, candles: list[Candle], fx: dict[date, float], first: date) -> backtest.Series:
    """Like `backtest.build_series`, reading only the days that can matter."""
    s = backtest.build_series(symbol, f"{symbol}USDT", candles, fx, signals=False)
    for t, c in enumerate(candles):
        if _day(c) >= first and t + 1 >= backtest.MIN_DAILY_CANDLES:
            a = analyse(candles[max(0, t + 1 - rule.WINDOW) : t + 1])
            s.sig[t] = (technical_status(a), a.score, a.invalidation, a.resistance)
            s.atr[t] = a.atr_pct / 100 * c.close if a.atr_pct else None
    return s


def _line(curve: list[float]) -> dict[str, float]:
    return {"return_pct": round((curve[-1] - 1) * 100, 2), "drawdown_pct": backtest.max_drawdown(curve)}


def _equal_parts(ran: list[backtest.SlotResult], days: list[date]) -> list[float]:
    """The same money in every coin, made equal again every day."""
    worth, out, before = 1.0, [], dict.fromkeys(range(len(ran)), 1.0)
    for d in days:
        worth *= 1 + statistics.fmean(r.curve[d] / before[i] - 1 for i, r in enumerate(ran))
        before = {i: r.curve[d] for i, r in enumerate(ran)}
        out.append(worth)
    return out


def _moves(ran: list[backtest.SlotResult]) -> list[dict[str, Any]]:
    every = [*(r.left for r in ran if r.left is not None), *(t for r in ran for t in r.trades)]
    return [
        {"symbol": t.symbol, "entry": t.entry_day.isoformat(), "exit": None if t.reason == "end" else t.exit_day.isoformat(), "score": t.score,
         "return_pct": round(t.ret_pct, 2), "reason": None if t.reason == "end" else backtest.EXIT_EL.get(t.reason, t.reason)}
        for t in sorted(every, key=lambda t: (t.entry_day, t.symbol), reverse=True)
    ]  # fmt: skip


def compute(source: history.CandleSource, end: date) -> dict[str, Any]:
    """The whole comparison up to the close of `end`."""
    days = [START + timedelta(days=i) for i in range((end - START).days + 1)]
    until = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1)
    fx_candles = _daily(source, history.EURUSDT, MEMORY_FROM, until)
    fx = {_day(c): c for c in fx_candles}
    long = {c: _daily(source, f"{c}USDT", MEMORY_FROM, until) for c in slow_trend.COINS}
    needed = [START - timedelta(days=1), *days]
    for name, have in (("EURUSDT", set(fx)), *((c, {_day(x) for x in v}) for c, v in long.items())):
        if any(d not in have for d in needed):
            raise NotReady(name)

    # --- the slow trend
    value = {c: {_day(x): slow_trend.Bar(_day(x), x.open / fx[_day(x)].open, x.close / fx[_day(x)].close) for x in v if _day(x) in fx} for c, v in long.items()}
    slow = slow_trend.walk({c: [slow_trend.Bar(_day(x), x.open, x.close) for x in v] for c, v in long.items()}, value, START, end)

    # --- our rule
    rates = {d: c.close for d, c in fx.items()}
    short = datetime(START.year, START.month, START.day, tzinfo=UTC) - timedelta(days=rule.WINDOW + 5)
    regime = rule.regime_by_day([c for c in long["BTC"] if c.open_time >= short - timedelta(days=rule.WINDOW)])
    series, missing = [], []
    for sym in COINS:
        try:
            candles = [c for c in long[sym] if c.open_time >= short] if sym in long else _daily(source, f"{sym}USDT", short, until)
        except ProviderError:
            candles = []
        if len(candles) < backtest.MIN_DAILY_CANDLES:
            missing.append(sym)
        else:
            series.append(_series(sym, candles, rates, START))
    if len(missing) > MOST_MISSING:
        raise NotReady(", ".join(missing))
    # One more day, that has no candle: what is held stays held instead of being closed on the last day.
    more = [*days, end + timedelta(days=1)]
    fee = slow_trend.COST
    ran = {k: [backtest.simulate(s, more, p, fee, 0.0, regime) for s in series] for k, p in (("rule", rule.LIVE_RULE), ("open", OPEN_RULE))}
    curve = {k: _equal_parts(r, days) for k, r in ran.items()}
    counted = {k: {"trades": sum(len(x.trades) for x in r), "open": sum(x.left is not None for x in r), "coins": len(series)} for k, r in ran.items()}

    btc_open = value["BTC"][START].open * (1 + fee)
    btc = [value["BTC"][d].close / btc_open for d in days]
    slow_curve = [slow.curve[d] for d in days]
    return {
        "version": VERSION, "start": START.isoformat(), "end": end.isoformat(), "days": len(days),
        "points": [{"day": d.isoformat(), "slow": round((a - 1) * 100, 2), "rule": round((b - 1) * 100, 2), "open": round((o - 1) * 100, 2), "btc": round((c - 1) * 100, 2)}
                   for d, a, b, o, c in zip(days, slow_curve, curve["rule"], curve["open"], btc, strict=True)],
        "slow": {**_line(slow_curve), "trades": slow.trades, "held": {c: round(w * 100, 1) for c, w in slow.held.items()},
                 "invested_pct": round(statistics.fmean(slow.exposure) * 100, 1)},
        "rule": {**_line(curve["rule"]), **counted["rule"], "btc_above": regime.get(end)},
        "open": {**_line(curve["open"]), **counted["open"]},
        "btc": _line(btc),
        "rule_trades": _moves(ran["rule"]), "open_trades": _moves(ran["open"]), "missing": missing,
        "stopped": [s.symbol for s in series if end not in s.by_day],  # their last price stays where it was
    }  # fmt: skip


def due(db: Session, now: datetime | None = None) -> bool:
    now = now or utcnow()
    end = last_day(now)
    row = db.get(MarketPicture, KEY)
    if end < START:
        return False
    if row is None:
        return True
    data = row.data or {}
    if data.get("version") == VERSION and data.get("end", "") >= end.isoformat():
        return False
    return row.attempted_at is None or not timedelta(0) <= now - row.attempted_at < RETRY


def refresh(db: Session, factory: SourceFactory = outcomes.default_source, now: datetime | None = None) -> object:
    now = now or utcnow()
    if not due(db, now):
        return jobs.SKIPPED
    data, failed = None, None
    source, close = factory()
    try:
        data = compute(source, last_day(now))
    except (ProviderError, NotReady) as e:
        failed = e
    finally:
        close()
    row = db.get(MarketPicture, KEY) or MarketPicture(key=KEY)
    row.attempted_at, row.error = now, type(failed).__name__ if failed else None
    if data is not None:
        row.data, row.retrieved_at = data, now
    db.add(row)
    db.commit()
    if failed:
        raise failed
    return 1


_running = threading.Lock()


def refresh_in_background(factory: SourceFactory = outcomes.default_source) -> threading.Thread | None:
    """About forty requests and some arithmetic: on its own thread, once a day."""
    if not _running.acquire(blocking=False):
        return None

    def work() -> None:
        try:
            with session_factory()() as db:
                jobs.run(db, "race", refresh, factory)
        finally:
            _running.release()

    t = threading.Thread(target=work, name="race", daemon=True)
    t.start()
    return t


# What the study said before the start, so that the few days since then are read in proportion.
# "open" for 2024-2026 was measured only later, on slightly fewer coins (RECHECK): not in the same column.
STUDY = [
    {"period": "2018 έως 2023", "slow": {"return_pct": 141.8, "drawdown_pct": 15.1}, "rule": {"return_pct": 252.9, "drawdown_pct": 28.3}, "open": {"return_pct": 233.4, "drawdown_pct": 28.9}, "btc": {"return_pct": 464.9, "drawdown_pct": 76.6}},
    {"period": "2024 έως 20/12/2026", "slow": {"return_pct": 16.8, "drawdown_pct": 15.4}, "rule": {"return_pct": -0.8, "drawdown_pct": 33.1}, "open": None, "btc": {"return_pct": 9.8, "drawdown_pct": 65.4}},
]  # fmt: skip
RECHECK = {"period": "2024 έως 20/12/2026", "coins": 43, "rule": {"return_pct": -2.9, "drawdown_pct": 30.5}, "open": {"return_pct": -1.6, "drawdown_pct": 30.9}}
SHORT = {"rule": "Ο κανόνας μας", "open": "Χωρίς να περιμένει το Bitcoin", "slow": "Αργή τάση", "btc": "Bitcoin που κρατάς"}
NAMES = {"slow": "η αργή τάση", "rule": "ο κανόνας μας", "open": "ο κανόνας που δεν περιμένει το Bitcoin", "btc": "το Bitcoin που απλώς το κρατάς"}


def verdict(d: dict[str, Any] | None, started: bool = False) -> str:
    if not d and started:
        return "Υπολογίζεται τώρα για πρώτη φορά. Θα φανεί σε λίγο."
    if not d:
        return f"Ο αγώνας ξεκινά με τα κλεισίματα της {START:%d/%m/%Y}. Τα πρώτα αποτελέσματα θα φανούν μόλις κλείσει η ημέρα."
    n = d["days"]
    if n < EARLY_DAYS:
        return f"{'Πρώτη ημέρα' if n == 1 else f'{n} ημέρες'} μόνο: πολύ νωρίς για συμπέρασμα. Μέχρι τις {EARLY_DAYS} ημέρες δεν λέω ποιος προηγείται, γιατί θα ήταν τύχη."
    order = sorted(NAMES, key=lambda k: -d[k]["return_pct"])
    calm = min(NAMES, key=lambda k: d[k]["drawdown_pct"])
    text = f"Μετά από {n} ημέρες προηγείται {NAMES[order[0]]}. Τη μικρότερη πτώση στη διαδρομή είχε {NAMES[calm]}."
    return text + ("" if n >= 365 else " Λιγότερο από ένας χρόνος: μπορεί ακόμα να είναι τύχη.")


def view(db: Session) -> dict[str, Any]:
    row = db.get(MarketPicture, KEY)
    data = row.data if row and (row.data or {}).get("version") == VERSION else None
    return {
        "data": data, "verdict": verdict(data, last_day(utcnow()) >= START), "study": STUDY, "recheck": RECHECK, "refreshing": _running.locked(), "start": START.isoformat(),
        "retrieved_at": row.retrieved_at if row else None, "failed": bool(row and row.error), "early_days": EARLY_DAYS,
        "old": bool(data and date.fromisoformat(data["end"]) < last_day(utcnow()) - timedelta(days=1)),
    }  # fmt: skip
