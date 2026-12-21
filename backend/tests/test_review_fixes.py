"""Regression tests for defects found in the 0.4.0 review."""

from __future__ import annotations

import threading
from datetime import timedelta

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetFundamentals, NewsItem, SupplySnapshot
from app.providers.defillama import DefiLlama
from app.services import fundamentals, news
from tests.market_fakes import FakeMarket, default_coins
from tests.test_phase3 import CHAINS, FEES, KW, LITE, _feeds, _override, _phase3


def test_supply_change_never_spans_a_long_gap(db: Session) -> None:
    today = utcnow().date()
    db.add_all([
        SupplySnapshot(coingecko_id="gap", day=today - timedelta(days=353), circulating=100.0),
        SupplySnapshot(coingecko_id="gap", day=today, circulating=150.0),
    ])
    db.commit()
    change, days = fundamentals.supply_change(db, "gap")
    assert change is None and days == 353  # not "+50% in 30 days"


def test_defillama_child_without_history_makes_change_unknown() -> None:
    lite = {**LITE, "protocols": [*LITE["protocols"], {"defillamaId": "4", "name": "Uni V4",
                                                        "parentProtocol": "parent#uni", "tvl": 400.0}]}

    def handler(request: httpx.Request) -> httpx.Response:
        body = {"/lite/protocols2": lite, "/v2/chains": CHAINS, "/overview/fees": FEES}.get(request.url.path)
        return httpx.Response(200, json=body) if body is not None else httpx.Response(404)

    uni = DefiLlama(transport=httpx.MockTransport(handler), **KW).build_index()["uni"]
    assert uni.tvl == 800.0 and uni.tvl_prev_month is None and uni.tvl_prev_week is None


def test_failed_first_fundamentals_fetch_is_retried(owner_client: TestClient, db: Session) -> None:
    c = _override(owner_client, FakeMarket(default_coins()), phase3=_phase3(github_fail=True))
    c.post("/api/research/run")
    assert c.get("/api/research/assets/sol/fundamentals").json()["errors"] == ["GitHub"]
    # Within 30 minutes: served from cache (no request storm).
    _override(c, FakeMarket(default_coins()), phase3=_phase3())
    assert c.get("/api/research/assets/sol/fundamentals").json()["errors"] == ["GitHub"]
    # After 30 minutes the failed source is tried again, not left cached for 24 hours.
    row = db.get(AssetFundamentals, "sol")
    row.data = {**row.data, "attempted_at": (utcnow() - timedelta(minutes=31)).isoformat()}
    db.commit()
    f = c.get("/api/research/assets/sol/fundamentals").json()
    assert f["errors"] == [] and f["github"]["repo"] == "sol/core"


def test_update_with_failed_source_keeps_old_timestamp(owner_client: TestClient, db: Session) -> None:
    c = _override(owner_client, FakeMarket(default_coins()), phase3=_phase3())
    c.post("/api/research/run")
    c.get("/api/research/assets/sol/fundamentals")
    old = utcnow() - timedelta(days=10)
    row = db.get(AssetFundamentals, "sol")
    row.retrieved_at = old
    db.commit()
    _override(c, FakeMarket(default_coins()), phase3=_phase3(github_fail=True))
    f = c.post("/api/research/assets/sol/fundamentals/refresh").json()
    assert f["errors"] == ["GitHub"] and f["stale"] is True  # old GitHub data is not relabelled fresh


def test_concurrent_news_refresh_is_skipped_not_crashed(db: Session) -> None:
    news.reset_state()
    started, release = threading.Event(), threading.Event()
    base = _feeds()

    def slow_feeds():  # type: ignore[no-untyped-def]
        started.set()
        release.wait(5)
        return base()

    from app.core.db import session_factory

    results: list[int] = []

    def worker() -> None:
        s = session_factory()()
        try:
            results.append(news.refresh(s, slow_feeds))
        finally:
            s.close()

    t = threading.Thread(target=worker)
    t.start()
    assert started.wait(5)
    assert news.refresh(db, base) == 0  # another refresh is running: returns at once
    release.set()
    t.join(5)
    assert results == [2]
    assert len(db.scalars(select(NewsItem)).all()) == 2


def test_news_symbol_with_dot_is_accepted(owner_client: TestClient) -> None:
    c = _override(owner_client, FakeMarket(default_coins()))
    assert c.get("/api/news?symbol=BTC.B").status_code == 200
    assert c.post("/api/news/refresh?limit=100").status_code == 200


def test_backend_messages_are_greek(client: TestClient) -> None:
    from tests.conftest import OWNER

    client.post("/api/auth/setup", json=OWNER)
    client.post("/api/auth/logout")
    r = client.post("/api/auth/login", json={**OWNER, "password": "wrong-password-123"})
    assert r.json()["detail"] == "Λάθος όνομα χρήστη ή κωδικός"
    client.cookies.clear()
    assert client.get("/api/agent").json()["detail"] == "Δεν έχεις συνδεθεί"
