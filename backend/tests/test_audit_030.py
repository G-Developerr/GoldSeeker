# ruff: noqa: E501
"""0.30: what the strict check of the whole project found. One test for each mistake that was put right."""

from __future__ import annotations

import base64
import dataclasses
import inspect
import os
import sqlite3
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import desktop, upgrade
from app.ai.llm import LLMUnavailable, OllamaProvider
from app.api import ops
from app.core.crypto import Cipher, generate_key
from app.core.db import sqlite_url, utcnow
from app.core.timeutil import month_key, month_start_utc
from app.models import (
    AgentMessage,
    AssetAssessment,
    AssetFundamentals,
    AssetPriceHistory,
    JobStatus,
    MarketPicture,
    MonthlyActual,
    Notification,
    PaperAccount,
    PaperTrade,
    PortfolioTransaction,
    User,
    Wallet,
)
from app.providers.base import ProviderError
from app.providers.binance import Binance
from app.providers.explorers import Holdings
from app.services import (
    account_safety,
    agent,
    automation,
    backups,
    benchmark,
    digest,
    exchange_import,
    health,
    jobs,
    live_prices,
    notifications,
    paper,
    portfolio,
    pulse,
    race,
    reports,
    revolut_import,
    sizing,
    supply,
    truth,
    wallets,
)
from app.services import opportunity_fund as fund
from app.services.venues import seed_venues
from tests.conftest import OWNER
from tests.market_fakes import Coin, FakeMarket
from tests.test_benchmark import free_venue, market
from tests.test_benchmark import lately as real
from tests.test_digest import headline
from tests.test_digest import scan as cycle
from tests.test_evolution_029 import NOW, Ticker, chart, growing, price, ready, told, waves, world
from tests.test_money_fixes import _quote
from tests.test_own_coins import crowd, follow, scan
from tests.test_phase3 import KW
from tests.test_phase4 import _buy, _ctx, _profile
from tests.test_phase5 import NOON, Fakes, _enable
from tests.test_phase6 import T0, FakePrices, _asset, _signal, _user, fake_source

MINUTES = timedelta(minutes=1)

# ---------------------------------------------------------------- money

HEAD = "Date(UTC),Pair,Side,Price,Executed,Amount,Fee\n"
RATE = {"EURUSDT": "1.25", "BNBEUR": "500", "BTCEUR": "50000"}


def _binance() -> Binance:
    def h(r: httpx.Request) -> httpx.Response:
        s, p = int(r.url.params["startTime"]), RATE.get(r.url.params["symbol"], "1")
        return httpx.Response(200, json=[[s + i * 3600000, p, p, p, p, "1", 0, "1", 1, "0", "0", "0"] for i in range(1000)])

    return Binance(transport=httpx.MockTransport(h), **KW)


def _import(db: Session, u: User, body: str) -> None:
    raw = (HEAD + body).encode()
    lines = {r.line for r in revolut_import.analyse(db, u, raw, _binance) if r.status == "new"}
    revolut_import.commit(db, u, raw, lines, _binance)


def test_a_fee_in_another_coin_does_not_make_a_purchase_an_exchange(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _quote(db, "sol", 80)
    _quote(db, "bnb", 500)
    _buy(db, u, "BNB", "0.1", "500", days_ago=70)
    at = utcnow().replace(minute=0, second=0, microsecond=0)
    _import(db, u, f"{at:%Y-%m-%d %H:%M:%S},SOLUSDT,BUY,100,3SOL,300USDT,0.0005BNB\n")
    assert D(portfolio.summary(db, u)["month"]["invested_eur"]) >= 240
    assert not any(t.exchanged for t in portfolio.transactions(db, u))


def test_money_that_goes_round_does_not_hide_a_fall(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    now = utcnow().replace(minute=0, second=0, microsecond=0)

    def add(kind: str, symbol: str, q: str, p: str, days: float) -> None:
        db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol=symbol, coingecko_id=symbol.lower(), executed_at=now - timedelta(days=days),
                                    data={"quantity": q, "price_eur": p, "fee_eur": "0", "exchanged": kind == "buy" and days < 50}))  # fmt: skip

    add("buy", "SOL", "10", "100", 60)
    for i in range(5):  # out and in again, each time a tenth poorer
        q = f"{10 * 0.9**i:.6f}"
        add("sell", "SOL", q, "100", 40 - i)
        add("buy", "SOL", f"{10 * 0.9 ** (i + 1):.6f}", f"{100 / 0.9:.6f}", 40 - i)
    db.commit()
    _quote(db, "sol", 100)
    down = portfolio.summary(db, u)["drawdown"]
    assert down["known"] and down["pct"] == pytest.approx(41, abs=1)  # 1000 € became 590 €


