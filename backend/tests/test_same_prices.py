# ruff: noqa: E501
"""The computer and the phone ask for prices by themselves, and show the same (0.45.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import User
from app.providers.base import ProviderUnavailable
from app.providers.binance import Binance
from app.services import automation, jobs, live_prices, paper, watchlist
from tests.test_hunt_024 import _quote, _watch, me  # noqa: F401

AT = live_prices.mark(utcnow())


class Market:
    """An exchange whose price changes every second. Its five-minute candles remember."""

    def __init__(self, gone: tuple[str, ...] = (), silent_after: int = 10**6) -> None:
        self.gone, self.silent_after, self.asked = gone, silent_after, 0

    def then(self, pair: str, t: datetime) -> float:
        return 1.1 if pair == "EURUSDT" else 100 + (t - AT).total_seconds() / 100

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.asked += 1
        q = dict(r.url.params)
        if self.asked > self.silent_after:
            raise httpx.ConnectError("no line")
        if q["symbol"] in self.gone:
            return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})
        assert r.url.path == "/api/v3/klines" and q["interval"] == "5m" and q["limit"] == "1"
        end = datetime.fromtimestamp((int(q["endTime"]) + 1) / 1000, UTC)
        assert end.timestamp() % 300 == 0
        p = str(self.then(q["symbol"], end))
        start = int((end - timedelta(minutes=5)).timestamp() * 1000)
        return httpx.Response(200, json=[[start, p, p, p, p, "5", start + 299_999, "500", 3, "1", "100", "0"]])


def source(m: Market) -> paper.BinancePrices:
    return paper.BinancePrices(Binance(transport=httpx.MockTransport(m), sleep=lambda s: None, requests_per_second=0))


def ask(db: Session, m: Market, now: datetime) -> Any:
    return automation.run_prices(db, now, lambda: (source(m), lambda: None), lambda d, c: None)


def forget() -> None:
    """Another device: it knows nothing of what the first one asked."""
    live_prices.reset()
    automation._last_prices = None


def test_the_mark_is_the_last_full_five_minutes_and_waits_for_the_candle_to_close() -> None:
    m = live_prices.mark
    assert m(AT + timedelta(seconds=5)) == m(AT + timedelta(minutes=4, seconds=59)) == AT
    assert m(AT + timedelta(seconds=4)) == m(AT) == AT - timedelta(minutes=5)


def test_two_devices_that_ask_at_other_moments_show_the_same(db: Session, me: User) -> None:  # noqa: F811
    _quote(db, "aaa", 95.0, candle_pair="AAAUSDT", age_h=3)
    _watch(db, me, "aaa")
    seen = []
    for later in (7, 68, 191, 299):
        forget()
        assert ask(db, Market(), AT + timedelta(seconds=later)) == 1
        it = watchlist.items(db, me, AT + timedelta(seconds=later))[0]
        seen.append((it["price_eur"], it["price_retrieved_at"]))
    assert len(set(seen)) == 1 and seen[0] == (pytest.approx(100 / 1.1), AT)
    assert ask(db, Market(), AT + timedelta(minutes=4)) is jobs.SKIPPED  # the same mark is asked for once
    assert ask(db, Market(), AT + timedelta(minutes=5, seconds=6)) == 1
    assert watchlist.items(db, me, AT + timedelta(minutes=6))[0]["price_eur"] == pytest.approx(103 / 1.1)


def test_a_pair_that_is_gone_costs_only_its_own_price(db: Session, me: User) -> None:  # noqa: F811
    for c in ("aaa", "bbb", "ccc"):
        _quote(db, c, 95.0, candle_pair=f"{c.upper()}USDT", age_h=3)
        _watch(db, me, c)
    now = AT + timedelta(minutes=1)
    assert ask(db, Market(gone=("BBBUSDT",)), now) == 2
    assert live_prices.newest("bbb") is None and live_prices.newest("ccc")
    forget()
    assert ask(db, Market(silent_after=2), now) == 1  # the line fell in the middle: what came counts
    assert live_prices.newest("aaa") and not live_prices.newest("ccc")
    forget()
    with pytest.raises(ProviderUnavailable):
        ask(db, Market(silent_after=0), now)


def test_a_candle_of_another_time_is_not_the_price() -> None:
    old = httpx.MockTransport(lambda r: httpx.Response(200, json=[[int((AT - timedelta(hours=1)).timestamp() * 1000), "1", "1", "1", "1", "5", 0, "5"]]))
    b = Binance(transport=old, sleep=lambda s: None, requests_per_second=0)
    assert b.closes(["AAAUSDT"], AT) == {}


def test_the_worth_on_paper_is_of_the_same_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = set()
    for later in (7, 100, 299):
        monkeypatch.setattr(paper, "utcnow", lambda later=later: AT + timedelta(seconds=later))
        seen.add(paper.ViewPrices(source(Market()), paper.ViewCache()).price("AAAUSDT"))
    assert seen == {100.0}


def test_an_open_page_learns_that_a_new_price_came(owner_client: TestClient, db: Session) -> None:
    def told() -> str | None:
        return owner_client.get("/api/notifications/unread-count").json()["prices_at"]

    owner = db.query(User).one()
    _quote(db, "aaa", 95.0, candle_pair="AAAUSDT", age_h=3)
    _watch(db, owner, "aaa")
    assert told() is None
    ask(db, Market(), AT + timedelta(minutes=1))
    first = told()
    ask(db, Market(), AT + timedelta(minutes=6))
    assert first and told() and told() != first
