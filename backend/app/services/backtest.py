# ruff: noqa: E501
"""Phase 6: walk-forward backtesting lab.

Replays the real technical engine (`technical.analyse` + `technical_status`) day by day on Binance
daily candles and trades its signals with fees and slippage:

- signal: status WAIT FOR CONFIRMATION and score >= min_score on a day's close (only data up to
  that close is used); entry at the next day's open; stop = the engine's invalidation level;
  optional target = its resistance; otherwise exit after max_hold days. A candle that touches both
  stop and target counts as the stop; a gap through a level fills at the open. With trail_atr the
  stop follows the highest high after each close; with btc_regime there are entries only while
  Bitcoin closes above its EMA200, and an exit at the open after it closes below.
- walk-forward: for each fold the parameters (min_score, max_hold, target on/off) are chosen on the
  training window only, then traded unchanged on the following test window. Only test windows count
  as results ("out of sample"); the in-sample figures are shown next to them to expose over-fitting.
- the app's own rule (services/rule.py: BTC above its EMA200, 3 x ATR trailing stop) is also run
  unchanged over the same period, next to the rule it replaced in 0.9.0.
- portfolio: one equal slot per coin; benchmarks: BTC buy-and-hold, equal-weight buy-and-hold of the
  same coins, cash (0 %). Returns in euro (USD-stablecoin pairs via Binance EURUSDT).
- calibration: every 7th day, the technical score / 100 against "higher in euro 30 days later".

Limits, stated in the result: fundamentals, news, liquidity and the 4h trend have no reliable free
history, so only the technical part of the engine is tested; the coins are today's
listings (survivorship bias); past results do not predict future ones.
"""

from __future__ import annotations

import logging
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import product
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import session_factory, utcnow
from app.models import AssetAssessment, BacktestRun, ResearchCycle, User
from app.providers.base import ProviderError
from app.providers.binance import Candle
from app.services import history, outcomes, rule
from app.services.technical import MIN_DAILY_CANDLES, analyse, technical_status

log = logging.getLogger("goldseeker.backtest")

ENGINE_VERSION = "2.0.0"
WINDOW = rule.WINDOW  # candles passed to the engine, as in the live research
GRID_MIN_SCORE = (65, 75, 85)
GRID_MAX_HOLD = (10, 30, 60)
GRID_TARGET = (True, False)
LIVE_RULE = rule.LIVE_RULE
PREVIOUS_RULE = rule.PREVIOUS_RULE
MIN_TRAIN_TRADES = 3
CAL_STEP = 7
CAL_FWD = 30
MAX_SYMBOLS = 10
STALE_AFTER = timedelta(minutes=15)
KEEP_RUNS = 20
MAX_TRADES_STORED = 400
PAIR_QUOTES = ("USDT", "USDC", "FDUSD", "EUR")

LIMITS = {
    "history_days": (365, 1000),
    "train_days": (90, 730),
    "test_days": (30, 180),
    "fee_pct": (0.0, 2.0),
    "slippage_pct": (0.0, 2.0),
}
LIMIT_EL = {
    "history_days": "Ιστορικό (ημέρες)",
    "train_days": "Εκπαίδευση (ημέρες)",
    "test_days": "Δοκιμή (ημέρες)",
    "fee_pct": "Χρέωση ανά κίνηση (%)",
    "slippage_pct": "Slippage (%)",
}
EXIT_EL = {"stop": "Stop", "target": "Στόχος", "trail": "Κινούμενο stop", "regime": "Bitcoin κάτω από τον μέσο όρο 200 ημερών",
           "time": "Λήξη χρόνου", "end": "Τέλος παραθύρου"}


class BacktestError(ValueError):
    pass


# ---------------------------------------------------------------- data


