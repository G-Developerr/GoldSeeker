from __future__ import annotations

import httpx
import pytest

from app.providers.base import ProviderDataError, ProviderUnavailable
from app.providers.binance import Binance
from app.providers.coingecko import CoinGecko
from tests.market_fakes import FakeMarket, default_coins, klines_payload


def _provider(cls, handler, **kw):  # type: ignore[no-untyped-def]
    sleeps: list[float] = []
    p = cls(transport=httpx.MockTransport(handler), sleep=sleeps.append, requests_per_second=0, **kw)
    return p, sleeps


def test_binance_pairs_and_klines_parse() -> None:
    p = FakeMarket(default_coins()).providers()
    pairs = p.binance.exchange_info()
    assert any(x.symbol == "SOLUSDT" and x.base == "SOL" and x.quote == "USDT" and x.trading for x in pairs)
    candles = p.binance.klines("SOLUSDT", "1d", 365)
    assert len(candles) == 365
    assert all(c.low <= min(c.open, c.close) and c.high >= max(c.open, c.close) for c in candles)
    assert candles[0].open_time < candles[-1].open_time


def test_binance_skips_inconsistent_candles() -> None:
    rows = klines_payload([10.0, 11.0, 12.0])
    rows[1][2] = "1.0"  # high below open/close -> must be skipped, not trusted
    rows[2][4] = "not-a-number"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=rows)

    b, _ = _provider(Binance, handler)
    assert [c.close for c in b.klines("XUSDT")] == [10.0]


def test_retries_transient_errors_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        if calls["n"] == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"symbols": []})

    status: list[tuple] = []
    b, sleeps = _provider(Binance, handler, on_status=lambda *a: status.append(a))
    assert b.exchange_info() == []
    assert calls["n"] == 3
    assert sleeps == [7.0, 2]  # honours Retry-After, then exponential backoff
    assert status[-1][0] == "binance_public" and status[-1][1] is True


def test_gives_up_after_max_retries_and_reports_failure() -> None:
    status: list[tuple] = []
    b, sleeps = _provider(Binance, lambda _: httpx.Response(502), on_status=lambda *a: status.append(a))
    with pytest.raises(ProviderUnavailable, match="after 4 attempts"):
        b.exchange_info()
    assert len(sleeps) == 3
    assert status[-1][1] is False


def test_client_errors_are_not_retried() -> None:
    calls = {"n": 0}

    def handler(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400)

    b, _ = _provider(Binance, handler)
    with pytest.raises(ProviderUnavailable):
        b.klines("BADPAIR")
    assert calls["n"] == 1


def test_invalid_payloads_raise_data_errors() -> None:
    b, _ = _provider(Binance, lambda _: httpx.Response(200, content=b"<html>"))
    with pytest.raises(ProviderDataError):
        b.exchange_info()
    b2, _ = _provider(Binance, lambda _: httpx.Response(200, json={"unexpected": True}))
    with pytest.raises(ProviderDataError):
        b2.exchange_info()


def test_coingecko_markets_global_and_demo_key_header() -> None:
    seen: list[httpx.Request] = []
    fm = FakeMarket(default_coins())

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return fm.handler(r)

    cg, _ = _provider(CoinGecko, handler, api_key="demo-key")
    rows, retrieved = cg.markets(pages=2)
    assert len(rows) == len(default_coins())
    btc = rows[0]
    assert btc.symbol == "BTC" and btc.rank == 1 and btc.price_eur and btc.change_24h_pct == 1.0
    assert retrieved.tzinfo is not None
    assert seen[0].headers["x-cg-demo-api-key"] == "demo-key"
    assert seen[0].url.params["vs_currency"] == "eur"
    assert len(seen) == 1  # stops paging when a page is not full
    g = cg.global_market()
    assert g.btc_dominance_pct == 56.4 and g.total_market_cap_eur == 2.9e12


def test_coingecko_without_key_sends_no_key_header() -> None:
    seen: list[httpx.Request] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json=[])

    cg, _ = _provider(CoinGecko, handler)
    cg.markets()
    assert "x-cg-demo-api-key" not in seen[0].headers


def test_exchange_listings() -> None:
    p = FakeMarket(default_coins()).providers()
    assert p.kraken.listed_bases() == {"BTC", "ETH", "SOL"}  # aliases mapped, delisted skipped
    assert p.cryptocom.listed_bases() == {"BTC", "CRO"}  # derivatives ignored


def test_rate_limits_without_retry_after_back_off_longer() -> None:
    calls = {"n": 0}

    def handler(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429) if calls["n"] <= 3 else httpx.Response(200, json=[])

    cg, sleeps = _provider(CoinGecko, handler)
    cg.markets()
    assert sleeps == [20.0, 40.0, 60.0]


def test_malformed_cryptocom_payload_raises_provider_error() -> None:
    from app.providers.listings import CryptoCom

    c, _ = _provider(CryptoCom, lambda _r: httpx.Response(200, json={"result": [1, 2]}))
    with pytest.raises(ProviderDataError):
        c.listed_bases()
