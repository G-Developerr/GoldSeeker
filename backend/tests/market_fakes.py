"""Deterministic fake market data served through httpx.MockTransport.

No network access: every provider adapter talks to this handler in tests.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx

from app.providers.binance import Binance
from app.providers.coingecko import CoinGecko
from app.providers.listings import CryptoCom, Kraken, RevolutXMarket
from app.providers.registry import Providers

DAY_MS = 86_400_000


def series(kind: str, n: int, start: float = 100.0) -> list[float]:
    """Closing prices. kinds: uptrend, pullback, downtrend, flat, pegged, pump."""
    out = []
    p = start
    for i in range(n):
        wave = math.sin(i / 4.0) * 0.012
        if kind == "uptrend":
            p *= 1.0025 + wave
        elif kind == "downtrend":
            p *= 0.9975 + wave
        elif kind == "flat":
            p *= 1.0 + wave
        elif kind == "pullback":  # healthy uptrend, cooling off over the last days
            p *= (1.0035 + wave) if i < n - 12 else (0.9965 + wave / 3)
        elif kind == "pegged":  # stablecoin behaviour under an innocent name
            p = start * (1 + math.sin(i) * 0.0002)
        elif kind == "pump":
            p *= (1.0 + wave) if i < n - 1 else 1.35
        out.append(p)
    return out


def klines_payload(closes: list[float], interval_ms: int = DAY_MS) -> list[list]:
    end = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp() * 1000)
    rows = []
    prev = closes[0]
    for i, c in enumerate(closes):
        o = prev
        h, low = max(o, c) * 1.01, min(o, c) * 0.99
        t = end - (len(closes) - i) * interval_ms
        vol = 1000.0
        rows.append(
            [
                t,
                f"{o}",
                f"{h}",
                f"{low}",
                f"{c}",
                f"{vol}",
                t + interval_ms - 1,
                f"{vol * c}",
                10,
                f"{vol * 0.5}",
                f"{vol * c * 0.5}",
                "0",
            ]
        )
        prev = c
    return rows


def _in_range(closes: list[float], q: dict[str, str]) -> list[list]:
    """Daily candles up to today, only those asked for (questions about a past period)."""
    now = int(datetime.now(UTC).timestamp() * 1000)
    shift = (now // DAY_MS + 1) * DAY_MS - int(datetime(2026, 12, 1, tzinfo=UTC).timestamp() * 1000)
    rows = [[r[0] + shift, *r[1:]] for r in klines_payload(closes)]
    start, end = int(q["startTime"]), int(q.get("endTime", now))
    return [r for r in rows if start <= r[0] <= end][: int(q["limit"])]


def supply_chart(jumps: dict[int, float] | None = None) -> dict[str, list[list[float]]]:
    """A year of a supply that hardly moves. `jumps`: days ago -> percent of new coins on that day."""
    today = int(datetime.now(UTC).timestamp() * 1000) // DAY_MS * DAY_MS
    supply, prices, caps = 1e6, [], []
    for ago in range(364, -1, -1):
        supply *= 1.00001 + (jumps or {}).get(ago, 0.0) / 100
        t = today - ago * DAY_MS
        prices.append([t, 2.0])
        caps.append([t, 2.0 * supply])
    return {"prices": prices, "market_caps": caps}


@dataclass
class Coin:
    symbol: str
    kind: str = "uptrend"
    market_cap: float = 5e9
    volume: float = 2e8
    change_24h: float = 1.0
    binance: bool = True
    name: str | None = None
    days: int = 365
    cg_price_factor: float = 1.0  # != 1: CoinGecko describes a different coin than Binance


@dataclass
class FakeMarket:
    coins: list[Coin]
    unlisted: list[Coin] = field(default_factory=list)  # outside the top 250: only found by search
    fail: set[str] = field(default_factory=set)  # e.g. {"coingecko", "binance", "global", "klines:SOLUSDT"}
    spreads: dict[str, float] = field(default_factory=dict)  # pair -> spread %
    calls: list[str] = field(default_factory=list)
    eur_per_usdt: float = 1.0  # CoinGecko prices are in EUR, Binance candles in USDT
    revolut_x: list[str] | None = None  # its public pairs, or no answer

    def handler(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        q = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        self.calls.append(f"{host}{path}")
        if host == "api.coingecko.com":
            if "coingecko" in self.fail or (path.endswith("/global") and "global" in self.fail):
                return httpx.Response(503)
            if path.endswith("/global"):
                return _json(
                    {
                        "data": {
                            "total_market_cap": {"eur": 2.9e12},
                            "total_volume": {"eur": 9e10},
                            "market_cap_percentage": {"btc": 56.4, "eth": 11.2},
                            "market_cap_change_percentage_24h_usd": 1.3,
                        }
                    }
                )
            if path.endswith("/search"):
                word = q["query"].lower()
                every = [*self.coins, *self.unlisted]
                hits = [c for c in every if word in c.symbol.lower() or word in (c.name or c.symbol).lower()]
                return _json(
                    {
                        "coins": [
                            {
                                "id": c.symbol.lower(),
                                "symbol": c.symbol,
                                "name": c.name or c.symbol.title(),
                                "market_cap_rank": 300,
                            }
                            for c in hits
                        ]
                    }
                )
            if path.endswith("/market_chart"):
                return _json(supply_chart())
            if path.endswith("/coins/markets"):
                if q.get("page") not in (None, "1"):
                    return _json([])
                now = datetime.now(UTC).isoformat()
                return _json(
                    [
                        {
                            "id": c.symbol.lower(),
                            "symbol": c.symbol.lower(),
                            "name": c.name or c.symbol.title(),
                            "current_price": series(c.kind, c.days)[-1]
                            * (self.eur_per_usdt * c.cg_price_factor),
                            "market_cap": c.market_cap,
                            "total_volume": c.volume,
                            "market_cap_rank": i + 1,
                            "price_change_percentage_24h_in_currency": c.change_24h,
                            "price_change_percentage_7d_in_currency": 3.0,
                            "price_change_percentage_30d_in_currency": 8.0,
                            "last_updated": now,
                            "circulating_supply": 1_000_000.0,
                            "sparkline_in_7d": {"price": series(c.kind, 168)},
                            "ath_change_percentage": -50.0,
                        }
                        for i, c in enumerate(
                            self.coins
                            if "ids" not in q
                            else [
                                c
                                for c in [*self.coins, *self.unlisted]
                                if c.symbol.lower() in q["ids"].split(",")
                            ]
                        )
                    ]
                )
        if host == "data-api.binance.vision":
            if "binance" in self.fail:
                return httpx.Response(503)
            if path == "/api/v3/exchangeInfo":
                syms = []
                for c in self.coins:
                    if c.binance:
                        syms.append(
                            {
                                "symbol": f"{c.symbol}USDT",
                                "baseAsset": c.symbol,
                                "quoteAsset": "USDT",
                                "status": "TRADING",
                            }
                        )
                        syms.append(
                            {
                                "symbol": f"{c.symbol}EUR",
                                "baseAsset": c.symbol,
                                "quoteAsset": "EUR",
                                "status": "TRADING",
                            }
                        )
                return _json({"symbols": syms})
            if path == "/api/v3/klines":
                sym = q["symbol"]
                if f"klines:{sym}" in self.fail:
                    return httpx.Response(400)
                if sym == "EURUSDT":
                    days = [1 / self.eur_per_usdt] * 1000
                    if q["interval"] == "5m":
                        return _json([[int(q["endTime"]) + 1 - 300_000, *klines_payload(days[:1])[0][1:]]])
                    return _json(_in_range(days, q))
                coin = next(c for c in self.coins if f"{c.symbol}USDT" == sym)
                if "startTime" in q and q["interval"] == "1d":
                    return _json(_in_range(series(coin.kind, coin.days), q))
                n = int(q["limit"]) if q["interval"] == "1d" else 200
                n = min(n, coin.days) if q["interval"] == "1d" else n
                closes = series(coin.kind, n)
                parts = {"5m": 288, "15m": 96, "1h": 24, "4h": 6, "1d": 1}
                ms = 7 * DAY_MS if q["interval"] == "1w" else DAY_MS // parts[q["interval"]]
                if q["interval"] == "5m" and q["limit"] == "1":  # the price at a full five minutes
                    last = klines_payload(series(coin.kind, coin.days), ms)[-1]
                    return _json([[int(q["endTime"]) + 1 - ms, *last[1:]]])
                return _json(klines_payload(closes, ms))
            if path == "/api/v3/ticker/price" and "symbols" in q:
                at = f"https://{host}{path}?symbol="
                each = [self.handler(httpx.Request("GET", at + s)) for s in json.loads(q["symbols"])]
                bad = any(r.status_code != 200 for r in each)
                return httpx.Response(400) if bad else _json([r.json() for r in each])
            if path == "/api/v3/ticker/price":
                sym = q["symbol"]
                if sym == "EURUSDT":
                    return _json({"symbol": sym, "price": f"{1 / self.eur_per_usdt}"})
                hit = next((c for c in self.coins if sym in (f"{c.symbol}USDT", f"{c.symbol}EUR")), None)
                if hit is None or not hit.binance:
                    return httpx.Response(400)
                rate = self.eur_per_usdt if sym.endswith("EUR") else 1
                return _json({"symbol": sym, "price": f"{series(hit.kind, hit.days)[-1] * rate}"})
            if path == "/api/v3/ticker/bookTicker":
                if f"book:{q['symbol']}" in self.fail:
                    return httpx.Response(400)
                if f"emptybook:{q['symbol']}" in self.fail:
                    return _json({"symbol": q["symbol"], "bidPrice": "0.00000000", "askPrice": "1.0"})
                spread = self.spreads.get(q["symbol"], 0.02) / 100
                return _json(
                    {
                        "symbol": q["symbol"],
                        "bidPrice": f"{100 * (1 - spread / 2)}",
                        "askPrice": f"{100 * (1 + spread / 2)}",
                    }
                )
        if host == "api.kraken.com":
            return _json(
                {
                    "error": [],
                    "result": {
                        "XXBTZEUR": {"wsname": "XBT/EUR", "status": "online"},
                        "XETHZEUR": {"wsname": "ETH/EUR", "status": "online"},
                        "SOLEUR": {"wsname": "SOL/EUR", "status": "online"},
                        "OLDEUR": {"wsname": "OLD/EUR", "status": "delisted"},
                    },
                }
            )
        if host == "api.crypto.com":
            return _json(
                {
                    "code": 0,
                    "result": {
                        "data": [
                            {
                                "inst_type": "CCY_PAIR",
                                "base_ccy": "BTC",
                                "quote_ccy": "USD",
                                "tradable": True,
                            },
                            {
                                "inst_type": "CCY_PAIR",
                                "base_ccy": "CRO",
                                "quote_ccy": "USDT",
                                "tradable": True,
                            },
                            {"inst_type": "PERPETUAL_SWAP", "base_ccy": "ETH", "quote_ccy": "USD"},
                        ]
                    },
                }
            )
        if host == "revx.revolut.com" and self.revolut_x is not None:
            return _json({"data": [{"symbol": s, "region": "EEA"} for s in self.revolut_x]})
        return httpx.Response(404)

    def providers(self, on_status: Callable | None = None) -> Providers:
        t = httpx.MockTransport(self.handler)
        kw: dict = {
            "transport": t,
            "sleep": lambda _s: None,
            "requests_per_second": 0,
            "on_status": on_status,
        }
        return Providers(
            coingecko=CoinGecko(**kw), binance=Binance(**kw), kraken=Kraken(**kw), cryptocom=CryptoCom(**kw),
            revolut_x=RevolutXMarket(**kw),
        )

    def factory(self, record: bool = False) -> Callable[[], Providers]:
        if record:
            from app.providers.registry import record_status

            return lambda: self.providers(on_status=record_status)
        return self.providers


def _json(data: object) -> httpx.Response:
    return httpx.Response(
        200, content=json.dumps(data).encode(), headers={"content-type": "application/json"}
    )


def default_coins() -> list[Coin]:
    return [
        Coin("BTC", "uptrend", market_cap=1.5e12, volume=3e10),
        Coin("ETH", "uptrend", market_cap=4e11, volume=1.5e10),
        Coin("USDT", "flat", market_cap=1.4e11, volume=5e10, name="Tether"),
        Coin("SOL", "pullback", market_cap=8e10, volume=3e9),
        Coin("ADA", "pullback", market_cap=2e10, volume=8e8),
        Coin("DOWN", "downtrend", market_cap=2e9, volume=1e8),
        Coin("PUMP", "pump", market_cap=1e9, volume=2e8),
        Coin("TINY", "uptrend", market_cap=1e7, volume=1e6),
        Coin("NEWC", "uptrend", market_cap=5e8, volume=5e7, days=60),
        Coin("NOBN", "uptrend", market_cap=6e8, volume=5e7, binance=False),
        Coin("WBTC", "uptrend", market_cap=1e10, volume=3e8, name="Wrapped Bitcoin"),
    ]
