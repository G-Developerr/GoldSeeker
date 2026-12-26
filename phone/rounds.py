"""What the market looked like every three hours, kept for a GoldSeeker that was closed at the time.

Runs in the free GitHub Actions of the public page's repository, whether the owner's computer and phone are on or not.
When one of them opens, it does the rounds of research that it missed, each on the data of its own hour
(backend/app/services/missed.py). Here nothing is decided: only public, impersonal data is written down, the same
for everybody. No key, nothing of the owner: neither the platform nor the coins of anyone are known here, so every
platform's list and every coin of the market's list is kept.

A round belongs to a slot of three hours (00, 03, … UTC) and is written once. GitHub starts late or skips now and then:
the workflow asks every half hour and the first one that finds the slot empty fills it.

    python rounds.py <folder>
"""

from __future__ import annotations

import gzip
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import mirror

FORMAT = 1
EVERY = timedelta(hours=3)
KEEP = timedelta(days=8)
COINS = 250  # as many as a scan looks at
BINANCE = "https://data-api.binance.vision"
MARKETS = "https://api.coingecko.com/api/v3"
QUOTES = ("USDT", "USDC", "FDUSD", "EUR")  # in the order of preference of a scan (research.PAIR_QUOTES)
LISTED = {"EUR", "USDT", "USDC", "USD", "BTC", "FDUSD"}
# (interval, its length, how many of them: what a scan reads, and what passes until the oldest round is dropped)
CANDLES = (("1d", timedelta(days=1), 365 + 10), ("4h", timedelta(hours=4), 200 + 54))
FIELDS = (0, 1, 2, 3, 4, 5, 7, 8, 10)  # of a candle: when it opened, its prices, volumes, trades, taker volume
OF_A_COIN = (
    "id", "symbol", "name", "current_price", "market_cap", "market_cap_rank", "total_volume", "circulating_supply", "total_supply",
    "max_supply", "ath_change_percentage", "last_updated", "price_change_percentage_24h_in_currency",
    "price_change_percentage_7d_in_currency", "price_change_percentage_30d_in_currency", "sparkline_in_7d",
)  # fmt: skip


def ask(url: str, patience: int = 4) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; public-mirror)", "Accept": "application/json"})
    for n in range(patience):
        try:
            with urllib.request.urlopen(request, timeout=40) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code not in (418, 429) or n == patience - 1:
                raise
            time.sleep(25 * (n + 1) if e.code in (418, 429) else 3)
        except OSError:
            if n == patience - 1:
                raise
            time.sleep(3)
    raise AssertionError


