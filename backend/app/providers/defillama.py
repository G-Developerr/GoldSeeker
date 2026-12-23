"""DeFiLlama public API (free, keyless): TVL, fees, revenue and security breaches.

The whole protocol list is downloaded once and indexed by CoinGecko id, so looking up one coin
costs nothing extra. Amounts are in US dollars, as DeFiLlama publishes them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from app.providers.base import HttpProvider, require, to_float


@dataclass
class DefiEntity:
    kind: str  # "protocol" | "chain"
    llama_id: str  # "parent#aave", "182" or "chain:Ethereum"
    name: str
    url: str | None = None
    tvl: float | None = None
    tvl_prev_week: float | None = None
    tvl_prev_month: float | None = None
    fees_30d: float | None = None
    revenue_30d: float | None = None
    children: list[str] = field(default_factory=list)


@dataclass
class Hack:
    """A breach as DeFiLlama records it. `ids`: the protocols it belongs to; empty when not said."""

    day: datetime
    name: str
    amount_usd: float | None
    returned_usd: float | None
    kind: str | None
    target: str | None
    ids: tuple[str, ...] = ()


@dataclass
class ChainSize:
    name: str
    coin_id: str | None  # CoinGecko id of the coin its fees are paid in
    tvl: float


@dataclass
class Activity:
    week: float | None
    month: float | None
    month_before: float | None


def _add(a: float | None, b: float | None) -> float | None:
    if b is None:
        return a
    return (a or 0.0) + b


class DefiLlama(HttpProvider):
    key = "defillama"
    base_url = "https://api.llama.fi"
    requests_per_second = 1.0
    timeout_s = 60.0  # the protocol lists are several MB

    def build_index(self) -> dict[str, DefiEntity]:
        """CoinGecko id -> protocol/chain with TVL, plus 30-day fees and revenue where known."""
        lite = self.get_json("/lite/protocols2", {"b": "2"}).data
        require(isinstance(lite, dict) and isinstance(lite.get("protocols"), list), self.key, "protocols")
        by_gecko: dict[str, DefiEntity] = {}
        by_llama: dict[str, DefiEntity] = {}
        incomplete_week: set[str] = set()
        incomplete_month: set[str] = set()

        for p in lite.get("parentProtocols") or []:
            if isinstance(p, dict) and p.get("gecko_id") and p.get("id"):
                name = str(p.get("name") or p["id"])[:120]
                e = DefiEntity("protocol", str(p["id"]), name, _url(p.get("url")))
                by_gecko.setdefault(str(p["gecko_id"]), e)
                by_llama[e.llama_id] = e

        for p in lite["protocols"]:
            if not isinstance(p, dict) or not p.get("defillamaId"):
                continue
            tvl, week, month = (to_float(p.get(k)) for k in ("tvl", "tvlPrevWeek", "tvlPrevMonth"))
            parent = by_llama.get(str(p.get("parentProtocol") or ""))
            if parent is not None:
                parent.tvl = _add(parent.tvl, tvl)
                parent.tvl_prev_week = _add(parent.tvl_prev_week, week)
                parent.tvl_prev_month = _add(parent.tvl_prev_month, month)
                # A child with TVL but no history (e.g. launched this month) would make the
                # parent's change look like growth (or hide a drop): then the change is unknown.
                if tvl:
                    if week is None:
                        incomplete_week.add(parent.llama_id)
                    if month is None:
                        incomplete_month.add(parent.llama_id)
                parent.children.append(str(p["defillamaId"]))
                by_llama[str(p["defillamaId"])] = parent
            elif p.get("geckoId"):
                e = DefiEntity("protocol", str(p["defillamaId"]), str(p.get("name") or "")[:120],
                               _url(p.get("url")), tvl, week, month)
                by_gecko.setdefault(str(p["geckoId"]), e)
                by_llama[e.llama_id] = e

        for e in by_llama.values():
            if e.llama_id in incomplete_week:
                e.tvl_prev_week = None
            if e.llama_id in incomplete_month:
                e.tvl_prev_month = None

        chains = self.get_json("/v2/chains").data
        if isinstance(chains, list):
            for c in chains:
                if isinstance(c, dict) and c.get("gecko_id") and c.get("name"):
                    name = str(c["name"])[:120]
                    e = DefiEntity("chain", f"chain:{name}", name, None, to_float(c.get("tvl")))
                    by_gecko.setdefault(str(c["gecko_id"]), e)

        for data_type, attr in (("dailyFees", "fees_30d"), ("dailyRevenue", "revenue_30d")):
            overview = self.get_json(
                "/overview/fees",
                {"excludeTotalDataChart": "true", "excludeTotalDataChartBreakdown": "true",
                 "dataType": data_type},
            ).data
            if not isinstance(overview, dict) or not isinstance(overview.get("protocols"), list):
                continue
            counted: set[tuple[str, str]] = set()
            for p in overview["protocols"]:
                if not isinstance(p, dict) or p.get("protocolType") == "chain":
                    continue
                total = to_float(p.get("total30d"))
                target = by_llama.get(str(p.get("parentProtocol") or "")) or by_llama.get(
                    str(p.get("defillamaId") or "")
                )
                key = (attr, str(p.get("defillamaId")))
                if target is None or total is None or key in counted:
                    continue
                counted.add(key)
                setattr(target, attr, _add(getattr(target, attr), total))
        return by_gecko

    def chains(self) -> list[ChainSize]:
        """Networks by the money locked in them, largest first."""
        data = self.get_json("/v2/chains").data
        require(isinstance(data, list) and len(data) > 0, self.key, "chains")
        out = []
        for c in data:
            tvl = to_float(c.get("tvl")) if isinstance(c, dict) else None
            if tvl and c.get("name"):
                coin = _text(c.get("gasTokenGeckoId") or c.get("gecko_id"))
                out.append(ChainSize(str(c["name"])[:60], coin, tvl))
        return sorted(out, key=lambda c: -c.tvl)

    def chain_history(self, chain: str) -> list[tuple[datetime, float]]:
        """Money locked per day (USD), oldest first."""
        data = self.get_json(f"/v2/historicalChainTvl/{quote(chain, safe='')}").data
        require(isinstance(data, list), self.key, "chain history")
        rows = [(to_float(d.get("date")), to_float(d.get("tvl"))) for d in data if isinstance(d, dict)]
        return sorted((datetime.fromtimestamp(at, UTC), tvl) for at, tvl in rows if at and tvl is not None)

    def chain_activity(self, chain: str, what: str) -> Activity:
        """`what`: "dexs" (exchange volume) or "fees". 30 days, and the 30 days before them (USD)."""
        data = self.get_json(
            f"/overview/{what}/{quote(chain, safe='')}",
            {"excludeTotalDataChart": "true", "excludeTotalDataChartBreakdown": "true"},
        ).data
        require(isinstance(data, dict), self.key, f"{what} of a chain")
        return Activity(*(to_float(data.get(k)) for k in ("total7d", "total30d", "total60dto30d")))

    def hacks(self) -> list[Hack]:
        """Every breach on record, newest first."""
        data = self.get_json("/hacks").data
        require(isinstance(data, list) and len(data) > 0, self.key, "hacks")
        out = []
        for h in data:
            at = to_float(h.get("date")) if isinstance(h, dict) else None
            if at is None or not h.get("name"):
                continue
            ids = tuple(str(h[k]) for k in ("defillamaId", "parentProtocolId") if h.get(k))
            out.append(Hack(
                datetime.fromtimestamp(at, UTC), str(h["name"])[:120],
                to_float(h.get("amount")), to_float(h.get("returnedFunds")),
                _text(h.get("classification")), _text(h.get("targetType")), ids,
            ))  # fmt: skip
        require(bool(out), self.key, "hacks")
        return sorted(out, key=lambda h: h.day, reverse=True)


def _text(v: Any) -> str | None:
    return v[:80] if isinstance(v, str) and v else None


def _url(v: Any) -> str | None:
    return v if isinstance(v, str) and v.startswith("https://") and len(v) < 500 else None
