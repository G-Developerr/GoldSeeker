"""Phase 3: news, fundamentals (tokenomics, DeFiLlama, GitHub), charts, sparklines."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetSparkline, NewsItem, SupplySnapshot
from app.providers.base import ProviderDataError
from app.providers.binance import Candle
from app.providers.coingecko import CoinGecko
from app.providers.defillama import DefiLlama
from app.providers.github import GitHub, parse_repo
from app.providers.rss import FEEDS, RssFeed, clean_url, parse_feed
from app.services import charts, fundamentals, news
from tests.market_fakes import FakeMarket, default_coins

KW: dict = {"sleep": lambda _s: None, "requests_per_second": 0}

RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>t</title>
<item><title>Solana network outage &amp; <b>recovery</b></title>
<link>https://news.example/sol?utm_source=rss&amp;id=1</link>
<description>&lt;p&gt;Validators restarted &lt;script&gt;x&lt;/script&gt;SOL.&lt;/p&gt;</description>
<pubDate>Mon, 21 Dec 2026 10:00:00 +0000</pubDate></item>
<item><title>Bitcoin hits record</title><link>http://insecure.example/btc</link></item>
<item><title>Exchange hacked, ETH drained</title><link>https://news.example/hack</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>blog</title>
<entry><title>Protocol upgrade</title><link href="https://blog.example/upgrade"/>
<updated>2026-12-20T08:00:00Z</updated><summary>Ethereum upgrade notes</summary></entry></feed>"""


# ---------------- RSS ----------------


def test_parse_rss_sanitises() -> None:
    items = parse_feed("x", RSS)
    assert [i.url for i in items] == ["https://news.example/sol?id=1", "https://news.example/hack"]
    first = items[0]
    assert first.title == "Solana network outage & recovery"
    assert "<" not in (first.summary or "") and "Validators restarted" in (first.summary or "")
    assert first.published_at is not None and first.published_at.tzinfo is not None


def test_parse_atom() -> None:
    (item,) = parse_feed("blog", ATOM)
    assert item.url == "https://blog.example/upgrade" and item.published_at is not None


def test_rss_rejects_entity_bombs_and_garbage() -> None:
    bomb = b"""<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>
    <rss><channel><item><title>&b;</title><link>https://x.example</link></item></channel></rss>"""
    with pytest.raises(ProviderDataError):
        parse_feed("x", bomb)
    with pytest.raises(ProviderDataError):
        parse_feed("x", b"not xml at all")


def test_clean_url() -> None:
    assert clean_url("https://a.example/p?utm_medium=rss&x=1#frag") == "https://a.example/p?x=1"


def test_risk_flags_and_tagging() -> None:
    assert news.risk_flags("Hackers drained $5M; SEC opens probe") == ["hack", "legal"]
    assert news.risk_flags("The second section of the report") == []
    aliases = [news.CoinAlias("BTC", "Bitcoin"), news.CoinAlias("LINK", "Chainlink"),
               news.CoinAlias("NEAR", "NEAR Protocol"), news.CoinAlias("SOL", "Solana")]
    assert news.tag_symbols("Bitcoin up, Chainlink flat, near-term $SOL", aliases) == ["BTC", "LINK", "SOL"]


def _feeds(body: bytes = RSS, fail: bool = False):  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if fail else httpx.Response(200, content=body)

    return lambda: [RssFeed(FEEDS[0], transport=httpx.MockTransport(handler), **KW)]


def test_news_refresh_dedupes_and_flags(db: Session) -> None:
    assert news.refresh(db, _feeds()) == 2
    assert news.refresh(db, _feeds()) == 0  # same URLs: stored once
    rows = {n.url: n for n in db.scalars(select(NewsItem)).all()}
    assert rows["https://news.example/hack"].flags == ["hack"]
    assert rows["https://news.example/sol?id=1"].flags == ["outage"]
    assert news.feed_state()["coindesk"]["ok"] is True


def test_news_feed_failure_is_reported(db: Session) -> None:
    assert news.refresh(db, _feeds(fail=True)) == 0
    assert news.feed_state()["coindesk"]["ok"] is False


