"""Binance public market data (no API key).

Uses data-api.binance.vision, Binance's official endpoint for public market data only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.providers.base import (
    HttpProvider,
    ProviderDataError,
    ProviderError,
    ProviderRefused,
    require,
    to_float,
)


@dataclass(frozen=True)
class Candle:
    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float  # base-asset volume
    quote_volume: float
    trades: int | None = None
    taker_quote: float | None = None  # part of quote_volume where the buyer took the price on offer


@dataclass(frozen=True)
class PairInfo:
    symbol: str
    base: str
    quote: str
    trading: bool


@dataclass(frozen=True)
class Ticker:
    symbol: str
    last: float
    quote_volume: float
    change_pct: float | None


class Binance(HttpProvider):
    key = "binance_public"
    base_url = "https://data-api.binance.vision"
    requests_per_second = 8.0

    def exchange_info(self) -> list[PairInfo]:
        f = self.get_json("/api/v3/exchangeInfo", {"permissions": "SPOT"})
        require(isinstance(f.data, dict) and isinstance(f.data.get("symbols"), list), self.key, "symbols")
        out = []
        for s in f.data["symbols"]:
            if not isinstance(s, dict) or not all(k in s for k in ("symbol", "baseAsset", "quoteAsset")):
                continue
            out.append(
                PairInfo(
                    symbol=str(s["symbol"]),
                    base=str(s["baseAsset"]).upper(),
                    quote=str(s["quoteAsset"]).upper(),
                    trading=s.get("status") == "TRADING",
                )
            )
        return out

    def klines(
        self,
        symbol: str,
        interval: str = "1d",
        limit: int = 365,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Candle]:
        """Candles, oldest first. With `start`/`end` (UTC), the candles opening in that range."""
        require(interval in {"5m", "15m", "1h", "4h", "1d", "1w"}, self.key, "interval")
        params: dict[str, object] = {"symbol": symbol, "interval": interval, "limit": min(limit, 1000)}
        if start is not None:
            params["startTime"] = int(start.timestamp() * 1000)
        if end is not None:
            params["endTime"] = int(end.timestamp() * 1000) - 1
        f = self.get_json("/api/v3/klines", params)
        require(isinstance(f.data, list), self.key, "klines list")
        candles = []
        for row in f.data:
            if not isinstance(row, list) or len(row) < 8:
                continue
            vals = [to_float(x) for x in row[1:6]] + [to_float(row[7])]
            if any(v is None for v in vals) or not isinstance(row[0], int):
                continue
            o, h, low, c, v, qv = vals  # type: ignore[misc]
            if not (low <= min(o, c) and h >= max(o, c) and low > 0):  # type: ignore[operator]
                continue  # internally inconsistent candle: skip rather than trust
            trades = row[8] if len(row) > 8 and isinstance(row[8], int) and row[8] >= 0 else None
            taker = to_float(row[10]) if len(row) > 10 else None
            if taker is not None and not 0 <= taker <= qv * 1.000001:  # type: ignore[operator]
                taker = None
            candles.append(
                Candle(datetime.fromtimestamp(row[0] / 1000, UTC), o, h, low, c, v, qv, trades, taker)  # type: ignore[arg-type]
            )
        return candles

    def tickers_24h(self) -> dict[str, Ticker]:
        f = self.get_json("/api/v3/ticker/24hr", {"type": "MINI"})
        require(isinstance(f.data, list), self.key, "ticker list")
        out: dict[str, Ticker] = {}
        for t in f.data:
            if not isinstance(t, dict) or "symbol" not in t:
                continue
            last, qv = to_float(t.get("lastPrice")), to_float(t.get("quoteVolume"))
            if last is None or qv is None:
                continue
            op = to_float(t.get("openPrice"))
            change = ((last - op) / op * 100) if op else None
            out[str(t["symbol"])] = Ticker(str(t["symbol"]), last, qv, change)
        return out

    def price(self, symbol: str) -> float | None:
        """Last traded price of one pair (None when the answer is unusable)."""
        f = self.get_json("/api/v3/ticker/price", {"symbol": symbol})
        if not isinstance(f.data, dict):
            return None
        p = to_float(f.data.get("price"))
        return p if p and p > 0 else None

    def prices(self, symbols: list[str]) -> dict[str, float]:
        """Last traded price of many pairs in one request (a pair without a usable price is left out).
        Binance refuses the whole request when it does not know one of the pairs."""
        f = self.get_json("/api/v3/ticker/price", {"symbols": json.dumps(symbols, separators=(",", ":"))})
        require(isinstance(f.data, list), self.key, "price list")
        rows = [t for t in f.data if isinstance(t, dict) and "symbol" in t]
        found = {str(t["symbol"]): to_float(t.get("price")) for t in rows}
        return {s: p for s, p in found.items() if p and p > 0}

    def closes(self, symbols: list[str], at: datetime) -> dict[str, float]:
        """The price of each pair at `at`, a full five minutes of the clock that has passed: the same answer
        whenever it is asked. A pair without a usable price is left out. When the exchange stops answering in
        the middle, what came counts."""
        found: dict[str, float] = {}
        for s in symbols:
            try:
                last = self.klines(s, "5m", 1, end=at)[-1:]
            except (ProviderRefused, ProviderDataError):
                continue
            except ProviderError:
                if not found:
                    raise
                break
            if last and last[0].open_time == at - timedelta(minutes=5):
                found[s] = last[0].close
        return found

    def spread_pct(self, symbol: str) -> float | None:
        """Best bid/ask spread in percent, from the live order book."""
        f = self.get_json("/api/v3/ticker/bookTicker", {"symbol": symbol})
        if not isinstance(f.data, dict):
            return None
        bid, ask = to_float(f.data.get("bidPrice")), to_float(f.data.get("askPrice"))
        if not bid or not ask or ask < bid:
            return None
        return (ask - bid) / ((ask + bid) / 2) * 100