@dataclass
class Series:
    symbol: str
    pair: str
    candles: list[Candle]
    fx: list[float | None]  # EUR per unit of quote, per candle (None = unknown)
    sig: list[tuple[str, int, float | None, float | None] | None]  # (status, score, invalidation, resistance)
    by_day: dict[date, int]
    atr: list[float | None] = field(default_factory=list)  # ATR(14) in the quote currency, per candle


def _day(c: Candle) -> date:
    return c.open_time.astimezone(UTC).date()


def build_series(symbol: str, pair: str, candles: list[Candle], eurusdt: dict[date, float], signals: bool = True) -> Series:
    """signals=False: prices only (the BTC benchmark when the owner did not pick BTC)."""
    quote = history.quote_of(pair)
    fx: list[float | None] = []
    last: float | None = None
    for c in candles:
        if quote == "EUR":
            fx.append(1.0)
            continue
        v = eurusdt.get(_day(c))
        last = 1 / v if v else last
        fx.append(last)
    sig: list[tuple[str, int, float | None, float | None] | None] = []
    atr: list[float | None] = []
    for t in range(len(candles)):
        if not signals or t + 1 < MIN_DAILY_CANDLES:
            sig.append(None)
            atr.append(None)
            continue
        ta = analyse(candles[max(0, t + 1 - WINDOW) : t + 1])
        sig.append((technical_status(ta), ta.score, ta.invalidation, ta.resistance))
        atr.append(ta.atr_pct / 100 * candles[t].close if ta.atr_pct else None)
    return Series(symbol, pair, candles, fx, sig, {_day(c): i for i, c in enumerate(candles)}, atr)


# ---------------------------------------------------------------- simulation


@dataclass
class Trade:
    symbol: str
    entry_day: date
    exit_day: date
    score: int
    ret_pct: float
    reason: str
    mae_pct: float
    mfe_pct: float
    hold_days: int


@dataclass
class SlotResult:
    curve: dict[date, float]  # equity by day, starting at 1.0
    trades: list[Trade]
    in_market_days: int
    left: Trade | None = None  # still held after the last day (it had no candle to close on)


def _fx_ratio(s: Series, a: int, b: int) -> float:
    fa, fb = s.fx[a], s.fx[b]
    return fb / fa if fa and fb else 1.0


