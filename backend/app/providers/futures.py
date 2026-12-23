"""Perpetual futures as others trade them: funding and open positions.

Public data, no key. Nothing is traded here, and the app never trades futures.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.providers.base import HttpProvider, require, to_float


def closed_here(key: str, error: str | None) -> bool:
    """Binance Futures refuses some countries (HTTP 451). Kraken is then used alone: nothing to repair."""
    return key == BinanceFutures.key and (error or "").endswith("HTTP 451")


@dataclass
class Perpetual:
    base: str  # ticker as the exchange writes it
    mark_usd: float
    funding_8h_pct: float | None  # what buyers pay sellers every 8 hours; negative: sellers pay
    open_usd: float | None  # value of the open positions


class KrakenFutures(HttpProvider):
    key = "kraken_futures"
    base_url = "https://futures.kraken.com"
    requests_per_second = 1.0
    NAMES = {"XBT": "BTC", "XDG": "DOGE"}

    def perpetuals(self) -> list[Perpetual]:
        d = self.get_json("/derivatives/api/v3/tickers").data
        require(isinstance(d, dict) and isinstance(d.get("tickers"), list), self.key, "tickers")
        out = []
        for t in d["tickers"]:
            name = str(t.get("symbol", "")).upper() if isinstance(t, dict) else ""
            mark = to_float(t.get("markPrice")) if name.startswith("PF_") and name.endswith("USD") else None
            if not mark or mark <= 0 or t.get("suspended"):
                continue
            base = name[3:-3]
            rate, held = to_float(t.get("fundingRate")), to_float(t.get("openInterest"))
            # The rate is dollars per coin per hour.
            funding = rate / mark * 8 * 100 if rate is not None else None
            coins = held * mark if held is not None else None
            out.append(Perpetual(self.NAMES.get(base, base), mark, funding, coins))
        return out


class BinanceFutures(HttpProvider):
    key = "binance_futures"
    base_url = "https://fapi.binance.com"
    requests_per_second = 2.0

    def perpetuals(self) -> list[Perpetual]:
        rows = self.get_json("/fapi/v1/premiumIndex").data
        hours = self.get_json("/fapi/v1/fundingInfo").data
        require(isinstance(rows, list) and isinstance(hours, list), self.key, "premium index")
        # Only the pairs that do not pay every 8 hours are named there.
        every = {
            str(h.get("symbol")): to_float(h.get("fundingIntervalHours"))
            for h in hours if isinstance(h, dict)
        }
        out = []
        for r in rows:
            name = str(r.get("symbol", "")) if isinstance(r, dict) else ""
            if not name.endswith("USDT"):
                continue
            mark, rate = to_float(r.get("markPrice")), to_float(r.get("lastFundingRate"))
            if not mark or mark <= 0 or rate is None:
                continue
            out.append(Perpetual(name[:-4], mark, rate * 100 * 8 / (every.get(name) or 8), None))
        return out