def some(row: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    return {k: row[k] for k in names if k in row}


def rounded(v: Any) -> Any:
    return float(f"{v:.6g}") if isinstance(v, float) else v


def coins() -> list[dict[str, Any]]:
    q = {"vs_currency": "eur", "order": "market_cap_desc", "per_page": COINS, "page": 1, "price_change_percentage": "24h,7d,30d", "sparkline": "true"}
    out = []
    for c in ask(f"{MARKETS}/coins/markets?{urllib.parse.urlencode(q)}"):
        kept = some(c, OF_A_COIN)
        week = (c.get("sparkline_in_7d") or {}).get("price") or []
        kept["sparkline_in_7d"] = {"price": [rounded(v) for v in week[::-4][::-1]]}  # the app draws 42 of its 168 hours
        out.append(kept)
    if len(out) < COINS // 2:
        raise ValueError(f"only {len(out)} coins")
    return out


def lists() -> dict[str, Any]:
    """The coins of each platform, in the form of its own answer. One that does not answer is left out."""
    out: dict[str, Any] = {}

    def kraken() -> Any:
        found = ask("https://api.kraken.com/0/public/AssetPairs", 2)["result"]
        return {"result": {k: some(p, ("status", "wsname", "base", "quote")) for k, p in found.items()}}

    def crypto_com() -> Any:
        found = ask("https://api.crypto.com/exchange/v1/public/get-instruments", 2)["result"]["data"]
        return {"result": {"data": [some(i, ("inst_type", "tradable", "base_ccy", "quote_ccy")) for i in found if i.get("inst_type") in ("CCY_PAIR", "SPOT")]}}

    def revolut_x() -> Any:
        found = ask("https://revx.revolut.com/api/1.0/public/tickers?region=EEA", 2)["data"]
        return {"data": [some(t, ("symbol", "region")) for t in found]}

    for read in (kraken, crypto_com, revolut_x):
        try:
            out[read.__name__] = read()
        except Exception as e:  # noqa: BLE001 - one platform must not stop the others
            print(f"{read.__name__}: {type(e).__name__} {e}")
    return out


def news() -> dict[str, str]:
    out = {}
    for url, hours in mirror.SOURCES.items():
        if hours == mirror.NEWS:
            try:
                out[url] = mirror.headlines(mirror.read(url)[0]).decode()
            except Exception as e:  # noqa: BLE001
                print(f"{url}: {type(e).__name__} {e}")
    return out


def best_pairs(info: list[dict[str, Any]]) -> dict[str, str]:
    """The pair of each coin that a scan would read (research._best_pairs)."""
    best: dict[str, tuple[int, str]] = {}
    for p in info:
        if p["status"] == "TRADING" and p["quoteAsset"] in QUOTES:
            mine = (QUOTES.index(p["quoteAsset"]), p["symbol"])
            if p["baseAsset"] not in best or mine[0] < best[p["baseAsset"]][0]:
                best[p["baseAsset"]] = mine
    return {base: pair for base, (_, pair) in best.items()}


def short(v: Any, digits: int = 6) -> str:
    """Volumes with six digits; the prices stay as they came."""
    return f"{float(v):.{digits}g}"


def line(row: list[Any]) -> str:
    at, o, h, low, c, volume, quote, trades, taker = (row[i] for i in FIELDS)
    return ",".join((str(at // 60_000), *(p.rstrip("0").rstrip(".") if "." in p else p for p in (o, h, low, c)), short(volume), short(quote), str(trades), short(taker)))


def candles(pair: str) -> tuple[str, dict[str, str] | None]:
    try:
        return pair, {name: "\n".join(line(r) for r in ask(f"{BINANCE}/api/v3/klines?symbol={urllib.parse.quote(pair)}&interval={name}&limit={most}")) for name, _, most in CANDLES}
    except Exception as e:  # noqa: BLE001
        print(f"{pair}: {type(e).__name__} {e}")
        return pair, None


def record() -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
    """(the market now, the candles until now). The last candle of each pair has not closed: it goes with the round, as it is now."""
    world = ask(f"{MARKETS}/global")["data"]
    market = coins()
    at = datetime.now(UTC)
    info = [some(s, ("symbol", "baseAsset", "quoteAsset", "status")) for s in ask(f"{BINANCE}/api/v3/exchangeInfo?permissions=SPOT")["symbols"] if s["quoteAsset"] in LISTED]
    pairs = best_pairs(info)
    wanted = sorted({pairs[s] for c in market if (s := str(c["symbol"]).upper()) in pairs})
    with ThreadPoolExecutor(6) as pool:
        read = {pair: got for pair, got in pool.map(candles, wanted) if got}
    if len(read) < len(wanted) * 0.9:
        raise ValueError(f"candles of {len(read)} pairs out of {len(wanted)}")
    book = {b["symbol"]: some(b, ("symbol", "bidPrice", "askPrice")) for b in ask(f"{BINANCE}/api/v3/ticker/bookTicker") if b["symbol"] in read}
    names = ("total_market_cap", "total_volume")
    small = {k: {"eur": (world.get(k) or {}).get("eur")} for k in names}
    return {
        "format": FORMAT, "at": at.isoformat(timespec="seconds"),
        "global": {"data": {**small, **some(world, ("market_cap_percentage", "market_cap_change_percentage_24h_usd"))}},
        "coins": market, "pairs": info, "book": book, "lists": lists(), "news": news(),
        "now": {pair: {name: text.rsplit("\n", 1)[-1] for name, text in got.items()} for pair, got in read.items()},
    }, read  # fmt: skip


def pack(v: Any) -> bytes:
    return gzip.compress(json.dumps(v, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0)


def slot(now: datetime) -> str:
    return (now - (now - datetime(2026, 1, 1, tzinfo=UTC)) % EVERY).strftime("%Y%m%dT%H")


def main(folder: Path, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    folder.mkdir(parents=True, exist_ok=True)
    index = folder / "index.json"
    listed = json.loads(index.read_text("utf-8")) if index.is_file() else {}
    rounds = {k: r for k, r in listed.get("rounds", {}).items() if (folder / r["file"]).is_file()} if listed.get("format") == FORMAT else {}
    if slot(now) in rounds:
        print("This round is written already")
        return
    market, read = record()
    file = f"{slot(now)}.json.gz"
    (folder / file).write_bytes(pack(market))
    (folder / "candles.json.gz").write_bytes(pack({"format": FORMAT, "at": market["at"], "pairs": read}))
    rounds[slot(now)] = {"file": file, "at": market["at"]}
    rounds = {k: r for k, r in sorted(rounds.items()) if now - datetime.fromisoformat(r["at"]) < KEEP}
    for f in folder.glob("*.json.gz"):
        if f.name != "candles.json.gz" and f.name not in {r["file"] for r in rounds.values()}:
            f.unlink()
    index.write_text(json.dumps({"format": FORMAT, "candles": "candles.json.gz", "rounds": rounds}, indent=1), "utf-8")
    print(f"{file}: {len(market['coins'])} coins, {len(read)} pairs, {len(market['lists'])} platforms, {len(market['news'])} feeds")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