def simulate(
    s: Series, days: list[date], p: dict[str, Any], fee: float, slip: float, regime: dict[date, bool] | None = None
) -> SlotResult:
    """Trade one coin over `days` (consecutive calendar days). Positions close on the last day.

    `regime`: day -> Bitcoin closed above its EMA200. A missing day is unknown: no entry, no forced exit.
    """
    trail, use_regime, regime = p.get("trail_atr"), bool(p.get("btc_regime")), regime or {}
    equity = 1.0
    curve: dict[date, float] = {}
    trades: list[Trade] = []
    pos: dict[str, Any] | None = None
    in_market = 0
    last_day = days[-1]
    for day in days:
        d = s.by_day.get(day)
        if d is None:
            curve[day] = equity if pos is None else curve.get(day - timedelta(days=1), equity)
            continue
        c = s.candles[d]
        prev = s.sig[d - 1] if d > 0 and (day - timedelta(days=1)) >= days[0] else None
        btc_up = regime.get(day - timedelta(days=1))
        if pos is None and prev is not None and day < last_day and (btc_up or not use_regime):
            status, score, inv, res = prev
            entry = c.open * (1 + slip)
            if status == "WAIT FOR CONFIRMATION" and score >= p["min_score"] and inv is not None and inv < entry:
                pos = {"i": d, "day": day, "px": entry, "stop": inv, "stop0": inv, "target": res if p["use_target"] else None,
                       "score": score, "eq": equity, "lo": c.low, "hi": c.high}
        if pos is not None:
            in_market += 1
            exit_raw, reason = None, None
            if use_regime and btc_up is False:  # known at yesterday's close: out at the open
                pos["lo"], pos["hi"] = min(pos["lo"], c.open), max(pos["hi"], c.open)
                exit_raw, reason = c.open, "regime"
            else:
                pos["lo"], pos["hi"] = min(pos["lo"], c.low), max(pos["hi"], c.high)
            if exit_raw is not None:
                pass
            elif c.low <= pos["stop"]:
                exit_raw, reason = min(pos["stop"], c.open), "trail" if pos["stop"] > pos["stop0"] else "stop"
            elif pos["target"] is not None and c.high >= pos["target"]:
                exit_raw, reason = max(pos["target"], c.open), "target"
            elif d - pos["i"] + 1 >= p["max_hold"]:
                exit_raw, reason = c.close, "time"
            elif day == last_day:
                exit_raw, reason = c.close, "end"
            if exit_raw is not None:
                q = (exit_raw * (1 - slip) * (1 - fee)) / (pos["px"] * (1 + fee))
                r = q * _fx_ratio(s, pos["i"], d) - 1
                equity = pos["eq"] * (1 + r)
                trades.append(Trade(
                    s.symbol, pos["day"], day, pos["score"], round(r * 100, 3), reason or "",
                    round(min(0.0, (pos["lo"] / pos["px"] - 1) * 100), 3), round(max(0.0, (pos["hi"] / pos["px"] - 1) * 100), 3),
                    (day - pos["day"]).days + 1,
                ))
                pos = None
                curve[day] = equity
            else:
                q = (c.close * (1 - slip) * (1 - fee)) / (pos["px"] * (1 + fee))
                curve[day] = pos["eq"] * q * _fx_ratio(s, pos["i"], d)
                if trail and d < len(s.atr):
                    pos["stop"] = rule.raise_stop(pos["stop"], pos["hi"], s.atr[d], trail)
        else:
            curve[day] = equity
    left = None
    if pos is not None:
        left = Trade(
            s.symbol, pos["day"], last_day, pos["score"], round((curve[last_day] / pos["eq"] - 1) * 100, 3), "end",
            round(min(0.0, (pos["lo"] / pos["px"] - 1) * 100), 3), round(max(0.0, (pos["hi"] / pos["px"] - 1) * 100), 3), (last_day - pos["day"]).days,
        )
    return SlotResult(curve, trades, in_market, left)


def portfolio(results: list[SlotResult], days: list[date]) -> list[float]:
    if not results:
        return [1.0 for _ in days]
    return [statistics.fmean(r.curve.get(d, 1.0) for r in results) for d in days]


def buy_hold(s: Series, days: list[date]) -> dict[date, float]:
    out: dict[date, float] = {}
    base: tuple[int, float] | None = None
    for day in days:
        i = s.by_day.get(day)
        if i is None:
            out[day] = out.get(day - timedelta(days=1), 1.0)
            continue
        if base is None:
            base = (i, s.candles[i].open)
        out[day] = s.candles[i].close / base[1] * _fx_ratio(s, base[0], i)
    return out


def max_drawdown(curve: list[float]) -> float:
    peak, worst = 1.0, 0.0  # every curve starts from the money put in: a loss on the first day counts
    for v in curve:
        peak = max(peak, v)
        if peak > 0:
            worst = max(worst, 1 - v / peak)
    return round(worst * 100, 2)


def trade_stats(trades: list[Trade]) -> dict[str, Any]:
    if not trades:
        return {"trades": 0, "win_rate_pct": None, "avg_trade_pct": None, "median_trade_pct": None, "profit_factor": None,
                "avg_hold_days": None, "best_pct": None, "worst_pct": None, "by_exit": {}}
    rets = [t.ret_pct for t in trades]
    gains, losses = sum(r for r in rets if r > 0), -sum(r for r in rets if r < 0)
    by_exit: dict[str, int] = {}
    for t in trades:
        by_exit[t.reason] = by_exit.get(t.reason, 0) + 1
    return {
        "trades": len(trades),
        "win_rate_pct": round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1),
        "avg_trade_pct": round(statistics.fmean(rets), 2),
        "median_trade_pct": round(statistics.median(rets), 2),
        "profit_factor": round(gains / losses, 2) if losses > 0 else None,
        "avg_hold_days": round(statistics.fmean(t.hold_days for t in trades), 1),
        "best_pct": round(max(rets), 2),
        "worst_pct": round(min(rets), 2),
        "by_exit": by_exit,
    }