def _override(client: TestClient, fm: FakeMarket, phase3=None, feeds=None) -> TestClient:  # type: ignore[no-untyped-def]
    from app.api import news as news_api
    from app.api import research as research_api
    from app.api import venues as venues_api

    app = client.app
    app.dependency_overrides[research_api.get_runner] = lambda: fm.factory()  # type: ignore[attr-defined]
    app.dependency_overrides[research_api.get_llm_factory] = lambda: lambda: None  # type: ignore[attr-defined]
    app.dependency_overrides[venues_api.get_listing_providers] = lambda: fm.factory()  # type: ignore[attr-defined]
    if phase3 is not None:
        app.dependency_overrides[research_api.get_phase3] = lambda: phase3  # type: ignore[attr-defined]
    app.dependency_overrides[news_api.get_feeds] = lambda: feeds or _feeds()  # type: ignore[attr-defined]
    return client


def test_news_api(owner_client: TestClient) -> None:
    c = _override(owner_client, FakeMarket(default_coins()))
    r = c.get("/api/news")
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 2 and body["refreshed_at"]
    flagged = c.get("/api/news?flagged=true").json()["items"]
    assert {f["label"] for n in flagged for f in n["flags"]} == {"Hack / κλοπή", "Διακοπή λειτουργίας"}
    assert flagged[0]["published_at"] is not None  # dated items first, undated last
    assert c.get("/api/news?symbol=bad sym").status_code == 422
    assert c.post("/api/news/refresh").json()["added"] == 0


def test_news_requires_login(client: TestClient) -> None:
    assert client.get("/api/news").status_code == 401


# ---------------- DeFiLlama / GitHub / CoinGecko detail ----------------

LITE = {
    "parentProtocols": [{"id": "parent#uni", "name": "Uni", "gecko_id": "uni", "url": "https://uni.example"}],
    "protocols": [
        {"defillamaId": "1", "name": "Uni V2", "parentProtocol": "parent#uni", "tvl": 100.0,
         "tvlPrevWeek": 100.0, "tvlPrevMonth": 200.0},
        {"defillamaId": "2", "name": "Uni V3", "parentProtocol": "parent#uni", "tvl": 300.0,
         "tvlPrevWeek": 300.0, "tvlPrevMonth": 600.0},
        {"defillamaId": "3", "name": "Solo", "geckoId": "solo", "tvl": 50.0},
    ],
}
CHAINS = [{"name": "Ethereum", "gecko_id": "ethereum", "tvl": 9e10}]
FEES = {"protocols": [
    {"defillamaId": "1", "parentProtocol": "parent#uni", "total30d": 10.0},
    {"defillamaId": "2", "parentProtocol": "parent#uni", "total30d": 30.0},
    {"defillamaId": "99", "protocolType": "chain", "total30d": 5.0},
]}


def _llama_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/lite/protocols2":
        return httpx.Response(200, json=LITE)
    if path == "/v2/chains":
        return httpx.Response(200, json=CHAINS)
    if path == "/overview/fees":
        return httpx.Response(200, json=FEES)
    return httpx.Response(404)


def test_defillama_index_aggregates_children() -> None:
    idx = DefiLlama(transport=httpx.MockTransport(_llama_handler), **KW).build_index()
    uni = idx["uni"]
    assert (uni.tvl, uni.tvl_prev_month, uni.fees_30d, uni.revenue_30d) == (400.0, 800.0, 40.0, 40.0)
    assert idx["solo"].tvl == 50.0 and idx["solo"].fees_30d is None
    assert idx["ethereum"].kind == "chain"


def test_parse_repo() -> None:
    assert parse_repo("https://github.com/Uniswap/v3-core") == ("Uniswap", "v3-core")
    assert parse_repo("https://github.com/Uniswap") is None
    assert parse_repo("https://evil.example/github.com/a/b") is None