def test_an_exchange_is_not_new_money(db: Session) -> None:
    free_venue(db)
    u = _user(db)
    _asset(db)
    _asset(db, "bitcoin", "BTC", "BTCUSDT")
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)

    def add(kind: str, symbol: str, cg: str, days: int, swap: bool = False) -> None:
        db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol=symbol, coingecko_id=cg, executed_at=now - timedelta(days=days),
                                    data={"quantity": "1", "price_eur": "100", "fee_eur": "0", "exchanged": swap}))  # fmt: skip
        db.commit()

    add("buy", "BTC", "bitcoin", 60)
    add("buy", "SOL", "solana", 40, True)  # the importer writes the buy first
    add("sell", "BTC", "bitcoin", 40)
    src = market({"SOLUSDT": 100.0, "BTCUSDT": 100.0, "ETHUSDT": 100.0})
    assert D(benchmark.portfolio_comparison(db, u, src, now)["put_in_eur"]) == 100
    assert D(reports.monthly(db, u, now.year)["totals"]["portfolio_invested_eur"]) == 100


def test_the_approval_of_the_fund_is_not_added_to_the_months_money(db: Session) -> None:
    import math

    seed_venues(db)
    u = _user(db)
    _profile(db, u, approved_at=month_start_utc(month_key(utcnow())) - timedelta(days=40))
    for i, s in enumerate(("bitcoin", "sol")):
        closes = [100 + (9 if i == 0 else 3) * math.sin(k * (0.7 + 0.9 * i)) for k in range(120)]
        db.add(AssetPriceHistory(coingecko_id=s, symbol=s.upper(), last_day=utcnow().date(), closes=closes))
    db.commit()
    fund.approve(db, u, "SOL", D("100"), fund.state(db, u, [], D("300"), True))
    _quote(db, "sol", 100)
    ctx = _ctx(db, u)
    z = sizing.size(db, ctx, symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=98)
    budget = next(D(x["max_eur"]) for x in z["limits"] if x["code"] == "budget")
    assert budget == max(sizing.budget_left(ctx), D("100"))


@pytest.mark.parametrize(("name", "coin"), [("XXBT", "BTC"), ("XETH", "ETH"), ("XAUT", "XAUT"), ("XDCE", "XDCE"), ("ZEUR", "EUR"), ("ZETA", "ZETA")])
def test_kraken_names(name: str, coin: str) -> None:
    assert exchange_import._kraken_coin(name) == coin