def _run_window(
    series: list[Series], days: list[date], p: dict[str, Any], fee: float, slip: float, regime: dict[date, bool] | None = None
) -> tuple[list[float], list[Trade], int]:
    res = [simulate(s, days, p, fee, slip, regime) for s in series]
    return portfolio(res, days), [t for r in res for t in r.trades], sum(r.in_market_days for r in res)


def grid() -> list[dict[str, Any]]:
    """What the training windows may choose from: fixed exits, or the app's rule at three score levels."""
    fixed = [{**PREVIOUS_RULE, "min_score": m, "max_hold": h, "use_target": t} for m, h, t in product(GRID_MIN_SCORE, GRID_MAX_HOLD, GRID_TARGET)]
    return fixed + [{**LIVE_RULE, "min_score": m} for m in GRID_MIN_SCORE]


def walk_forward(series: list[Series], days: list[date], train: int, test: int, fee: float, slip: float, regime: dict[date, bool] | None = None) -> dict[str, Any]:
    folds = []
    oos_curve: list[float] = []
    oos_days: list[date] = []
    oos_trades: list[Trade] = []
    level = 1.0
    i = 0
    while i + train < len(days):
        tr, te = days[i : i + train], days[i + train : i + train + test]
        if not te:
            break
        best: tuple[float, float, dict[str, Any], int] | None = None
        for p in grid():
            curve, trades, _ = _run_window(series, tr, p, fee, slip, regime)
            if len(trades) < MIN_TRAIN_TRADES:
                continue
            key = (curve[-1], -max_drawdown(curve))
            if best is None or key > (best[0], best[1]):
                best = (key[0], key[1], p, len(trades))
        chosen = best[2] if best else dict(LIVE_RULE)
        curve, trades, _ = _run_window(series, te, chosen, fee, slip, regime)
        oos_curve.extend(level * v for v in curve)
        oos_days.extend(te)
        oos_trades.extend(trades)
        folds.append({
            "train_from": tr[0].isoformat(), "train_to": tr[-1].isoformat(),
            "test_from": te[0].isoformat(), "test_to": te[-1].isoformat(),
            "params": chosen, "chosen_by": "train" if best else "default_few_trades",
            "train_return_pct": round((best[0] - 1) * 100, 2) if best else None,
            "train_trades": best[3] if best else 0,
            "test_return_pct": round((curve[-1] - 1) * 100, 2),
            "test_trades": len(trades),
        })
        level *= curve[-1]
        i += test
    return {"folds": folds, "curve": oos_curve, "days": oos_days, "trades": oos_trades}


def calibration(series: list[Series], days: list[date]) -> dict[str, Any]:
    pairs: list[tuple[float, int]] = []
    by_status: dict[str, list[float]] = {}
    first, last = days[0], days[-1]
    for s in series:
        for i in range(0, len(s.candles) - CAL_FWD, CAL_STEP):
            day = _day(s.candles[i])
            if day < first or day > last or s.sig[i] is None:
                continue
            status, score = s.sig[i][0], s.sig[i][1]
            if status == "INSUFFICIENT DATA":
                continue
            fwd = (s.candles[i + CAL_FWD].close / s.candles[i].close * _fx_ratio(s, i, i + CAL_FWD) - 1) * 100
            pairs.append((score / 100, 1 if fwd > 0 else 0))
            by_status.setdefault(status, []).append(fwd)
    return {
        "forward_days": CAL_FWD,
        "step_days": CAL_STEP,
        **outcomes.brier(pairs),
        "by_status": {
            k: {"n": len(v), "avg_fwd_pct": round(statistics.fmean(v), 2), "up_pct": round(sum(1 for x in v if x > 0) / len(v) * 100, 1)}
            for k, v in sorted(by_status.items())
        },
    }


