# ruff: noqa: E501
"""0.27.0: networks and sectors, wallets by public address, how much a headline weighs, chart studies,
trades of Binance and Kraken, futures."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.portfolio import get_binance
from app.api.wallets import get_explorer, get_gecko
from app.core.db import utcnow
from app.models import AssetAssessment, MarketPicture, NewsItem, Notification, ResearchCycle, User, Wallet
from app.providers.base import ProviderError, ProviderUnavailable
from app.providers.binance import Binance, Candle
from app.providers.coingecko import CoinGecko, MarketRow
from app.providers.defillama import ChainSize, DefiLlama
from app.providers.explorers import EXPLORERS
from app.providers.futures import BinanceFutures, KrakenFutures
from app.services import (
    agent_nlu,
    automation,
    chart_studies,
    exchange_import,
    landscape,
    news_trust,
    portfolio,
    privacy,
    wallets,
)
from app.services import revolut_import as ri
from tests.test_agent_nlu import COINS
from tests.test_phase3 import KW

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
ETH_ADDRESS = "0x" + "ab" * 20
BTC_ADDRESS = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"  # the first block's, in every textbook
SOL_ADDRESS = "So11111111111111111111111111111111111111112"  # the network's own
MINT = "EPjFWdd5AufqSSqeM2qNn1xzybapC8G4wEGGkZwyTDt1v"


def _json(routes: dict[str, Any]) -> httpx.MockTransport:
    def handler(r: httpx.Request) -> httpx.Response:
        body = routes.get(r.url.path)
        body = body(r) if callable(body) else body
        return httpx.Response(500) if body is None else httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


# ---------------------------------------------------------------- networks and sectors


def _llama(tvl_before: float = 80.0) -> dict[str, Any]:
    at = int(NOW.timestamp())
    past = [{"date": at - d * 86400, "tvl": tvl_before if d >= 30 else 95.0} for d in range(40, -1, -1)]
    chain = {"name": "Solana", "tvl": 100.0, "gecko_id": None, "gasTokenGeckoId": "solana"}
    return {
        "/v2/chains": [{"name": f"C{i}", "tvl": 1000.0 - i} for i in range(12)] + [chain, {"name": "Empty", "tvl": 0}],
        "/v2/historicalChainTvl/Solana": past,
        "/overview/dexs/Solana": {"total7d": 5, "total30d": 30, "total60dto30d": 20},
        "/overview/fees/Solana": {"total7d": 1, "total30d": 4, "total60dto30d": 2},
    }


def _sources(llama: dict[str, Any], gecko: dict[str, Any] | None = None, futures: tuple[Any, Any, Any] = (None, None, None)) -> landscape.Sources:
    return landscape.Sources(
        DefiLlama(transport=_json(llama), **KW), CoinGecko(transport=_json(gecko or {}), **KW),
        Binance(transport=_json({}), **KW),
        KrakenFutures(transport=_json({"/derivatives/api/v3/tickers": futures[0]}), **KW),
        BinanceFutures(transport=_json({"/fapi/v1/premiumIndex": futures[1], "/fapi/v1/fundingInfo": futures[2]}), **KW),
    )  # fmt: skip


def test_solana_is_always_shown_and_growth_needs_every_measure() -> None:
    rows = landscape.networks(_sources(_llama()), NOW)
    assert len(rows) == landscape.CHAINS + 1 and rows[-1]["name"] == "Solana"
    sol = rows[-1]
    assert sol["tvl_30d_pct"] == 25.0 and sol["volume_30d_pct"] == 50.0 and sol["fees_30d_pct"] == 100.0
    assert sol["trend"] == "growing" and sol["coin_id"] == "solana"
    # The others answered nothing about their history: unknown, not zero and not "steady".
    assert rows[0]["tvl_30d_pct"] is None and rows[0]["volume_30d_usd"] is None and rows[0]["trend"] is None


@pytest.mark.parametrize(("changes", "trend"), [
    ((9.0, 6.0, 30.0), "growing"), ((-9.0, -6.0, -30.0), "shrinking"), ((9.0, -6.0, 0.0), "mixed"),
    ((1.0, -4.0, 5.0), "steady"), ((9.0, None, 30.0), None),
])  # fmt: skip
def test_trend(changes: tuple[float | None, ...], trend: str | None) -> None:
    assert landscape._trend(*changes) == trend


def _row(i: int, week: float | None, cap: float = 1e9, coin: str | None = None, volume: float = 1e6) -> MarketRow:
    return MarketRow(coin or f"c{i}", f"C{i}", f"C{i}", 1.0, cap, volume, 1.0, week, week, None, 1.0, 1.0, None, None, i)


def test_sector_change_is_weighted_and_leaves_bitcoin_and_dead_coins_out() -> None:
    rows = [_row(0, 100.0, cap=1e12, coin="bitcoin"), _row(1, 100.0, cap=2e9), *(_row(i, 0.0) for i in range(2, 6)), _row(9, 900.0, volume=10.0)]
    s = landscape.sector("layer-1", rows)
    assert s is not None and s["coins"] == 5 and s["counted_7d"] == 5 and s["rising_7d"] == 1
    assert s["change_7d_pct"] == 20.0  # 5 became 6
    assert s["median_7d_pct"] == 0.0
    assert landscape.sector("oracle", rows[:3]) is None  # two coins are not a sector


def test_a_failed_refresh_keeps_the_last_reading(db: Session) -> None:
    old = utcnow() - timedelta(hours=30)
    db.add(MarketPicture(key="networks", data=[{"name": "Solana", "coin_id": "solana"}], retrieved_at=old, attempted_at=old))
    db.commit()
    assert set(landscape.due(db)) == set(landscape.PICTURES)
    assert landscape.refresh(db, lambda: _sources({})) == 0
    row = db.get(MarketPicture, "networks")
    assert row and row.data == [{"name": "Solana", "coin_id": "solana"}] and row.retrieved_at == old and row.error
    assert landscape.due(db) == []  # not asked again at once
    v = landscape.view(db) | {"coins": None}
    assert v["networks"]["failed"] and v["networks"]["old"] and v["sectors"]["data"] is None


def test_landscape_page_answers_before_the_first_reading(owner_client: TestClient) -> None:
    r = owner_client.get("/api/market/landscape")
    assert r.status_code == 200 and r.json()["networks"]["data"] is None and r.json()["breadth"] is None


# ---------------------------------------------------------------- futures

KRAKEN_T = {"tickers": [
    {"symbol": "PF_XBTUSD", "markPrice": 50000, "openInterest": 2000, "fundingRate": 2.5},
    {"symbol": "PF_ABCUSD", "markPrice": 1.0, "openInterest": 5, "fundingRate": None},
    {"symbol": "PI_XBTUSD", "markPrice": 50000, "openInterest": 9, "fundingRate": 9}]}  # fmt: skip


def test_funding_is_per_eight_hours_and_only_for_the_same_coin(db: Session) -> None:
    binance = [{"symbol": "BTCUSDT", "markPrice": "50010", "lastFundingRate": "0.0002"}, {"symbol": "ABCUSDT", "markPrice": "77", "lastFundingRate": "-0.001"}]
    src = _sources({}, futures=(KRAKEN_T, binance, [{"symbol": "ABCUSDT", "fundingIntervalHours": 4}]))
    data = landscape.futures(src, NOW)
    assert data["BTC"]["kraken"]["funding_8h_pct"] == pytest.approx(0.04) and data["BTC"]["kraken"]["open_usd"] == 1e8
    assert data["BTC"]["binance"]["funding_8h_pct"] == pytest.approx(0.02)
    assert data["ABC"]["binance"]["funding_8h_pct"] == pytest.approx(-0.2)  # paid every 4 hours
    db.add(MarketPicture(key="futures", data=data, retrieved_at=utcnow(), attempted_at=utcnow()))
    db.commit()
    btc = landscape.funding_of(db, "BTC", 50100.0)
    assert btc is not None and btc["crowded"] == "buyers" and len(btc["exchanges"]) == 2
    assert landscape.funding_of(db, "ABC", 3.0) is None  # both prices are of other coins
    assert landscape.funding_of(db, "BTC", None) is None


# ---------------------------------------------------------------- wallets

WORDS = "legal winner thank year wave sausage worth useful legal winner thank yellow"


@pytest.mark.parametrize("secret", [
    WORDS, WORDS.replace(" ", ", "), "ab" * 32, "0x" + "ab" * 32, "xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPPqjiChkVvvNKmPGJxWUtg6LnF5kejMRNNU3TGtRBeJgk33yuGBxrMPHi",
    "[" + ",".join(["12"] * 64) + "]",
])  # fmt: skip
def test_secrets_are_refused_and_never_kept(owner_client: TestClient, db: Session, secret: str, caplog: pytest.LogCaptureFixture) -> None:
    for body in ({"address": secret, "agreed": True}, {"address": ETH_ADDRESS, "label": secret[:200], "agreed": True}):
        r = owner_client.post("/api/wallets", json=body)
        assert r.status_code == 422 and "ιδιωτικό κλειδί" in r.json()["detail"]
        assert secret[:20] not in r.text and secret[:20] not in caplog.text
    assert db.scalar(select(Wallet)) is None


def test_which_network_an_address_belongs_to() -> None:
    assert wallets.network_of(ETH_ADDRESS) == "ethereum"
    assert wallets.network_of(BTC_ADDRESS) == "bitcoin"
    assert wallets.network_of(SOL_ADDRESS) == "solana"
    # From BIP 173 and BIP 350.
    assert wallets.network_of("BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4") == "bitcoin"
    assert wallets.network_of("bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0") == "bitcoin"
    for wrong in (BTC_ADDRESS[:-1] + "b", "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5", ETH_ADDRESS[:-1], "hello", ""):
        assert wallets.network_of(wrong) is None


def _explorer(balance: dict[str, Any]) -> Callable[[str], Any]:
    return lambda network: EXPLORERS[network](transport=_json(balance), **KW)


def _gecko() -> CoinGecko:
    coins = [{"id": "usd-coin", "platforms": {"ethereum": "0xAA" + "0" * 38, "solana": MINT}}, {"id": "nothing", "platforms": {"": ""}}]
    return CoinGecko(transport=_json({"/api/v3/coins/list": coins, "/coins/list": coins}), **KW)


def _eth(raw: str) -> dict[str, Any]:
    tokens = [{"tokenInfo": {"address": "0xaa" + "0" * 38, "decimals": "6", "symbol": "USDC"}, "rawBalance": "2500000"},
              {"tokenInfo": {"address": "0xbb" + "0" * 38, "decimals": "18", "symbol": "ETH"}, "rawBalance": "9" + "0" * 30}]  # fmt: skip
    return {f"/getAddressInfo/{ETH_ADDRESS}": {"ETH": {"rawBalance": raw}, "tokens": tokens}}


def _priced(db: Session, **prices: float) -> None:
    c = ResearchCycle(trigger="manual", status="completed", started_at=utcnow(), finished_at=utcnow(), engine_version="t")
    db.add(c)
    db.flush()
    for coin, p in prices.items():
        coin = coin.replace("_", "-")
        db.add(AssetAssessment(cycle_id=c.id, coingecko_id=coin, symbol={"ethereum": "ETH", "usd-coin": "USDC"}.get(coin, coin[:5].upper()), name=coin, price_eur=p, stage="analyzed", status="watch", price_retrieved_at=utcnow()))
    db.commit()


def test_wallet_values_only_known_contracts_and_touches_nothing_else(owner_client: TestClient, db: Session) -> None:
    _priced(db, ethereum=2000.0, usd_coin=0.9)
    app = owner_client.app
    app.dependency_overrides[get_explorer] = lambda: _explorer(_eth("1500000000000000000"))  # type: ignore[attr-defined]
    app.dependency_overrides[get_gecko] = lambda: _gecko  # type: ignore[attr-defined]
    refused = owner_client.post("/api/wallets", json={"address": ETH_ADDRESS, "label": "Ledger"})
    assert refused.status_code == 422 and db.scalar(select(Wallet)) is None  # nothing is sent before the owner agrees
    v = owner_client.post("/api/wallets", json={"address": ETH_ADDRESS.upper().replace("0X", "0x"), "label": "Ledger", "agreed": True}).json()
    w = v["wallets"][0]
    assert [(c["symbol"], c["quantity"], c["value_eur"]) for c in w["coins"]] == [("ETH", "1.5", "3000.00"), ("USDC", "2.5", "2.25")]
    assert w["unknown_tokens"] == 1 and v["total_eur"] == "3002.25" and not v["partial"]
    assert {c["symbol"] for c in v["more_than_written"]} == {"ETH", "USDC"}
    assert owner_client.post("/api/wallets", json={"address": ETH_ADDRESS, "agreed": True}).status_code == 422  # twice
    user = db.scalars(select(User)).one()
    assert portfolio.transactions(db, user) == []
    stored = db.execute(text("SELECT data FROM wallets")).scalar_one()
    assert ETH_ADDRESS not in stored and "Ledger" not in stored
    assert privacy.records(db, user)["wallets"][0]["data"]["address"] == ETH_ADDRESS
    assert owner_client.delete(f"/api/wallets/{w['id']}").json()["wallets"] == []


def test_wallet_change_is_told_without_amounts(owner_client: TestClient, db: Session) -> None:
    user = db.scalars(select(User)).one()
    w = wallets.add(db, user, ETH_ADDRESS, "Ledger", True)
    assert automation.run_wallets(db, explorer=_explorer(_eth("1" + "0" * 18)), gecko=_gecko) == 1
    assert db.scalar(select(Notification)) is None  # the first reading is not a change
    later = utcnow() + timedelta(hours=7)
    automation.run_wallets(db, now=later, explorer=_explorer({}), gecko=_gecko)
    assert w.data["error"] and w.data["coins"]["ethereum"] == "1"  # no answer: the last reading stays
    w.data = {**w.data, "tried_at": (utcnow() - timedelta(hours=7)).isoformat()}
    db.commit()
    automation.run_wallets(db, explorer=_explorer(_eth("4" + "0" * 17)), gecko=_gecko)
    n = db.scalars(select(Notification)).one()
    assert n.kind == "wallet" and "Ledger" in n.title and not any(ch.isdigit() for ch in n.title + (n.body or ""))


def test_solana_and_bitcoin_balances() -> None:
    import json

    def rpc(r: httpx.Request) -> dict[str, Any]:
        q = json.loads(r.content)
        if q["method"] == "getBalance":
            return {"result": {"value": 2_500_000_000}}
        if q["params"][1]["programId"] != EXPLORERS["solana"].PROGRAMS[0]:  # type: ignore[attr-defined]
            return {"result": {"value": []}}
        account = {"account": {"data": {"parsed": {"info": {"mint": MINT, "tokenAmount": {"amount": "1500000", "decimals": 6}}}}}}
        return {"result": {"value": [account, account]}}

    h = _explorer({"/": rpc})("solana").holdings(SOL_ADDRESS)
    assert h.native == D("2.5") and h.tokens == {MINT: D("3")}
    stats = {"chain_stats": {"funded_txo_sum": 300_000_000, "spent_txo_sum": 50_000_000}}
    assert _explorer({f"/api/address/{BTC_ADDRESS}": stats})("bitcoin").holdings(BTC_ADDRESS).native == D("2.5")
    with pytest.raises(ProviderUnavailable):
        _explorer({})("bitcoin").holdings(BTC_ADDRESS)


def test_guest_cannot_see_wallets(client: TestClient) -> None:
    assert client.get("/api/wallets").status_code == 401


# ---------------------------------------------------------------- news


def _news(i: int, source: str, title: str, hours: int = 0) -> NewsItem:
    return NewsItem(id=i, source=source, title=title, url=f"https://x/{i}", published_at=NOW - timedelta(hours=hours), fetched_at=NOW)


def test_a_coin_that_fell_is_never_a_rise() -> None:
    fell = [_row(i, -5.0 - i) for i in range(8)]
    s = landscape.sector("layer-1", fell)
    assert s is not None and s["best"] == []
    s = landscape.sector("layer-1", [*fell, _row(9, 3.0)])
    assert s is not None and [b["id"] for b in s["best"]] == ["c9"]


def test_how_much_a_headline_weighs() -> None:
    items = [
        _news(1, "coindesk", "BitGo wins $100 million in lawsuit against Galaxy Digital"),
        _news(2, "decrypt", "BitGo wins $100M ruling against Galaxy Digital over failed merger", 5),
        _news(3, "cointelegraph", "BitGo wins $100M ruling against Galaxy Digital over failed merger", 90),
        _news(4, "ethereum_blog", "Introducing the Ethereum Kernel"),
        _news(5, "coindesk", "Big bank reportedly in talks to buy a custody firm"),
        _news(6, "decrypt", "Solana price prediction: can it double?"),
        _news(7, "decrypt", "Congress passes bill on prediction markets"),
        _news(8, "coindesk", "Sponsored: a new wallet arrives"),
    ]
    got = news_trust.rate(items, items)
    assert {i: v["code"] for i, v in got.items()} == {
        1: "several", 2: "several", 3: "single", 4: "official", 5: "unconfirmed", 6: "opinion", 7: "single", 8: "sponsored",
    }  # fmt: skip
    assert got[1]["also"] == ["Decrypt"]  # the third is of another week


# ---------------------------------------------------------------- chart studies


def _candles(prices: list[float], volume: float = 100.0) -> list[Candle]:
    return [Candle(NOW + timedelta(days=i), p, p * 1.01, p * 0.99, p, volume, volume) for i, p in enumerate(prices)]


def test_fibonacci_follows_the_direction_of_the_move() -> None:
    up = chart_studies.fibonacci(_candles([100 + i for i in range(101)]))
    assert up and up["direction"] == "up" and up["low"] == 99.0 and up["high"] == 202.0
    half = next(x for x in up["levels"] if x["ratio"] == 0.5)
    assert half["price"] == pytest.approx(150.5) and up["levels"][0]["price"] > up["levels"][-1]["price"]
    down = chart_studies.fibonacci(_candles([200 - i for i in range(101)]))
    assert down and down["direction"] == "down" and down["levels"][0]["price"] < down["levels"][-1]["price"]
    assert chart_studies.fibonacci(_candles([100.0] * 60)) is None  # no swing
    assert chart_studies.fibonacci(_candles([1.0, 2.0])) is None


def test_volume_profile_adds_up_and_finds_the_busiest_price() -> None:
    p = chart_studies.volume_profile(_candles([100.0] * 80 + [200.0] * 20))
    assert p and sum(b["share_pct"] for b in p["bins"]) == pytest.approx(100, abs=0.2)
    assert 98 < p["busiest"] < 104 and p["area_high"] < 110
    assert chart_studies.volume_profile(_candles([100.0] * 60, volume=0.0)) is None
    euro = chart_studies.scaled(p, 0.5)
    assert euro["busiest"] == pytest.approx(p["busiest"] / 2, abs=0.001) and euro["candles"] == p["candles"]


# ---------------------------------------------------------------- Binance and Kraken

BINANCE = "Date(UTC),Pair,Side,Price,Executed,Amount,Fee\n"
KRAKEN = '"txid","ordertxid","pair","time","type","ordertype","price","cost","fee","vol","margin","misc","ledgers"\n'
RATES = {"USDT": D("0.9"), "BTC": D("50000"), "BNB": D("500")}


def _rates(coin: str, times: list[datetime]) -> dict[datetime, D]:
    return {exchange_import._hour(t): RATES[coin] for t in times} if coin in RATES else {}


def _read(body: str) -> list[ri.Row]:
    rows = exchange_import.parse(body, _rates)
    assert rows is not None
    return rows


def _cash(rows: list[ri.Row]) -> D:
    """What all movements of a trade cost in euro: nothing appears and nothing is lost."""
    return sum((r.tx(i).cash if r.kind == "buy" else -r.tx(i).cash for i, r in enumerate(rows, 1)), D(0))


def test_binance_trade_in_euro_with_the_fee_in_the_coin() -> None:
    (r,) = _read(BINANCE + '2026-10-01 10:15:30,SOLEUR,BUY,100,10SOL,"1,000EUR",0.01SOL\n')
    assert (r.symbol, r.kind, r.quantity, r.price_eur, r.fee_eur, r.venue) == ("SOL", "buy", D("9.99"), D("100"), D("1"), "binance")
    assert r.executed_at == datetime(2026, 10, 1, 10, 15, 30, tzinfo=UTC)
    assert _cash([r]) == D("1000.00")


def test_a_trade_with_usdt_is_two_movements() -> None:
    buy = _read(BINANCE + "2026-10-01 10:15:30,1INCHUSDT,BUY,2,501INCH,100USDT,0.1USDT\n")
    assert [(r.symbol, r.kind, r.quantity) for r in buy] == [("1INCH", "buy", D("50")), ("USDT", "sell", D("100.1"))]
    assert buy[0].price_eur == D("1.8") and _cash(buy) == 0 and buy[0].group == buy[1].group == 2
    sell = _read(BINANCE + "2026-10-01 10:15:30,SOLUSDT,SELL,100,1SOL,100USDT,0.0002BNB\n")
    assert [(r.symbol, r.kind, r.quantity) for r in sell] == [("SOL", "sell", D("1")), ("USDT", "buy", D("100")), ("BNB", "sell", D("0.0002"))]
    assert _cash(sell) == 0


def test_older_binance_layout_and_kraken_names() -> None:
    (r,) = _read("Date(UTC),Market,Type,Price,Amount,Total,Fee,Fee Coin\n2021-02-03 04:05:06,ETHEUR,SELL,1500,2,3000,3,EUR\n")
    assert (r.symbol, r.kind, r.quantity, r.fee_eur) == ("ETH", "sell", D("2"), D("3"))
    rows = _read(KRAKEN + '"T1","O1","XXBTZEUR","2026-10-01 10:15:30.1234","buy","limit",50000.0,500.0,1.3,0.01,0.0,"","L1"\n'
                 '"T2","O2","SOL/XBT","2026-10-01 11:00:00","buy","limit",0.002,0.02,0.00005,10,0.0,"","L2"\n'
                 '"T3","O3","XETHZUSD","2026-10-01 11:00:00","buy","limit",3000,3000,3,1,0.0,"","L3"\n'
                 '"T4","O4","ADAEUR","2026-10-01 11:00:00","buy","limit",1,10,0,10,2.0,"","L4"\n')  # fmt: skip
    assert (rows[0].symbol, rows[0].price_eur, rows[0].fee_eur, rows[0].venue) == ("BTC", D("50000"), D("1.3"), "kraken")
    assert [(r.symbol, r.kind) for r in rows[1:3]] == [("SOL", "buy"), ("BTC", "sell")] and _cash(rows[1:3]) == 0
    assert rows[3].reason == "foreign_currency" and rows[4].reason == "margin"


@pytest.mark.parametrize(("cells", "reason"), [
    ("2026-10-01 10:00:00,SOLEUR,BUY,100,1SOL,250EUR,0EUR", "inconsistent"),
    ("26-10-01 10:00:00,SOLEUR,BUY,100,1SOL,100EUR,0EUR", "bad_date"),
    ("2026-10-01,SOLEUR,BUY,100,1SOL,100EUR,0EUR", "bad_date"),
    ("2026-10-01 10:00:00,SOLEUR,BUY,100,1SOL,100EUR,", "missing_fee"),
    ("2026-10-01 10:00:00,SOLEUR,BUY,100,1SOL,100EUR,0.1", "missing_fee"),
    ("2026-10-01 10:00:00,SOLEUR,BUY,100,1,100,0EUR", "bad_number"),
    ("2026-10-01 10:00:00,SOLEUR,CONVERT,100,1SOL,100EUR,0EUR", "unknown_type"),
    ("2026-10-01 10:00:00,SOLETH,BUY,0.05,1SOL,0.05ETH,0ETH", "no_rate"),
    ("2026-10-01 10:00:00,SOLEUR,BUY,100,1SOL,100EUR,0.01XYZ", "no_rate"),
    ("2099-10-01 10:00:00,SOLEUR,BUY,100,1SOL,100EUR,0EUR", "future_date"),
])  # fmt: skip
def test_uncertain_trades_are_refused(cells: str, reason: str) -> None:
    (r,) = _read(BINANCE + cells + "\n")
    assert r.reason == reason and r.status == "error"


def test_wrong_export_of_the_same_exchange_is_explained() -> None:
    with pytest.raises(ri.ImportFileError, match="Ledgers"):
        exchange_import.parse('"txid","refid","time","type","aclass","asset","amount","fee","balance"\n', _rates)
    with pytest.raises(ri.ImportFileError, match="Trade History"):
        exchange_import.parse("User_ID,UTC_Time,Account,Operation,Coin,Change,Remark\n", _rates)
    assert exchange_import.parse("Symbol,Type,Quantity,Price,Value,Fees,Date\n", _rates) is None


def _hourly(r: httpx.Request) -> list[Any]:
    start = int(r.url.params["startTime"])
    price = "1.25" if r.url.params["symbol"] == "EURUSDT" else "400"
    return [[start + i * 3_600_000, price, price, price, price, "1", 0, "1", 1, "0", "0", "0"] for i in range(1000)]


def test_import_keeps_both_sides_and_counts_new_money_once(owner_client: TestClient, db: Session) -> None:
    owner_client.app.dependency_overrides[get_binance] = lambda: lambda: Binance(transport=_json({"/api/v3/klines": _hourly}), **KW)  # type: ignore[attr-defined]
    day = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0).strftime("%Y-%m-%d")
    body = (BINANCE + f"{day} 00:10:00,EURUSDT,SELL,1.25,100EUR,125USDT,0USDT\n").encode()
    # Selling euro for USDT is written the other way round by the exchange: refused, not turned into something else.
    assert owner_client.post("/api/portfolio/import/revolut-x/preview", content=body).json()["rows"][0]["status"] == "skipped"
    bought = {"kind": "buy", "symbol": "USDT", "coingecko_id": "tether", "quantity": "200", "price_eur": "0.8", "fee_eur": "0", "executed_at": f"{day}T00:00:00Z"}
    assert owner_client.post("/api/portfolio/transactions", json=bought).status_code == 200
    body = (BINANCE + f"{day} 00:15:00,SOLUSDT,BUY,100,1SOL,100USDT,0.001SOL\n").encode()
    p = owner_client.post("/api/portfolio/import/revolut-x/preview", content=body).json()
    assert p["source"] == "Binance" and [(r["symbol"], r["status"], r["price_eur"]) for r in p["rows"]] == [("SOL", "new", "80"), ("USDT", "new", "0.8")]
    r = owner_client.post("/api/portfolio/import/revolut-x?lines=2", content=body)
    assert r.json() == {"imported": 2}, r.text  # one line chosen, its other half goes with it
    user = db.scalars(select(User)).one()
    held = portfolio.replay(portfolio.transactions(db, user)).positions
    assert held["SOL"].quantity == D("0.999") and held["SOL"].cost == D("80.00000") and held["USDT"].quantity == D("100")
    s = portfolio.summary(db, user)
    assert D(str(s["month"]["invested_eur"])) == D("160")  # 200 USDT; SOL was paid with them
    again = owner_client.post("/api/portfolio/import/revolut-x/preview", content=body).json()
    assert {r["status"] for r in again["rows"]} == {"duplicate"}


def test_coin_paid_with_unknown_usdt_counts_as_new_money(owner_client: TestClient, db: Session) -> None:
    owner_client.app.dependency_overrides[get_binance] = lambda: lambda: Binance(transport=_json({"/api/v3/klines": _hourly}), **KW)  # type: ignore[attr-defined]
    day = utcnow().replace(day=1).strftime("%Y-%m-%d")
    body = (BINANCE + f"{day} 00:00:00,SOLUSDT,BUY,100,1SOL,100USDT,0USDT\n").encode()
    p = owner_client.post("/api/portfolio/import/revolut-x/preview", content=body).json()
    assert [r["status"] for r in p["rows"]] == ["new", "error"]
    assert owner_client.post("/api/portfolio/import/revolut-x?lines=2", content=body).json() == {"imported": 1}
    s = portfolio.summary(db, db.scalars(select(User)).one())
    assert D(str(s["month"]["invested_eur"])) == D("80")


# ---------------------------------------------------------------- the assistant


@pytest.mark.parametrize(("q", "intent"), [
    ("τι έχουν τα πορτοφόλια μου;", "wallets"), ("πόσα έχει το ledger μου", "wallets"), ("κουνήθηκε το wallet μου;", "wallets"),
    ("τι είναι το wallet;", "concept"), ("τι έχω στο πορτοφόλι μου", "portfolio"),
    ("ποια δίκτυα μεγαλώνουν;", "ecosystems"), ("ποιοι κλάδοι ανεβαίνουν;", "ecosystems"), ("πώς πάει το οικοσύστημα του solana;", "ecosystems"),
    ("πώς πάει το ETH/BTC;", "ecosystems"), ("σύγκρινε BTC με ETH", "compare"), ("τι χρεώσεις έχει το δίκτυο", "fees"),
    ("είναι ακριβό το funding στο ETH;", "funding"), ("τι funding έχει το SOL;", "funding"), ("πόσα είναι τα open interest;", "funding"),
    ("τι είναι το funding;", "concept"), ("τι σημαίνει open interest;", "concept"), ("πού είναι τα fibonacci του SOL;", "concept"), ("δείξε volume profile στο BTC", "concept"),
    ("πώς βάζω τις συναλλαγές μου από το Binance;", "import"), ("πώς περνάω το csv της Kraken;", "import"), ("μπορώ να εισάγω αρχείο με τις αγορές μου;", "import"),
    ("να βάλω 50€ στο SOL;", "check"), ("πώς βάζω νέα έκδοση;", "upgrade"), ("τι χρεώσεις έχει το binance;", "fees"), ("θέλω το csv για τον λογιστή", "statement"),
    ("πώς πάει το χαρτοφυλάκιό μου;", "portfolio"), ("ποιο δίκτυο έχει ανέβει πιο πολύ;", "ecosystems"), ("ποιος τομέας ανεβαίνει;", "ecosystems"), ("πώς πάει το δίκτυο Base;", "ecosystems"), ("έρχεται altseason;", "ecosystems"),
])  # fmt: skip
def test_new_questions(q: str, intent: str) -> None:
    assert agent_nlu.understand(q, [], COINS).intents[0] == intent


def test_answers_about_networks_and_wallets(owner_client: TestClient, db: Session) -> None:
    def ask(q: str) -> str:
        r = owner_client.post("/api/agent/chat", json={"message": q})
        assert r.status_code == 200, r.text
        return str(r.json()["answer"]["content"])

    assert "Δεν έχω ακόμα στοιχεία" in ask("ποια δίκτυα μεγαλώνουν;")
    assert "Δεν παρακολουθείς ακόμα" in ask("τι έχουν τα πορτοφόλια μου;")
    now = utcnow()
    net = {"name": "Solana", "coin_id": "solana", "trend": "growing", "tvl_usd": 5e9, "tvl_7d_pct": 1.0, "tvl_30d_pct": 12.0, "volume_30d_pct": 8.0, "fees_30d_pct": 7.0}
    db.add(MarketPicture(key="networks", data=[net], retrieved_at=now, attempted_at=now))
    db.commit()
    a = ask("ποια δίκτυα μεγαλώνουν;")
    assert "Solana: μεγαλώνει" in a and "+12,0%" in a
    one = ask("πώς πάει το οικοσύστημα της Solana;")
    assert one.startswith("Solana: μεγαλώνει") and "Κλάδοι" not in one
    assert "Trade History" in ask("πώς βάζω τις συναλλαγές μου από το Binance;")
    assert "στην ίδια πλευρά" in ask("τι είναι το funding;") and "γράφημα κάθε νομίσματος" in ask("τι είναι τα fibonacci;")


@pytest.mark.parametrize("secret", [WORDS, "το κλειδί μου είναι " + "ab" * 32, "x" * 3990 + " " + "cd" * 32])
def test_a_key_told_to_the_assistant_is_not_kept(owner_client: TestClient, db: Session, secret: str) -> None:
    r = owner_client.post("/api/agent/chat", json={"message": secret})
    if r.status_code == 422:
        return  # longer than a question may be
    assert "ιδιωτικό κλειδί" in r.json()["answer"]["content"] and "abab" not in r.text and "sausage" not in r.text
    assert not wallets.secret_in("πόσα δολάρια έχω βάλει μέχρι σήμερα στο χαρτοφυλάκιό μου και πόσα μένουν ακόμα")


def test_a_source_closed_in_this_country_is_not_a_fault(db: Session) -> None:
    from app.models import ProviderStatus
    from app.services import health

    def row(key: str, error: str) -> ProviderStatus:
        return ProviderStatus(provider_key=key, consecutive_failures=9, total_calls=9, total_failures=9, last_error=error)

    db.add(row("binance_futures", "binance_futures: HTTP 451"))
    db.commit()
    assert health.check_providers(db, utcnow())["status"] == "ok"
    db.add(row("binance_public", "binance_public: HTTP 451"))  # this one is needed
    db.commit()
    assert health.check_providers(db, utcnow())["status"] == "warning"


def test_the_self_test_says_why_it_is_closed(owner_client: TestClient, db: Session) -> None:
    from app.models import User
    from app.services import selftest
    from tests.test_selftest import outside

    usual = outside()

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(451) if request.url.host == "fapi.binance.com" else usual.handle_request(request)

    shown = selftest.run(db, db.scalar(select(User)), httpx.MockTransport(answer))
    found = [r for g in shown["groups"] for r in g["items"] if r["key"] == "binance_futures"]
    assert found[0]["status"] == "ok" and "αυτή τη χώρα" in found[0]["detail"]


@pytest.mark.parametrize("text", [
    WORDS.capitalize(), "η φράση μου είναι " + WORDS + " τι κάνω;", " ".join(f"{i}. {w}" for i, w in enumerate(WORDS.split(), 1)),
    WORDS.replace(" ", "\n"), WORDS.upper(),
])  # fmt: skip
def test_a_recovery_phrase_is_seen_however_it_is_written(owner_client: TestClient, text: str) -> None:
    assert wallets.secret_in(text)
    for kind in ("idea", "broken"):  # these texts end up on GitHub
        r = owner_client.post("/api/improvements", json={"kind": kind, "words": text})
        assert r.status_code in (400, 409, 422) and "sausage" not in r.text.lower(), r.text


@pytest.mark.parametrize("text", [
    "Bitcoin ETF inflows continue for the third week and Solana validators confirm outage under review",
    "σύγκρινε BTC ETH SOL ADA DOT LINK AVAX", "το RSI, το EMA και το MACD στο Bitcoin", "0x" + "ab" * 20,
    "θύμισέ μου να διαβάσω https://www.coindesk.com/markets/2026/12/24/bitcoin-etf-inflows-continue-for-third-week-while-solana-validators-confirm-outage αύριο",
])  # fmt: skip
def test_ordinary_writing_is_not_a_key(text: str) -> None:
    assert not wallets.secret_in(text)


def test_a_key_inside_a_link_is_still_a_key() -> None:
    assert wallets.secret_in("https://x.test/?key=" + "5" * 63 + "a")


def test_a_staked_coin_that_grows_by_itself_is_not_a_movement() -> None:
    assert not wallets._moved({"steth": "10"}, {"steth": "10.0008"})
    assert wallets._moved({"steth": "10"}, {"steth": "9.9999"})  # anything that left
    assert wallets._moved({"steth": "10"}, {"steth": "10.5"}) and wallets._moved({}, {"usd-coin": "1"}) and wallets._moved({"btc": "1"}, {})


def test_networks_without_any_figure_do_not_replace_the_last_picture() -> None:
    class Llama:
        def chains(self) -> list[ChainSize]:
            return [ChainSize("Ethereum", 5e10, "ethereum")]

        def chain_history(self, _: str) -> list:
            raise ProviderUnavailable("busy")

        def chain_activity(self, *_: str) -> None:
            raise ProviderUnavailable("busy")

    with pytest.raises(ProviderError):
        landscape.networks(SimpleNamespace(llama=Llama()), utcnow())  # type: ignore[arg-type]
