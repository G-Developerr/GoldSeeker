"""Which assets each venue lists, from public endpoints (no API keys).

The simple Revolut and Crypto.com apps publish no list: the owner maintains it in
the dashboard. Assets on a venue without listing data are marked "availability
unverified" instead of being assumed available.
"""

from __future__ import annotations

from app.providers.base import HttpProvider, require
from app.providers.binance import Binance

# Kraken uses legacy asset codes for a few assets.
KRAKEN_ALIASES = {
    "XBT": "BTC",
    "XXBT": "BTC",
    "XETH": "ETH",
    "XXDG": "DOGE",
    "XDG": "DOGE",
    "ZEUR": "EUR",
    "ZUSD": "USD",
    "XXRP": "XRP",
    "XLTC": "LTC",
    "XXLM": "XLM",
}

QUOTES_OF_INTEREST = {"EUR", "USDT", "USDC", "USD", "BTC"}


class Kraken(HttpProvider):
    key = "kraken_public"
    base_url = "https://api.kraken.com"
    requests_per_second = 1.0

    def listed_bases(self) -> set[str]:
        f = self.get_json("/0/public/AssetPairs")
        require(isinstance(f.data, dict) and isinstance(f.data.get("result"), dict), self.key, "result")
        bases = set()
        for p in f.data["result"].values():
            if not isinstance(p, dict) or p.get("status", "online") != "online":
                continue
            wsname = p.get("wsname")
            if isinstance(wsname, str) and "/" in wsname:
                base, quote = wsname.split("/", 1)
            else:
                base, quote = str(p.get("base", "")), str(p.get("quote", ""))
            base, quote = KRAKEN_ALIASES.get(base, base).upper(), KRAKEN_ALIASES.get(quote, quote).upper()
            if quote in QUOTES_OF_INTEREST and base:
                bases.add(base)
        return bases


class CryptoCom(HttpProvider):
    key = "cryptocom_public"
    base_url = "https://api.crypto.com"
    requests_per_second = 2.0

    def listed_bases(self) -> set[str]:
        f = self.get_json("/exchange/v1/public/get-instruments")
        result = f.data.get("result") if isinstance(f.data, dict) else None
        data = result.get("data") if isinstance(result, dict) else None
        require(isinstance(data, list), self.key, "instruments")
        bases = set()
        for i in data:
            if not isinstance(i, dict):
                continue
            if str(i.get("inst_type", "")).upper() not in ("CCY_PAIR", "SPOT"):
                continue
            if i.get("tradable") is False:
                continue
            base, quote = str(i.get("base_ccy", "")).upper(), str(i.get("quote_ccy", "")).upper()
            if base and quote in QUOTES_OF_INTEREST:
                bases.add(base)
        return bases


class RevolutXMarket(HttpProvider):
    """The exchange's public prices: no key, nothing about any account. Only the names of the coins are read.
    Format from developer.revolut.com ("Get all tickers"), checked against the live answer on 2026-12-25."""

    key = "revolut_x_public"
    base_url = "https://revx.revolut.com"
    requests_per_second = 1.0

    def listed_bases(self) -> set[str]:
        f = self.get_json("/api/1.0/public/tickers", {"region": "EEA"})
        data = f.data.get("data") if isinstance(f.data, dict) else None
        require(isinstance(data, list), self.key, "tickers")
        bases = set()
        for t in data:
            symbol = t.get("symbol") if isinstance(t, dict) and t.get("region", "EEA") == "EEA" else None
            base, _, quote = symbol.upper().partition("/") if isinstance(symbol, str) else ("", "", "")
            if base and quote in QUOTES_OF_INTEREST:
                bases.add(base)
        return bases


def binance_listed_bases(b: Binance) -> set[str]:
    return {p.base for p in b.exchange_info() if p.trading and p.quote in QUOTES_OF_INTEREST}
