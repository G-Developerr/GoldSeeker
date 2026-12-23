"""CoinGecko market data. Works without a key (strict limits) or with a free Demo key."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime

from app.providers.base import HttpProvider, require, to_float


@dataclass(frozen=True)
class MarketRow:
    coingecko_id: str
    symbol: str
    name: str
    price_eur: float | None
    market_cap_eur: float | None
    volume_24h_eur: float | None
    change_24h_pct: float | None
    change_7d_pct: float | None
    change_30d_pct: float | None
    ath_change_pct: float | None
    circulating_supply: float | None
    total_supply: float | None
    max_supply: float | None
    last_updated: str | None
    rank: int | None
    sparkline_7d: tuple[float, ...] | None = None  # CoinGecko returns it in USD: shape only


@dataclass(frozen=True)
class CoinDetail:
    coingecko_id: str
    description: str | None
    categories: tuple[str, ...]
    homepage: str | None
    github_repos: tuple[str, ...]
    circulating: float | None
    total: float | None
    max_supply: float | None
    market_cap_eur: float | None
    fdv_eur: float | None


def _downsample(values: list[float], points: int = 42) -> tuple[float, ...] | None:
    clean = [v for v in values if isinstance(v, (int, float)) and v > 0]
    if len(clean) < 8:
        return None
    if len(clean) <= points:
        return tuple(float(v) for v in clean)
    step = (len(clean) - 1) / (points - 1)
    return tuple(float(clean[round(i * step)]) for i in range(points))


def _https(url: object) -> str | None:
    return url if isinstance(url, str) and url.startswith("https://") and len(url) < 500 else None


def _plain(text: str) -> str:
    """CoinGecko descriptions contain HTML links: keep the words only."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


@dataclass(frozen=True)
class GlobalMarket:
    total_market_cap_eur: float | None
    total_volume_eur: float | None
    btc_dominance_pct: float | None
    eth_dominance_pct: float | None
    market_cap_change_24h_pct: float | None
    retrieved_at: datetime