def _phase3(sol_detail: dict | None = None, github_fail: bool = False) -> fundamentals.Phase3Factory:
    detail = sol_detail or {
        "id": "sol",
        "description": {"en": "Fast <a href='x'>chain</a>"},
        "categories": ["Smart Contract Platform"],
        "links": {"homepage": ["https://sol.example", ""], "repos_url": {"github": ["https://github.com/sol/core"]}},
        "market_data": {"circulating_supply": 100.0, "total_supply": 400.0, "max_supply": None,
                        "market_cap": {"eur": 1000.0}, "fully_diluted_valuation": {"eur": 4000.0}},
    }

    def cg(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/coins/sol"):
            return httpx.Response(200, json=detail)
        if request.url.path.endswith("/coins/sol/market_chart"):  # no market value: not guessed
            return httpx.Response(200, json={"prices": [[0, 1.0]], "market_caps": [[0, 0.0]]})
        return httpx.Response(404)

    def gh(request: httpx.Request) -> httpx.Response:
        if github_fail:
            return httpx.Response(503)
        if request.url.path == "/repos/sol/core":
            return httpx.Response(200, json={"full_name": "sol/core", "pushed_at": "2025-01-01T00:00:00Z",
                                             "stargazers_count": 10, "archived": False})
        if request.url.path == "/repos/sol/core/stats/participation":
            return httpx.Response(200, json={"all": [1] * 48 + [2, 2, 2, 2]})
        return httpx.Response(404)

    return lambda: fundamentals.Phase3Providers(
        coingecko=CoinGecko(transport=httpx.MockTransport(cg), **KW),
        defillama=DefiLlama(transport=httpx.MockTransport(_llama_handler), **KW),
        github=GitHub(transport=httpx.MockTransport(gh), **KW),
    )


@pytest.fixture(autouse=True)
def _clear_caches():  # type: ignore[no-untyped-def]
    fundamentals.clear_cache()
    charts.clear_cache()
    news.reset_state()
    yield
    fundamentals.clear_cache()
    charts.clear_cache()


def test_fundamentals_api_and_red_flags(owner_client: TestClient, db: Session) -> None:
    c = _override(owner_client, FakeMarket(default_coins()), phase3=_phase3())
    assert c.get("/api/research/assets/sol/fundamentals").status_code == 404  # no research yet
    assert c.post("/api/research/run").status_code == 200
    # A risk headline about SOL in the last 72 hours becomes a red flag.
    db.add(NewsItem(source="coindesk", url="https://n.example/1", title="SOL exploit", symbols=["SOL"],
                    flags=["hack"], published_at=utcnow(), fetched_at=utcnow()))
    db.commit()
    f = c.get("/api/research/assets/sol/fundamentals").json()
    assert f["description"] == "Fast chain" and f["homepage"] == "https://sol.example"
    t = f["tokenomics"]
    assert t["fdv_to_mcap"] == 4.0 and t["max"] is None and t["circulating_pct_of_max"] is None
    assert t["supply_change_30d_pct"] is None and t["supply_history_days"] >= 0  # needs our own history
    assert f["github"]["commits_4w"] == 8 and f["github"]["commits_52w"] == 56
    assert f["defi"] is None  # not in DeFiLlama: shown as missing, not guessed
    codes = {r["code"]: r["severity"] for r in f["red_flags"]}
    assert codes["news_hack"] == "critical" and "dilution" in codes and "code_stale" in codes
    assert f["errors"] == []


def test_fundamentals_keep_last_good_value_when_a_source_fails(owner_client: TestClient, db: Session) -> None:
    c = _override(owner_client, FakeMarket(default_coins()), phase3=_phase3())
    c.post("/api/research/run")
    assert c.get("/api/research/assets/sol/fundamentals").json()["github"]["repo"] == "sol/core"
    _override(c, FakeMarket(default_coins()), phase3=_phase3(github_fail=True))
    f = c.post("/api/research/assets/sol/fundamentals/refresh").json()
    assert f["errors"] == ["GitHub"] and f["github"]["repo"] == "sol/core"


def test_supply_change_from_own_snapshots(db: Session) -> None:
    today = utcnow().date()
    db.add_all([
        SupplySnapshot(coingecko_id="x", day=today - timedelta(days=35), circulating=100.0),
        SupplySnapshot(coingecko_id="x", day=today - timedelta(days=30), circulating=100.0),
        SupplySnapshot(coingecko_id="x", day=today, circulating=105.0),
    ])
    db.commit()
    assert fundamentals.supply_change(db, "x") == (5.0, 35)
    assert fundamentals.supply_change(db, "missing") == (None, 0)


# ---------------- Charts and sparklines ----------------


def test_the_chart_reaches_as_far_as_its_ranges() -> None:
    for name, r in charts.RANGES.items():
        assert r.limit <= 1000, name  # what the exchange gives in one answer
        if r.span:
            bars = r.span // charts.STEP[r.interval]
            assert 40 <= bars <= 400, name  # enough to have a shape, few enough to tell apart
            assert r.limit >= bars + 200, name  # the EMA200 from the first candle shown


@pytest.mark.parametrize("name", list(charts.RANGES))
def test_every_range_is_its_own_chart(owner_client: TestClient, name: str) -> None:
    charts.clear_cache()
    c = _override(owner_client, FakeMarket(default_coins(), eur_per_usdt=0.5))
    assert c.post("/api/research/run").status_code == 200
    d = c.get(f"/api/research/assets/sol/chart?range={name}").json()
    r = charts.RANGES[name]
    assert d["range"] == name and d["interval"] == r.interval and d["available"]
    step = d["candles"][1]["t"] - d["candles"][0]["t"]
    assert step == charts.STEP[r.interval].total_seconds()
    since = d["candles"][-1]["t"] - d["span_s"] if d["span_s"] else 0
    part = [x for x in d["candles"] if x["t"] > since]
    s = d["summary"]
    assert s["from"] == part[0]["t"]
    assert s["low"] == min(x["l"] for x in part) and s["high"] == max(x["h"] for x in part)
    assert s["change_pct"] == pytest.approx((part[-1]["c"] / part[0]["o"] - 1) * 100, abs=0.02)


def test_a_coin_younger_than_the_range_says_so_and_tiny_prices_keep_their_digits() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    ohlc = (0.00000392, 0.00000395, 0.00000391, 0.00000393)
    tiny = [Candle(start + timedelta(days=i), *ohlc, 1.0, 1.0) for i in range(40)]
    year = charts.build_chart(tiny, 0.9337, "1y")
    assert year["summary"]["whole"] is False and year["summary"]["from"] == int(start.timestamp())
    assert charts.build_chart(tiny, 0.9337, "1m")["summary"]["whole"] is True
    assert year["candles"][0]["o"] == pytest.approx(0.00000392 * 0.9337, rel=1e-7)
    assert charts.build_chart([], 1.0, "1d")["summary"] is None


def test_chart_api_in_euro(owner_client: TestClient) -> None:
    fm = FakeMarket(default_coins(), eur_per_usdt=0.5)
    c = _override(owner_client, fm)
    assert c.post("/api/research/run").status_code == 200
    r = c.get("/api/research/assets/sol/chart?range=6m")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available"] and body["pair"] == "SOLUSDT" and body["eur_per_quote"] == pytest.approx(0.5)
    last = body["candles"][-1]
    assert last["l"] <= min(last["o"], last["c"]) and last["h"] >= max(last["o"], last["c"])
    assert body["candles"][0]["ema200"] is None and last["ema20"] is not None
    assert set(body["levels"]) == {"support", "resistance", "invalidation"}
    detail = c.get("/api/research/assets/sol").json()
    assert detail["symbol"] == "SOL" and len(detail["history"]) == 1
    assert c.get("/api/research/assets/sol/chart?range=5m").status_code == 422
    assert c.get("/api/research/assets/BAD!/chart").status_code == 422
    assert c.get("/api/research/assets/unknown-coin").status_code == 404


def test_chart_unavailable_without_candles(owner_client: TestClient) -> None:
    c = _override(owner_client, FakeMarket(default_coins()))
    c.post("/api/research/run")
    body = c.get("/api/research/assets/usdt/chart").json()  # stablecoin: filtered before candles
    assert body["available"] is False and body["candles"] == [] and body["reason"]


def test_cycle_records_sparklines_and_supply(owner_client: TestClient, db: Session) -> None:
    c = _override(owner_client, FakeMarket(default_coins()))
    c.post("/api/research/run")
    assert db.scalar(select(AssetSparkline).where(AssetSparkline.coingecko_id == "btc")) is not None
    snaps = db.scalars(select(SupplySnapshot)).all()
    assert snaps and all(s.day == utcnow().date() for s in snaps)
    c.post("/api/research/run")  # same day: one snapshot per coin per day
    assert len(db.scalars(select(SupplySnapshot)).all()) == len(snaps)
    overview = c.get("/api/market/overview").json()
    assert len(overview["sparklines"]["btc"]) == 42


def test_enrich_after_cycle_is_best_effort(owner_client: TestClient, db: Session) -> None:
    from app.services import scheduler

    c = _override(owner_client, FakeMarket(default_coins()), phase3=_phase3())
    cid = c.post("/api/research/run").json()["cycle_id"]
    scheduler.enrich_after_cycle(cid, feeds_factory=_feeds(fail=True), phase3_factory=_phase3())
    assert db.scalars(select(NewsItem)).all() == []


def test_json_payload_sizes_are_small() -> None:
    # The sparkline is downsampled: the market page stays light.
    from app.providers.coingecko import _downsample

    pts = _downsample([float(i + 1) for i in range(168)])
    assert pts is not None and len(json.dumps(pts)) < 600
