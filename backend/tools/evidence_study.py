# ruff: noqa: E501
"""Repeats the study behind app/services/evidence.py: did the target come before the stop?

    python tools/evidence_study.py FOLDER      (from backend/; downloads about 45 files of daily candles there once)

Free, public Binance candles only. The plan, the limits and what the result cannot say are in
docs/SIGNAL_STUDY.md, "Target or stop first". The numbers are for reading: no rule, score or limit is chosen here.
"""

from __future__ import annotations

import json
import random
import statistics
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.providers.binance import Candle  # noqa: E402
from app.services.evidence import HORIZON_DAYS, MIN_SCORE, band  # noqa: E402
from app.services.technical import MIN_DAILY_CANDLES, analyse, technical_status  # noqa: E402

# Large coins of 2018-2021, with many that later collapsed, so that not only survivors are counted.
COINS = (
    "BTC ETH BNB XRP ADA LTC LINK TRX XLM ETC EOS NEO IOTA QTUM ZEC DASH XMR ONT ICX VET BAT ZIL DOGE ATOM ALGO MATIC "
    "WAVES XTZ BCH SOL DOT AVAX UNI AAVE FIL LUNA FTT SAND MANA AXS NEAR THETA EGLD KSM COMP"
).split()
DAY_MS = 86_400_000
LAST_DAY = date(2026, 12, 20)
PERIODS = {"2018-06 to 2023-12": (date(2018, 6, 1), date(2023, 12, 31)), "2024-01 on (shown in the app)": (date(2024, 1, 1), LAST_DAY)}
COST = 0.0019  # fee and spread, each side
APART_DAYS = 7  # at most one case per coin in this many days
HALT_DAYS = 3  # after a longer halt the same pair may be another coin (LUNA)
DRAWS = 4000


def fetch(folder: Path, coin: str) -> None:
    file = folder / f"{coin}USDT.json"
    if file.exists():
        return
    out: list[list[Any]] = []
    start = 0
    with httpx.Client(base_url="https://data-api.binance.vision", timeout=30) as http:
        while True:
            q: dict[str, str | int] = {"symbol": f"{coin}USDT", "interval": "1d", "limit": 1000, "startTime": start}
            r = http.get("/api/v3/klines", params=q)
            r.raise_for_status()
            rows = r.json()
            out += rows
            if len(rows) < 1000:
                break
            start = rows[-1][0] + DAY_MS
            time.sleep(0.2)
    file.write_text(json.dumps(out))


@dataclass
class Day:
    day: date
    open: float
    high: float
    low: float
    close: float
    score: int = 0
    stop: float | None = None
    target: float | None = None
    above_ema200: bool | None = None


def signals(file: Path) -> tuple[str, list[Day]]:
    """What the app would have said each evening, from the 365 days it would have seen."""
    candles: list[Candle] = []
    for k in json.loads(file.read_text()):
        at = datetime.fromtimestamp(k[0] / 1000, UTC)
        if at.date() > LAST_DAY or (candles and (at - candles[-1].open_time).days > HALT_DAYS):
            break
        candles.append(Candle(open_time=at, open=float(k[1]), high=float(k[2]), low=float(k[3]), close=float(k[4]),
                              volume=float(k[5]), quote_volume=float(k[7])))  # fmt: skip
    out = []
    for i, c in enumerate(candles):
        d = Day(c.open_time.date(), c.open, c.high, c.low, c.close)
        if i + 1 >= MIN_DAILY_CANDLES:
            a = analyse(candles[max(0, i + 1 - 365) : i + 1])
            if a.ema_200:
                d.above_ema200 = c.close > a.ema_200
            if technical_status(a) == "WAIT FOR CONFIRMATION":
                d.score, d.stop, d.target = a.score, a.invalidation, a.resistance
        out.append(d)
    return file.stem.removesuffix("USDT"), out


@dataclass
class Case:
    coin: str
    day: date
    reward_risk: float
    btc_above: bool
    first: str  # target, stop, both (same day: unknown order), none
    result_pct: float


def cases(coin: str, days: list[Day], btc: dict[date, bool]) -> Iterator[Case]:
    last: date | None = None
    for i in range(len(days) - HORIZON_DAYS - 1):
        d, entry = days[i], days[i + 1].open
        if d.score < MIN_SCORE or not d.stop or not d.target or (last and (d.day - last).days < APART_DAYS):
            continue
        if not d.stop < entry < d.target:
            continue
        last = d.day
        if d.day not in btc:
            continue
        window = days[i + 1 : i + 1 + HORIZON_DAYS]
        first, out = "none", window[-1].close
        for w in window:
            stopped, reached = w.low <= d.stop, w.high >= d.target
            if stopped or reached:
                first = "both" if stopped and reached else "stop" if stopped else "target"
                out = min(d.stop, w.open) if stopped else d.target
                break
        result = (out / entry * (1 - COST) / (1 + COST) - 1) * 100
        yield Case(coin, d.day, (d.target - entry) / (entry - d.stop), btc[d.day], first, result)


def describe(found: list[Case]) -> str:
    """Shares with a 95 % range over whole calendar months: coins move together, days are not independent."""
    months: dict[tuple[int, int], list[Case]] = {}
    for c in found:
        months.setdefault((c.day.year, c.day.month), []).append(c)
    parts = [(sum(c.first == "target" for c in v), sum(c.result_pct for c in v), len(v)) for v in months.values()]
    rng = random.Random(7)  # noqa: S311 - repeatable draws, not a secret
    shares, means = [], []
    for _ in range(DRAWS):
        z = [rng.choice(parts) for _ in parts]
        n = sum(p[2] for p in z)
        shares.append(sum(p[0] for p in z) / n * 100)
        means.append(sum(p[1] for p in z) / n)
    shares.sort(), means.sort()
    lo, hi = int(0.025 * DRAWS), int(0.975 * DRAWS)
    pct = {k: 100 * sum(c.first == k for c in found) / len(found) for k in ("target", "stop", "both", "none")}
    return (
        f"{len(found):4} cases {len(months):3} months | target {pct['target']:5.1f} % ({shares[lo]:.1f}..{shares[hi]:.1f})"
        f" stop {pct['stop']:5.1f} % same day {pct['both']:.1f} % neither {pct['none']:.1f} %"
        f" | average {statistics.fmean(c.result_pct for c in found):+.2f} % ({means[lo]:+.1f}..{means[hi]:+.1f})"
    )


def main() -> None:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda c: fetch(folder, c), COINS))
    with ProcessPoolExecutor(3) as work:
        found = dict(work.map(signals, [folder / f"{c}USDT.json" for c in COINS]))
    btc = {d.day: d.above_ema200 for d in found["BTC"] if d.above_ema200 is not None}
    every = [c for coin, days in found.items() for c in cases(coin, days, btc)]
    for name, (start, end) in PERIODS.items():
        print(name)
        for above in (True, False):
            for key in ("low", "mid", "high"):
                group = [c for c in every if start <= c.day <= end and c.btc_above is above and band(c.reward_risk) == key]
                if group:
                    print(f"  BTC {'above' if above else 'below'} EMA200, reward/risk {key:4}: {describe(group)}")


if __name__ == "__main__":
    main()