class CoinGecko(HttpProvider):
    key = "coingecko_demo"
    base_url = "https://api.coingecko.com/api/v3"
    requests_per_second = 0.4  # ~24/min, inside the free tier
    rate_limit_backoff_s = 20.0  # keyless limits reset per minute

    def __init__(self, api_key: str | None = None, **kw):  # type: ignore[no-untyped-def]
        self._api_key = api_key
        super().__init__(**kw)

    def extra_headers(self) -> dict[str, str]:
        return {"x-cg-demo-api-key": self._api_key} if self._api_key else {}

    def find(self, query: str) -> MarketRow | None:
        """One coin by exact symbol or name; the largest when several share it. None = no such coin."""
        q = query.strip().lower()[:40]
        f = self.get_json("/search", {"query": q})
        require(isinstance(f.data, dict) and isinstance(f.data.get("coins"), list), self.key, "search")
        hits = [
            c
            for c in f.data["coins"]
            if isinstance(c, dict)
            and c.get("id")
            and q in (str(c.get("symbol")).lower(), str(c.get("name")).lower())
        ]
        if not hits:
            return None
        best = min(hits, key=lambda c: c.get("market_cap_rank") or 10**9)
        rows, _ = self.markets(ids=[str(best["id"])])
        return rows[0] if rows else None

    def markets(
        self, pages: int = 1, per_page: int = 250, ids: list[str] | None = None,
        sector: str | None = None,
    ) -> tuple[list[MarketRow], datetime]:
        rows: list[MarketRow] = []
        retrieved = None
        for page in range(1, pages + 1):
            f = self.get_json(
                "/coins/markets",
                {
                    "vs_currency": "eur",
                    "order": "market_cap_desc",
                    "per_page": per_page,
                    "page": page,
                    "price_change_percentage": "24h,7d,30d",
                    "sparkline": "true",
                    **({"ids": ",".join(ids)} if ids else {}),
                    **({"category": sector} if sector else {}),
                },
            )
            retrieved = f.retrieved_at
            require(isinstance(f.data, list), self.key, "markets list")
            for c in f.data:
                if not isinstance(c, dict) or not c.get("id") or not c.get("symbol"):
                    continue
                rank = c.get("market_cap_rank")
                rows.append(
                    MarketRow(
                        coingecko_id=str(c["id"]),
                        symbol=str(c["symbol"]).upper(),
                        name=str(c.get("name") or c["id"])[:120],
                        price_eur=to_float(c.get("current_price")),
                        market_cap_eur=to_float(c.get("market_cap")),
                        volume_24h_eur=to_float(c.get("total_volume")),
                        change_24h_pct=to_float(c.get("price_change_percentage_24h_in_currency")),
                        change_7d_pct=to_float(c.get("price_change_percentage_7d_in_currency")),
                        change_30d_pct=to_float(c.get("price_change_percentage_30d_in_currency")),
                        ath_change_pct=to_float(c.get("ath_change_percentage")),
                        circulating_supply=to_float(c.get("circulating_supply")),
                        total_supply=to_float(c.get("total_supply")),
                        max_supply=to_float(c.get("max_supply")),
                        last_updated=str(c["last_updated"]) if c.get("last_updated") else None,
                        rank=rank if isinstance(rank, int) else None,
                        sparkline_7d=_downsample(
                            (c.get("sparkline_in_7d") or {}).get("price") or []
                            if isinstance(c.get("sparkline_in_7d"), dict) else []
                        ),
                    )
                )
            if len(f.data) < per_page:
                break
        assert retrieved is not None
        return rows, retrieved

    def contracts(self) -> dict[str, dict[str, str]]:
        """Network -> contract address -> coin id: which token is the real one, whatever its name says."""
        f = self.get_json("/coins/list", {"include_platform": "true"})
        require(isinstance(f.data, list) and len(f.data) > 0, self.key, "coins list")
        out: dict[str, dict[str, str]] = {}
        for c in f.data:
            if not isinstance(c, dict) or not c.get("id") or not isinstance(c.get("platforms"), dict):
                continue
            for network, address in c["platforms"].items():
                if network and isinstance(address, str) and address:
                    out.setdefault(str(network), {})[address] = str(c["id"])
        return out

    def coin_detail(self, coingecko_id: str) -> CoinDetail:
        f = self.get_json(
            f"/coins/{coingecko_id}",
            {"localization": "false", "tickers": "false", "market_data": "true",
             "community_data": "false", "developer_data": "false", "sparkline": "false"},
        )
        d = f.data
        require(isinstance(d, dict) and d.get("id") == coingecko_id, self.key, "coin detail")
        links = d.get("links") if isinstance(d.get("links"), dict) else {}
        repos = links.get("repos_url") if isinstance(links.get("repos_url"), dict) else {}
        md = d.get("market_data") if isinstance(d.get("market_data"), dict) else {}

        def eur(key: str) -> float | None:
            v = md.get(key)
            return to_float(v.get("eur")) if isinstance(v, dict) else None

        desc = (d.get("description") or {}).get("en") if isinstance(d.get("description"), dict) else None
        homepages = [h for h in links.get("homepage") or [] if _https(h)]
        cats = [str(c)[:60] for c in d.get("categories") or [] if c]
        return CoinDetail(
            coingecko_id=coingecko_id,
            description=_plain(desc)[:1200] if desc else None,
            categories=tuple(cats[:12]),
            homepage=homepages[0] if homepages else None,
            github_repos=tuple(r for r in (repos.get("github") or []) if _https(r))[:10],
            circulating=to_float(md.get("circulating_supply")),
            total=to_float(md.get("total_supply")),
            max_supply=to_float(md.get("max_supply")),
            market_cap_eur=eur("market_cap"),
            fdv_eur=eur("fully_diluted_valuation"),
        )

    def supply_history(self, coingecko_id: str) -> list[tuple[date, float]]:
        """Coins in circulation on each day of the last year: market value / price. Days for which the
        source gives no market value are left out; empty = it does not know this coin's supply."""
        f = self.get_json(
            f"/coins/{coingecko_id}/market_chart",
            {"vs_currency": "usd", "days": "365", "interval": "daily"},
        )
        d = f.data
        ok = isinstance(d, dict) and all(isinstance(d.get(k), list) for k in ("prices", "market_caps"))
        require(ok, self.key, "market chart")
        prices = {p[0]: to_float(p[1]) for p in d["prices"] if isinstance(p, list) and len(p) == 2}
        out = []
        for m in d["market_caps"]:
            if not isinstance(m, list) or len(m) != 2 or not isinstance(m[0], (int, float)):
                continue
            price, value = prices.get(m[0]), to_float(m[1])
            if price and value and price > 0 and value > 0:
                out.append((datetime.fromtimestamp(m[0] / 1000, UTC).date(), value / price))
        return out

    def global_market(self) -> GlobalMarket:
        f = self.get_json("/global")
        d = f.data.get("data") if isinstance(f.data, dict) else None
        require(isinstance(d, dict), self.key, "global data")
        mc, vol, dom = (d.get(k) for k in ("total_market_cap", "total_volume", "market_cap_percentage"))
        mc, vol, dom = (x if isinstance(x, dict) else {} for x in (mc, vol, dom))
        return GlobalMarket(
            total_market_cap_eur=to_float(mc.get("eur")),
            total_volume_eur=to_float(vol.get("eur")),
            btc_dominance_pct=to_float(dom.get("btc")),
            eth_dominance_pct=to_float(dom.get("eth")),
            market_cap_change_24h_pct=to_float(d.get("market_cap_change_percentage_24h_usd")),
            retrieved_at=f.retrieved_at,
        )