def test_a_trailing_stop_is_not_missed_when_the_daily_candles_do_not_come(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _asset(db)
    start = datetime(2026, 11, 1, 10, tzinfo=UTC)

    def fn(pair: str, t: datetime) -> float:
        h = (t - start).total_seconds() / 3600
        if pair == "EURUSDT":
            return 1.0
        if pair == "BTCUSDT":
            return 1000 + h / 24
        return 100.0 if h < 0 else 100 + h / 4 if h < 480 else 220 - (h - 480) * 8 if h < 492 else 230.0

    class Source(FakePrices):
        broken = True

        def candles(self, pair: str, interval: str, a: datetime, b: datetime) -> list:
            return [] if self.broken and interval == "1d" and pair == "SOLUSDT" else super().candles(pair, interval, a, b)

    acc = PaperAccount(user_id=u.id, created_at=start, venue_key="revolut_x", data={"start_eur": "1000", "stops": {"SOL": {
        "stop_eur": "90", "target_eur": None, "set_at": start.isoformat(), "rule": {"from": start.isoformat(), "price_eur": "100"}}}})  # fmt: skip
    db.add(acc)
    db.flush()
    db.add(PaperTrade(account_id=acc.id, kind="buy", symbol="SOL", coingecko_id="solana", pair="SOLUSDT", reason="manual", executed_at=start,
                      data={"quantity": "1", "price_eur": "100", "fee_eur": "0"}))  # fmt: skip
    db.commit()
    src = Source({"SOLUSDT": 230.0, "EURUSDT": 1.0, "BTCUSDT": 1100.0}, fn)
    now = start + timedelta(hours=520)
    assert paper.check_levels(db, acc, src, now) == []
    src.broken = False
    closed = paper.check_levels(db, acc, src, now + 5 * MINUTES)
    assert len(closed) == 1 and closed[0].executed_at < start + timedelta(hours=493)


# ---------------------------------------------------------------- prices and research


def _down(_: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("offline")


def _offline() -> tuple[paper.BinancePrices, Any]:
    b = Binance(transport=httpx.MockTransport(_down), sleep=lambda _: None, requests_per_second=0)
    return paper.BinancePrices(b), b.close


def test_no_internet_is_a_failed_check_and_not_a_good_one(db: Session) -> None:
    u = _user(db)
    _asset(db)
    follow(db, u, "solana")
    jobs.run(db, "pulse", automation.run_pulse, NOW, _offline, sensitive=True)
    jobs.run(db, "prices", automation.run_prices, NOW, _offline, Fakes(), sensitive=True)
    for job in ("pulse", "prices"):
        s = db.get(JobStatus, job)
        assert s.consecutive_failures == 1 and s.last_success_at is None, job
    with pytest.raises(ProviderError):  # and it is tried again soon, not in an hour
        automation.run_pulse(db, NOW + 11 * MINUTES, _offline)


def test_offline_the_pairs_are_not_asked_one_by_one(db: Session) -> None:
    u, asked = _user(db), [0]
    for i in range(20):
        _asset(db, f"c{i}", f"C{i}", f"C{i}USDT")
        follow(db, u, f"c{i}")

    def h(r: httpx.Request) -> httpx.Response:
        asked[0] += 1
        return _down(r)

    b = Binance(transport=httpx.MockTransport(h), sleep=lambda _: None, requests_per_second=0)
    with pytest.raises(ProviderError):
        live_prices.refresh(db, [f"c{i}" for i in range(20)], paper.BinancePrices(b), {}, utcnow())
    assert asked[0] < 10


@pytest.mark.parametrize("kind", ["pullback", "pegged"])
def test_the_pair_of_another_coin_is_never_used(db: Session, kind: str) -> None:
    """Same ticker, another coin: neither when its candles fail once, nor when its price hardly moves."""
    seed_venues(db)
    follow(db, _user(db), "DUP")
    dup = Coin("DUP", kind, 2e9, 9e8, cg_price_factor=0.01)
    for fail in (set(), {"klines:DUPUSDT"}, set()):
        scan(db, FakeMarket([*crowd(), dup], fail=fail))
        assert live_prices.pair_of(db, "dup") is None


def test_a_ticker_that_changed_hands_loses_its_pair(db: Session) -> None:
    seed_venues(db)
    follow(db, _user(db), "DUP")
    scan(db, FakeMarket([*crowd(), Coin("DUP", "pullback", 2e9, 9e8)]))
    assert live_prices.pair_of(db, "dup") == ("DUPUSDT", "DUP")
    scan(db, FakeMarket([*crowd(), Coin("DUP", "pullback", 2e9, 9e8, cg_price_factor=0.01)]))
    assert live_prices.pair_of(db, "dup") is None


def test_one_timeout_does_not_give_up_on_an_old_signal(db: Session) -> None:
    _signal(db)
    inner = world(lambda t: 100 if t < T0 + timedelta(days=2) else 80)
    first = [True]

    def src(pair: str, interval: str, start: datetime, end: datetime) -> list:
        if pair == "SOLUSDT" and first[0]:
            first[0] = False
            raise ProviderError("one timeout")
        return inner(pair, interval, start, end)

    now = T0 + timedelta(days=140)
    truth.refresh(db, lambda: (src, lambda: None), now)
    assert truth.view(db)["rows"][0]["state"] != "unknown"
    truth.refresh(db, lambda: (src, lambda: None), now + timedelta(days=1))
    assert truth.view(db)["rows"][0]["state"] == "closed"


def test_an_outage_is_seen_by_the_page_of_the_systems_health(db: Session) -> None:
    _signal(db)

    def down(*_: object) -> list:
        raise ProviderError("down")

    jobs.run(db, "truth", truth.refresh, lambda: (down, lambda: None), T0 + timedelta(days=3))
    assert db.get(JobStatus, "truth").consecutive_failures == 1


def test_a_removed_pair_does_not_stop_the_others(db: Session) -> None:
    _signal(db)
    _signal(db, cg="dead", sym="DEAD", pair="DEADUSDT", inv=90.0)
    inner = world(lambda _: 100)

    def src(pair: str, *a: Any) -> list:
        if pair == "DEADUSDT":
            raise ProviderError("HTTP 400")
        return inner(pair, *a)

    for hours in (72, 73, 80, 72 + 24 * 8):
        truth.refresh(db, lambda: (src, lambda: None), T0 + timedelta(hours=hours))
    rows = {r["symbol"]: r["state"] for r in truth.view(db)["rows"]}
    assert rows["DEAD"] == "unknown" and rows["SOL"] == "open"


def test_a_coin_that_left_the_exchange_stays_in_the_race(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(race, "COINS", ["BTC", "ETH", "SOL"])
    gone, inner = datetime(2027, 1, 20, tzinfo=UTC), fake_source(growing)

    def src(pair: str, interval: str, start: datetime, end: datetime) -> list:
        return inner(pair, interval, start, min(end, gone) if pair == "SOLUSDT" else end)

    d = race.compute(src, date(2027, 3, 1))
    assert "SOL" in d["stopped"]
    assert d["rule"]["open"] == sum(t["exit"] is None for t in d["rule_trades"])


def test_tokens_that_get_a_name_today_did_not_arrive_today(db: Session) -> None:
    w = Wallet(user_id=_user(db).id, network="ethereum", data={"address": "0x" + "a" * 40, "label": "Main"})
    db.add(w)
    db.commit()
    known = [False]

    class Explorer:
        def __init__(self, _: str) -> None: ...

        def holdings(self, _: str) -> Holdings:
            return Holdings(D(1), {"0xlink": D(50)})

        def close(self) -> None: ...

    class Gecko:
        def contracts(self) -> dict:
            if not known[0]:
                raise ProviderError("429")
            return {"ethereum": {"0xlink": "chainlink"}}

        def close(self) -> None: ...

    wallets.check(db, w, Explorer, Gecko)
    known[0] = True
    db.get(MarketPicture, "contracts").attempted_at -= timedelta(hours=7)
    w.data = {**w.data, "tried_at": (datetime.now(UTC) - timedelta(hours=7)).isoformat()}
    db.commit()
    automation.run_wallets(db, None, Fakes(), Explorer, Gecko)
    assert w.data["coins"].get("chainlink") == "50"
    assert db.scalars(select(Notification)).all() == []


# ---------------------------------------------------------------- messages


def test_a_move_that_fades_is_told_once(db: Session) -> None:
    u, r = ready(db)
    hour, _ = pulse.bars(r)
    price(db, r.price_eur, NOW)
    automation.check_moves(db, u, Fakes(), NOW)
    sent = []
    for i, k in enumerate((2.3, 1.8, 1.4)):
        price(db, r.price_eur * (1 + k * hour / 100), NOW + i * 5 * MINUTES)
        sent.append(automation.check_moves(db, u, Fakes(), NOW + i * 5 * MINUTES))
    assert sent[0]
    assert sum("την τελευταία ώρα" in n.title or "σε 24 ώρες" in n.title for n in told(db, "move")) == 1


def test_the_next_support_that_breaks_is_news(db: Session) -> None:
    u, r = ready(db)

    def step(p: float, at: datetime) -> int:
        pulse._kept["solana"] = dataclasses.replace(pulse._kept["solana"], at=at, recent=())
        price(db, p, at)
        return automation.check_moves(db, u, Fakes(), at)

    under = 1 - 0.6 * r.usual_day_pct / 100
    step(r.support_eur * under, NOW)  # a level counts when two checks in a row find it broken
    step(r.support_eur * under, NOW + 5 * MINUTES)
    assert any("στήριξ" in f"{n.title} {n.body}" for n in told(db, "move"))
    lower = r.support_eur * 0.9
    pulse._kept["solana"] = dataclasses.replace(pulse._kept["solana"], support_eur=lower)
    later = NOW + timedelta(hours=16)
    step(lower * 1.01, later)
    step(lower * under, later + 5 * MINUTES)
    step(lower * under, later + 10 * MINUTES)
    assert any("στήριξ" in f"{n.title} {n.body}" for n in told(db, "move") if n.created_at >= later)


def test_noon_does_not_repeat_what_was_already_said(db: Session) -> None:
    u, r = ready(db)
    cycle(db, 1, {"BTC": {}}, now=NOW)
    digest.keep_morning(db, u, NOW - timedelta(hours=3))
    t = NOW + timedelta(hours=1, minutes=55)
    pulse.refresh(db, ["solana"], FakePrices({"EURUSDT": 1.0}, waves), t)
    r = pulse.of("solana", t)
    price(db, r.price_eur, t)
    price(db, r.price_eur * (1 - (pulse.bars(r)[0] + 1) / 100), t)
    assert automation.check_moves(db, u, Fakes(), t)
    automation.run_updates(db, t + 5 * MINUTES, Fakes())
    said = [n.body for n in told(db, "update")]
    assert not any("την τελευταία ώρα" in b for b in said)


def test_nothing_important_is_cut_without_a_word(db: Session) -> None:
    u, f = _user(db), Fakes()
    morning, noon = NOON.replace(hour=7), NOON.replace(hour=13)
    _enable(db, u)
    names = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH"]
    for s in names:
        real(db, u, "buy", 5, "1", "100", s.lower(), s)
    cycle(db, 1, {s: {} for s in names}, now=morning)
    digest.keep_morning(db, u, morning)
    cycle(db, 1, {s: {"change_24h_pct": -15.0} for s in names}, now=noon)
    automation.run_updates(db, noon, f)
    title, body = f.ch["telegram"].sent[-1]
    assert "8 σημαντικά νέα" in title
    assert all(s in body for s in names) or "…και άλλα 2" in body


def test_a_coin_that_grows_a_little_every_day_is_told_once(db: Session) -> None:
    u = _user(db)
    follow(db, u, "SOL")
    cycle(db, 1, {"SOL": {}}, now=NOON)
    row = AssetFundamentals(coingecko_id="sol", retrieved_at=NOON, data={}, errors=[])
    db.add(row)
    db.commit()
    points = chart(dict.fromkeys(range(200, 365), 0.35))
    for k in range(10):
        some = points[: 356 + k]
        row.data = {"supply": supply.read(some)}
        db.commit()
        automation.check_supply(db, u, Fakes(), datetime.combine(some[-1][0], datetime.min.time(), UTC) + timedelta(hours=12))
    assert len({n.dedup_key for n in told(db, "move")}) == len(told(db, "move")) == 1


def test_one_story_in_many_newspapers_is_one_message_and_only_about_its_coin(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 5, "1", "100", "eth", "ETH")
    c = cycle(db, 1, {"ETH": {}})
    for t in ("KelpDAO exploited for $290M through a bridge", "Attacker drains KelpDAO, $290M stolen in exploit"):
        headline(db, t, "The bridge to Ethereum was used.", symbols=("ETH",), flags=("hack",))
    automation.after_cycle(db, c.id, Fakes())
    assert told(db, "news") == []


def test_a_broken_check_is_not_hidden(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _user(db)
    c, ran = cycle(db, 1, {"SOL": {}}), []

    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(automation, "check_holdings", boom)
    monkeypatch.setattr(automation, "check_risk", lambda *_a, **_k: ran.append(1))
    jobs.run(db, "after_cycle", automation.after_cycle, c.id, Fakes())
    assert db.get(JobStatus, "after_cycle").consecutive_failures == 1 and ran == [1]


def test_a_coin_both_bought_and_watched_is_told_once(db: Session) -> None:
    u, f = _user(db), Fakes()
    _enable(db, u)
    notifications.set_prefs(db, u, {"quiet": {"enabled": False}})
    real(db, u, "buy", 5, "1", "100", "sol", "SOL")
    follow(db, u, "SOL")
    cycle(db, 3, {"SOL": {"price_eur": 100.0}})
    c = cycle(db, 0, {"SOL": {"price_eur": 75.0}})
    automation.after_cycle(db, c.id, f)
    assert sum("ακύρωσης" in t for t, _ in f.ch["telegram"].sent) <= 1


# ---------------------------------------------------------------- security, backups, start


def test_what_the_owner_says_about_their_money_is_kept_encrypted(owner_client: TestClient, db: Session) -> None:
    u = db.scalar(select(User))
    agent.chat(db, u, "Ο μισθός μου είναι 1234, τι είναι το RSI;", lambda: None, None, lambda: None)
    rows = db.execute(text("select content, secret from agent_messages")).fetchall()
    assert rows and not any("1234" in f"{r[0]}{r[1]}" for r in rows)


def test_older_messages_about_money_are_encrypted_at_the_next_start(owner_client: TestClient, db: Session) -> None:
    db.add_all([AgentMessage(role="user", content="Ο μισθός μου είναι 1234", private=False), AgentMessage(role="assistant", content="Με 1234 €...", private=False),
                AgentMessage(role="user", content="Τι είναι το RSI;", private=False)])  # fmt: skip
    db.commit()
    assert agent.hide_own_money(db) == 2
    assert agent.hide_own_money(db) == 0
    assert "1234" not in str(db.execute(text("select content, secret from agent_messages")).fetchall())


def test_the_local_ai_is_never_asked_through_a_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []
    real_client = httpx.Client

    def client(*a: Any, **k: Any) -> httpx.Client:
        seen.append(k.get("trust_env", True))
        return real_client(*a, **{**k, "transport": httpx.MockTransport(_down)})

    monkeypatch.setattr(httpx, "Client", client)
    with pytest.raises(LLMUnavailable):
        OllamaProvider("http://localhost:11434", "m").complete("s", "x")
    assert seen == [False]


def test_deleting_the_financial_data_deletes_all_of_it(owner_client: TestClient, db: Session) -> None:
    u = db.scalar(select(User))
    db.add(MonthlyActual(user_id=u.id, month="2026-11", data={"income_eur": "1", "expenses_eur": "1"}))
    db.commit()
    backups.create(db, "manual")
    ask = {"password": OWNER["password"], "confirm": "DELETE"}
    first = owner_client.post("/api/privacy/delete-financial-data", json=ask).json()
    assert first["deleted_months"] == 1 and first["backups_left"] == 1
    second = owner_client.post("/api/privacy/delete-financial-data", json={**ask, "backups": True}).json()
    assert second["deleted_backups"] == 1 and second["backups_left"] == 0
    db.expire_all()
    assert db.scalars(select(MonthlyActual)).all() == []


def test_a_clock_that_was_ahead_does_not_stop_the_backups(owner_client: TestClient, db: Session) -> None:
    backups.create(db, "scheduled", now=utcnow() + timedelta(days=200))
    now = utcnow() + timedelta(days=30)
    assert backups.is_due(db, now)
    assert next(c for c in health.check_backups(db, now) if c["key"] == "backup")["status"] != "ok"
    u = db.scalar(select(User))
    assert not next(c for c in account_safety.overview(db, u, now)["checks"] if c["key"] == "backup")["ok"]


def test_a_restore_keeps_the_folder_of_today(owner_client: TestClient, db: Session, tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    backups.save_config(db, schedule="daily", keep=14, folder=str(old))
    blob = (old / backups.create(db, "manual").file_name).read_bytes()
    backups.save_config(db, schedule="daily", keep=14, folder=str(new))
    done = backups.restore(db, blob)
    assert backups.config(db)["dir"] == str(new)
    assert done.detail["safety_backup"] in [f["name"] for f in backups.list_files(db)]


def test_the_check_of_an_uploaded_backup_does_not_hold_the_app() -> None:
    assert "run_in_threadpool" in inspect.getsource(ops.backup_upload)


KEY = base64.urlsafe_b64encode(b"k" * 32).decode()


@pytest.mark.parametrize("raw", [KEY.encode(), f"GoldSeeker κλειδί ανάκτησης (κλειδί ab)\n\n{KEY}\n\nΦύλαξέ το\n".encode(), b"\xef\xbb\xbf" + KEY.encode(), KEY.encode("utf-16")])
def test_the_recovery_file_works_as_the_key(tmp_path: Path, raw: bytes) -> None:
    (tmp_path / desktop.KEY_FILE).write_bytes(raw)
    assert desktop.ensure_key(tmp_path) == KEY


def test_half_a_key_is_refused(tmp_path: Path) -> None:
    (tmp_path / desktop.KEY_FILE).write_text(KEY[:-3])
    with pytest.raises(desktop.KeyFileError):
        desktop.ensure_key(tmp_path)


def test_the_key_of_another_installation_is_refused(tmp_path: Path) -> None:
    file = tmp_path / desktop.DB_FILE
    upgrade.upgrade(file, desktop.alembic_config(sqlite_url(file)))
    right, wrong = generate_key(), generate_key()
    desktop.check_key(file, wrong)  # nothing in it yet
    with sqlite3.connect(file) as con:
        con.execute("insert into agent_messages(role, content, secret, private, created_at) values('user', '', ?, 1, '2026-01-01 00:00:00')", (Cipher.from_config(right).encrypt("x"),))
    con.close()
    desktop.check_key(file, right)
    with pytest.raises(desktop.KeyFileError):
        desktop.check_key(file, wrong)


def test_an_update_that_is_cut_off_leaves_the_database_as_it_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic import command

    file = tmp_path / desktop.DB_FILE
    cfg = desktop.alembic_config(sqlite_url(file))
    command.upgrade(cfg, "0013")
    whole = command.upgrade

    class Off(BaseException):
        """The computer went off."""

    def cut(c: Any, _: str) -> None:
        whole(c, "+1")
        raise Off

    monkeypatch.setattr(command, "upgrade", cut)
    with pytest.raises(Off):
        upgrade.upgrade(file, cfg)

    def at() -> str:
        con = sqlite3.connect(file)
        try:
            return con.execute("select version_num from alembic_version").fetchone()[0]
        finally:
            con.close()

    assert at() == "0013"
    monkeypatch.setattr(command, "upgrade", whole)
    upgrade.upgrade(file, desktop.alembic_config(sqlite_url(file)))
    assert at() > "0013" and not file.with_name(file.name + ".updating").exists()


def test_closing_puts_everything_into_the_file_itself(tmp_path: Path) -> None:
    file = tmp_path / desktop.DB_FILE
    con = sqlite3.connect(file)
    con.execute("pragma journal_mode=wal")
    con.execute("create table t(x)")
    con.execute("insert into t values(1)")
    con.commit()
    desktop.flush_database(file)
    wal = file.with_name(file.name + "-wal")
    assert not wal.exists() or os.path.getsize(wal) == 0
    con.close()


def test_a_live_price_is_used_everywhere_and_an_old_one_nowhere(db: Session) -> None:
    _asset(db)
    a = db.scalars(select(AssetAssessment)).one()
    later = utcnow()
    live_prices.refresh(db, ["solana"], Ticker(SOLUSDT=a.price_eur * 0.95), {"solana": a.price_eur}, later)
    assert live_prices.of(a) == (pytest.approx(a.price_eur * 0.95), later)