def _series_out(days: list[date], curve: list[float]) -> list[float]:
    return [round((v - 1) * 100, 2) for v in curve]


def summarise(
    series: list[Series], days: list[date], params: dict[str, Any], btc: Series | None = None, regime: dict[date, bool] | None = None
) -> dict[str, Any]:
    fee, slip = params["fee_pct"] / 100, params["slippage_pct"] / 100
    wf = walk_forward(series, days, params["train_days"], params["test_days"], fee, slip, regime)
    oos_days: list[date] = wf["days"]
    if not oos_days:
        raise BacktestError("Η περίοδος είναι πολύ μικρή για walk-forward: μεγάλωσε το ιστορικό ή μίκρυνε το παράθυρο εκπαίδευσης")
    live_curve, live_trades, live_in = _run_window(series, oos_days, LIVE_RULE, fee, slip, regime)
    prev_curve, prev_trades, prev_in = _run_window(series, oos_days, PREVIOUS_RULE, fee, slip, regime)
    btc = btc or next((s for s in series if s.symbol == "BTC"), None)
    btc_curve = [buy_hold(btc, oos_days)[d] for d in oos_days] if btc else None
    holds = [buy_hold(s, oos_days) for s in series]
    ew_curve = [statistics.fmean(h[d] for h in holds) for d in oos_days]
    in_sample = [f["train_return_pct"] for f in wf["folds"] if f["train_return_pct"] is not None]

    def block(curve: list[float], trades: list[Trade]) -> dict[str, Any]:
        return {"return_pct": round((curve[-1] - 1) * 100, 2), "max_drawdown_pct": max_drawdown(curve), **trade_stats(trades)}

    step = max(1, len(oos_days) // 400)
    idx = list(range(0, len(oos_days), step))
    if idx[-1] != len(oos_days) - 1:
        idx.append(len(oos_days) - 1)
    trades_sorted = sorted(wf["trades"], key=lambda t: t.entry_day, reverse=True)
    return {
        "period": {"from": oos_days[0].isoformat(), "to": oos_days[-1].isoformat(), "days": len(oos_days)},
        "walk_forward": block(wf["curve"], wf["trades"]),
        "live_rule": {**block(live_curve, live_trades), "params": LIVE_RULE, "exposure_pct": round(live_in / (len(oos_days) * len(series)) * 100, 1)},
        "previous_rule": {**block(prev_curve, prev_trades), "params": PREVIOUS_RULE, "exposure_pct": round(prev_in / (len(oos_days) * len(series)) * 100, 1)},
        "benchmarks": {
            "btc": {"return_pct": round((btc_curve[-1] - 1) * 100, 2), "max_drawdown_pct": max_drawdown(btc_curve)} if btc_curve else None,
            "equal_weight": {"return_pct": round((ew_curve[-1] - 1) * 100, 2), "max_drawdown_pct": max_drawdown(ew_curve)},
            "cash": {"return_pct": 0.0, "max_drawdown_pct": 0.0},
        },
        "overfitting": {
            "avg_train_return_pct": round(statistics.fmean(in_sample), 2) if in_sample else None,
            "avg_test_return_pct": round(statistics.fmean(f["test_return_pct"] for f in wf["folds"]), 2),
        },
        "folds": wf["folds"],
        "chart": {
            "days": [oos_days[i].isoformat() for i in idx],
            "walk_forward": [_series_out(oos_days, wf["curve"])[i] for i in idx],
            "live_rule": [_series_out(oos_days, live_curve)[i] for i in idx],
            "previous_rule": [_series_out(oos_days, prev_curve)[i] for i in idx],
            "btc": [_series_out(oos_days, btc_curve)[i] for i in idx] if btc_curve else None,
            "equal_weight": [_series_out(oos_days, ew_curve)[i] for i in idx],
        },
        "calibration": calibration(series, days),
        "trades": [
            {"symbol": t.symbol, "entry_day": t.entry_day.isoformat(), "exit_day": t.exit_day.isoformat(), "score": t.score,
             "return_pct": t.ret_pct, "reason": t.reason, "reason_label": EXIT_EL.get(t.reason, t.reason),
             "mae_pct": t.mae_pct, "mfe_pct": t.mfe_pct, "hold_days": t.hold_days}
            for t in trades_sorted[:MAX_TRADES_STORED]
        ],
        "trades_total": len(wf["trades"]),
        "per_symbol": [
            {"symbol": s.symbol, "pair": s.pair, "candles": len(s.candles),
             "first_day": _day(s.candles[0]).isoformat() if s.candles else None,
             "fx_known": all(f is not None for f in s.fx)}
            for s in series
        ],
        "limits": [
            "Δοκιμάζεται μόνο το τεχνικό κομμάτι: θεμελιώδη, ειδήσεις, ρευστότητα και τάση 4ώρου δεν έχουν αξιόπιστο δωρεάν ιστορικό.",
            "Τα νομίσματα είναι τα σημερινά (όσα «πέθαναν» δεν είναι μέσα): τα αποτελέσματα βγαίνουν λίγο καλύτερα από την πραγματικότητα.",
            "Οι χρεώσεις και το slippage είναι αυτά που όρισες· στην πράξη μπορεί να είναι χειρότερα.",
            "Τα αποτελέσματα του παρελθόντος δεν προβλέπουν τα μελλοντικά.",
        ],
    }


# ---------------------------------------------------------------- params & runs


def validate(raw: dict[str, Any]) -> dict[str, Any]:
    syms = raw.get("symbols") or []
    if not isinstance(syms, list) or not syms:
        raise BacktestError("Διάλεξε τουλάχιστον ένα νόμισμα")
    clean = []
    for s in syms:
        if not isinstance(s, str) or not s.strip().isalnum() or len(s.strip()) > 15:
            raise BacktestError("Μη έγκυρο σύμβολο νομίσματος")
        if s.strip().upper() not in clean:
            clean.append(s.strip().upper())
    if len(clean) > MAX_SYMBOLS:
        raise BacktestError(f"Έως {MAX_SYMBOLS} νομίσματα ανά δοκιμή")
    out: dict[str, Any] = {"symbols": clean}
    defaults = {"history_days": 1000, "train_days": 365, "test_days": 90, "fee_pct": None, "slippage_pct": 0.1}
    for k, (lo, hi) in LIMITS.items():
        v = raw.get(k, defaults[k])
        if v is None:
            raise BacktestError("Συμπλήρωσε τη χρέωση ανά κίνηση (%): δεν κάνουμε δοκιμές με άγνωστες χρεώσεις")
        try:
            v = float(v)
        except (TypeError, ValueError) as e:
            raise BacktestError("Μη έγκυρος αριθμός") from e
        if not (lo <= v <= hi):
            limits = f"από {lo:g} έως {hi:g}".replace(".", ",")
            raise BacktestError(f"{LIMIT_EL[k]}: βάλε τιμή {limits}")
        out[k] = int(v) if k.endswith("_days") else v
    if out["train_days"] + out["test_days"] > out["history_days"]:
        raise BacktestError("Εκπαίδευση + δοκιμή δεν χωράνε στο ιστορικό που διάλεξες")
    return out


def default_fee_pct(db: Session) -> float | None:
    from app.services import portfolio as port

    v = port.active_venue(db)
    if v is None:
        return None
    side = v.flat_fee_pct if v.fee_model == "flat" else v.taker_fee_pct  # entries at the open: market orders
    return float(side) if side is not None else None


def suggestions(db: Session) -> list[str]:
    cycle = db.scalar(select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial"))).order_by(ResearchCycle.id.desc()).limit(1))
    out = ["BTC", "ETH"]
    if cycle is not None:
        rows = db.scalars(
            select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id, AssetAssessment.stage.in_(("candidate", "analysed")))
            .order_by(AssetAssessment.composite_score.desc().nulls_last(), AssetAssessment.technical_score.desc().nulls_last())
        ).all()
        for a in rows:
            if a.symbol not in out and a.candle_pair:
                out.append(a.symbol)
    return out[:30]


class DataSource:
    """What a run needs from the outside: pairs and daily candles."""

    def __init__(self, pairs: Callable[[], dict[str, str]], candles: history.CandleSource, close: Callable[[], None]) -> None:
        self.pairs, self.candles, self.close = pairs, candles, close


def default_data() -> DataSource:
    from app.providers.binance import Binance
    from app.providers.registry import record_status

    b = Binance(on_status=record_status)

    def pairs() -> dict[str, str]:
        rank = {q: i for i, q in enumerate(PAIR_QUOTES)}
        best: dict[str, tuple[int, str]] = {}
        for p in b.exchange_info():
            if p.trading and p.quote in rank and (p.base not in best or rank[p.quote] < best[p.base][0]):
                best[p.base] = (rank[p.quote], p.symbol)
        return {k: v for k, (_, v) in best.items()}

    return DataSource(pairs, history.binance_source(b), b.close)


DataFactory = Callable[[], DataSource]


def _touch(db: Session, run: BacktestRun, progress: int, stage: str) -> None:
    run.progress, run.stage, run.heartbeat_at = progress, stage, utcnow()
    db.commit()


def execute(run_id: int, factory: DataFactory = default_data, now: datetime | None = None) -> None:
    """Run one backtest in its own session. Never raises; failures are stored on the run."""
    with session_factory()() as db:
        run = db.get(BacktestRun, run_id)
        if run is None or run.status != "running":
            return
        src: DataSource | None = None
        try:
            p = run.params
            src = factory()
            _touch(db, run, 2, "pairs")
            pairs = src.pairs()
            now = now or utcnow()
            end = datetime(now.year, now.month, now.day, tzinfo=UTC)  # closed daily candles only
            start = end - timedelta(days=p["history_days"] + WINDOW)
            eur_raw = history.safe(lambda: src.candles(history.EURUSDT, "1d", start, end)) or []
            eurusdt = {_day(c): c.close for c in eur_raw}
            btc_pair = pairs.get("BTC")
            btc_candles = history.closed_in(src.candles(btc_pair, "1d", start, end), "1d", start, end) if btc_pair else []
            regime = rule.regime_by_day(btc_candles)
            if not regime:
                raise BacktestError("Δεν βρέθηκε ιστορικό του Bitcoin: ο κανόνας της εφαρμογής το χρειάζεται")
            btc = build_series("BTC", btc_pair or "", btc_candles, eurusdt, signals=False)
            series: list[Series] = []
            missing: list[str] = []
            for k, sym in enumerate(p["symbols"]):
                _touch(db, run, 5 + int(80 * k / len(p["symbols"])), f"candles:{sym}")
                pair = pairs.get(sym)
                if not pair:
                    missing.append(sym)
                    continue
                candles = history.closed_in(src.candles(pair, "1d", start, end), "1d", start, end)
                if len(candles) < MIN_DAILY_CANDLES + 30:
                    missing.append(sym)
                    continue
                series.append(build_series(sym, pair, candles, eurusdt))
            if not series:
                raise BacktestError("Δεν βρέθηκαν αρκετά ιστορικά κεριά για κανένα από τα νομίσματα")
            _touch(db, run, 88, "walk_forward")
            days = [end.date() - timedelta(days=p["history_days"] - i) for i in range(p["history_days"])]
            result = summarise(series, days, p, btc, regime)
            result["missing_symbols"] = missing
            result["fx_note"] = None if eurusdt else "Δεν βρέθηκαν ισοτιμίες EURUSDT: οι αποδόσεις είναι στο νόμισμα του ζεύγους."
            run.result, run.status, run.progress, run.stage = result, "done", 100, "done"
            run.finished_at = utcnow()
            db.commit()
            _notify_done(db, run)
        except (BacktestError, ProviderError) as e:
            db.rollback()
            run = db.get(BacktestRun, run_id)
            if run is not None:
                run.status, run.error, run.finished_at = "failed", str(e)[:300], utcnow()
                db.commit()
        except Exception as e:  # noqa: BLE001 - stored, then logged
            log.exception("Backtest failed")
            db.rollback()
            run = db.get(BacktestRun, run_id)
            if run is not None:
                run.status, run.error, run.finished_at = "failed", f"Απρόσμενο σφάλμα: {type(e).__name__}", utcnow()
                db.commit()
        finally:
            if src is not None:
                src.close()


def _notify_done(db: Session, run: BacktestRun) -> None:
    from app.services import notifications

    user = db.get(User, run.user_id)
    if user is None:
        return
    try:
        notifications.notify(
            db, user, "learning", f"backtest:{run.id}", "Το backtest τελείωσε",
            "Τα αποτελέσματα είναι έτοιμα στο Backtesting Lab.", link="/backtesting",
        )
    except Exception:  # noqa: BLE001 - a notification never fails the run
        log.warning("Backtest notification failed", exc_info=True)


def release_stale(db: Session, now: datetime | None = None) -> None:
    now = now or utcnow()
    for r in db.scalars(select(BacktestRun).where(BacktestRun.status == "running")).all():
        if now - r.heartbeat_at > STALE_AFTER:
            r.status, r.error, r.finished_at = "failed", "Διακόπηκε (η εφαρμογή έκλεισε ή κόλλησε)", now
    db.commit()


Runner = Callable[[int], None]


def thread_runner(run_id: int) -> None:
    threading.Thread(target=execute, args=(run_id,), name=f"backtest-{run_id}", daemon=True).start()


def start(db: Session, user: User, raw: dict[str, Any], runner: Runner = thread_runner) -> BacktestRun:
    params = validate(raw)
    release_stale(db)
    if db.scalar(select(BacktestRun.id).where(BacktestRun.status == "running").limit(1)) is not None:
        raise BacktestError("Τρέχει ήδη ένα backtest: περίμενε να τελειώσει")
    run = BacktestRun(user_id=user.id, status="running", progress=0, stage="queued", params=params, engine_version=ENGINE_VERSION)
    db.add(run)
    db.flush()
    old = db.scalars(select(BacktestRun).where(BacktestRun.status != "running").order_by(BacktestRun.id.desc()).offset(KEEP_RUNS - 1)).all()
    for r in old:
        db.delete(r)
    from app.services import audit

    audit.record(db, "backtest.started", user_id=user.id, symbols=len(params["symbols"]))
    db.commit()
    runner(run.id)
    return run


def run_out(r: BacktestRun, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": r.id, "created_at": r.created_at, "finished_at": r.finished_at, "status": r.status,
        "progress": r.progress, "stage": r.stage, "params": r.params, "error": r.error, "engine_version": r.engine_version,
    }
    res = r.result or {}
    if r.status == "done":
        out["headline"] = {
            "walk_forward_pct": (res.get("walk_forward") or {}).get("return_pct"),
            "live_rule_pct": (res.get("live_rule") or {}).get("return_pct"),
            "btc_pct": ((res.get("benchmarks") or {}).get("btc") or {}).get("return_pct"),
            "trades": (res.get("walk_forward") or {}).get("trades"),
        }
    if full:
        out["result"] = r.result
    return out
