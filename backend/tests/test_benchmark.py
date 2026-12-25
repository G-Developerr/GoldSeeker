# ruff: noqa: E501
"""0.11: the owner's moves against a fixed monthly purchase of BTC and ETH."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import learning as learning_api
from app.core.db import utcnow
from app.models import AuditLog, PaperAccount, PaperTrade, PortfolioTransaction, User, Venue
from app.services import benchmark, paper, portfolio
from app.services.venues import seed_venues
from tests.test_phase6 import FakePrices, _asset, _user

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def market(prices: dict[str, Any]) -> FakePrices:
    """prices: pair -> number or function of the day. EURUSDT is 1 unless given."""

    def fn(pair: str, t: datetime) -> float:
        p = {"EURUSDT": 1.0, **prices}[pair]
        return p(t) if callable(p) else p

    return FakePrices({}, fn)


def free_venue(db: Session) -> Venue:
    """No fee, no spread: the arithmetic can be checked by hand."""
    seed_venues(db)
    v = portfolio.active_venue(db)
    assert v is not None
    v.fee_model, v.flat_fee_pct, v.min_fee_eur, v.spread_estimate_pct = "flat", D("0"), None, D("0")
    db.commit()
    return v


def account(db: Session, u: User, days: int, start: str = "1000", **data: Any) -> PaperAccount:
    v = portfolio.active_venue(db)
    acc = PaperAccount(user_id=u.id, created_at=NOW - timedelta(days=days), venue_key=v.key if v else None,
                       data={"start_eur": start, "stops": {}, **data})
    db.add(acc)
    db.commit()
    return acc


def trade(db: Session, acc: PaperAccount, kind: str, days_ago: int, qty: str, price: str, fee: str = "0") -> None:
    db.add(PaperTrade(account_id=acc.id, kind=kind, symbol="SOL", coingecko_id="solana", pair="SOLUSDT", reason="manual",
                      executed_at=NOW - timedelta(days=days_ago), data={"quantity": qty, "price_eur": price, "fee_eur": fee}))
    db.commit()


def real(db: Session, u: User, kind: str, days_ago: int, qty: str, price: str, cg: str = "solana", sym: str = "SOL", now: datetime = NOW) -> None:
    db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol=sym, coingecko_id=cg, executed_at=now - timedelta(days=days_ago),
                                data={"quantity": qty, "price_eur": price, "fee_eur": "0"}))
    db.commit()


def lately(db: Session, u: User, kind: str, days_ago: int, qty: str, price: str, cg: str = "solana", sym: str = "SOL") -> None:
    """Counted from the real clock, for tests that look at the app as it is today."""
    real(db, u, kind, days_ago, qty, price, cg, sym, utcnow())


def test_monthly_dates_keep_the_day_and_fit_short_months() -> None:
    assert benchmark.monthly_dates(date(2026, 1, 31), date(2026, 4, 29)) == [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)]
    assert benchmark.monthly_dates(date(2026, 11, 5), date(2027, 1, 5)) == [date(2026, 11, 5), date(2026, 12, 5), date(2027, 1, 5)]


def test_paper_against_monthly_purchase(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    acc = account(db, u, 100)
    trade(db, acc, "buy", 90, "5", "100")  # 500 € of SOL, worth 80 each at the end
    turn = NOW - timedelta(days=5)  # after the fourth purchase
    src = market({"BTCUSDT": lambda t: 100.0 if t < turn else 200.0, "ETHUSDT": 50.0,
                  "SOLUSDT": lambda t: 100.0 if t < turn else 80.0})
    r = benchmark.paper_comparison(db, u, src, NOW)
    assert r is not None and r["known"] is True
    # default plan: a tenth of the start, half and half; 4 purchases in 100 days (day 0, then each month)
    assert r["plan"] == {"monthly_eur": "100", "btc_pct": 50, "chosen": False}
    assert r["simple"]["purchases"] == 4 and r["simple"]["spent_eur"] == "400.00" and r["simple"]["cash_eur"] == "600.00"
    # 200 € went to BTC at 100 and doubled; 200 € of ETH stayed flat
    assert r["simple"]["value_eur"] == "1200.00" and r["simple"]["return_pct"] == 20.0
    assert r["mine"]["value_eur"] == "900.00" and r["mine"]["return_pct"] == -10.0 and r["mine"]["max_drawdown_pct"] == 10.0
    assert r["diff_eur"] == "-300.00" and r["verdict"]["code"] == "behind" and "300,00 €" in r["verdict"]["text"]
    assert len(r["curve"]) == 101 and r["curve"][0]["mine"] == 0 and r["curve"][-1] == {"day": "2026-12-20", "mine": -10.0, "simple": 20.0}


def test_both_sides_pay_the_same_fee_and_spread(db: Session) -> None:
    u = _user(db)
    v = free_venue(db)
    v.flat_fee_pct, v.spread_estimate_pct = D("1"), D("2")
    db.commit()
    account(db, u, 5, dca={"monthly_eur": "100", "btc_pct": 100})
    r = benchmark.paper_comparison(db, u, market({"BTCUSDT": 100.0, "ETHUSDT": 100.0}), NOW)
    assert r is not None
    # 100 € -> 99 € of coin at 101 -> sold at 99 with a 1% fee: a flat market still costs money
    got = D("99") / D("101") * D("99")
    assert D(r["simple"]["value_eur"]) == pytest.approx(D("900") + got * D("0.99"), abs=D("0.02"))
    assert r["simple"]["fees_eur"] == "1.00" and r["verdict"]["code"] == "idle"


def test_the_euro_rate_of_each_day_is_used(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    account(db, u, 20, dca={"monthly_eur": "1000", "btc_pct": 100})
    # BTC flat in dollars while the euro goes from 1.00 to 1.25 dollars: a fifth of the value is gone in euro
    src = market({"BTCUSDT": 100.0, "ETHUSDT": 1.0, "EURUSDT": lambda t: 1.0 if t < NOW - timedelta(days=10) else 1.25})
    r = benchmark.paper_comparison(db, u, src, NOW)
    assert r is not None and r["simple"]["return_pct"] == -20.0


def test_a_past_moment_uses_the_price_of_that_hour(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    account(db, u, 20, dca={"monthly_eur": "1000", "btc_pct": 100})
    # doubles one hour after the moment asked about, before that day's candle closes
    src = market({"BTCUSDT": lambda t: 100.0 if t <= NOW else 200.0, "ETHUSDT": 1.0})
    r = benchmark.paper_comparison(db, u, src, NOW, exact=True)
    assert r is not None and r["simple"]["return_pct"] == 0.0


def test_unknown_fee_or_price_is_never_filled_in(db: Session) -> None:
    u = _user(db)
    v = free_venue(db)
    account(db, u, 30)
    r = benchmark.paper_comparison(db, u, FakePrices({}), NOW)
    assert r is not None and r["known"] is False and "τιμή του BTC" in r["reason"] and "simple" not in r
    v.flat_fee_pct = None
    db.commit()
    r = benchmark.paper_comparison(db, u, market({"BTCUSDT": 1.0, "ETHUSDT": 1.0}), NOW)
    assert r is not None and r["known"] is False and "άγνωστες" in r["reason"]


def test_reused_sale_money_is_not_new_money(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    _asset(db)
    real(db, u, "buy", 60, "1", "100")
    real(db, u, "sell", 40, "1", "120")
    real(db, u, "buy", 30, "1", "150")  # 120 from the sale + 30 new
    added, left = benchmark.new_money(portfolio.transactions(db, u))
    assert [str(v) for _, v in added] == ["100", "30"] and left == 0
    src = market({"SOLUSDT": lambda t: 150.0 if t < NOW - timedelta(days=5) else 195.0, "BTCUSDT": 10.0, "ETHUSDT": 10.0})
    r = benchmark.portfolio_comparison(db, u, src, NOW)
    assert r is not None and r["known"] is True and r["put_in_eur"] == "130.00"
    assert r["mine"]["profit_eur"] == "65.00" and r["mine"]["return_pct"] == 50.0
    assert r["simple"]["value_eur"] == "130.00" and r["verdict"]["code"] == "early" and "65,00 €" in r["verdict"]["text"]


def test_a_coin_without_price_history_makes_it_unknown(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    real(db, u, "buy", 20, "1", "100", cg="mystery", sym="MYS")
    r = benchmark.portfolio_comparison(db, u, market({"BTCUSDT": 1.0, "ETHUSDT": 1.0}), NOW)
    assert r is not None and r["known"] is False and "MYS" in r["reason"]


def test_benchmark_api(owner_client: TestClient, db: Session) -> None:
    c = owner_client
    src = market({"BTCUSDT": 100.0, "ETHUSDT": 100.0, "SOLUSDT": 100.0})
    src.prices = {"BTCUSDT": 100.0, "EURUSDT": 1.0}
    c.app.dependency_overrides[learning_api.get_price_factory] = lambda: lambda: (src, lambda: None)  # type: ignore[attr-defined]
    assert c.get("/api/learning/benchmark").json() == {"paper": None, "portfolio": None}
    assert c.put("/api/learning/benchmark", json={"monthly_eur": "50", "btc_pct": 70}).status_code == 400
    assert c.post("/api/learning/paper/account", json={"start_eur": "500"}).status_code == 200
    assert c.put("/api/learning/benchmark", json={"monthly_eur": "501", "btc_pct": 70}).status_code == 400
    assert c.put("/api/learning/benchmark", json={"monthly_eur": "50", "btc_pct": 101}).status_code == 422
    r = c.put("/api/learning/benchmark", json={"monthly_eur": "50", "btc_pct": 70}).json()["paper"]
    assert r["known"] is True and r["plan"] == {"monthly_eur": "50", "btc_pct": 70, "chosen": True}
    # the amount is part of the encrypted account, and the audit log does not repeat it
    log = db.scalar(select(AuditLog).where(AuditLog.action == "paper.benchmark_set"))
    assert log is not None and "50" not in str(log.detail)


def test_changing_the_plan_keeps_the_paper_levels(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    acc = account(db, u, 3)
    acc.data = {**acc.data, "stops": {"SOL": {"stop_eur": "90", "target_eur": None}}}
    db.commit()
    benchmark.set_plan(db, u, D("120"), 100)
    now = paper.active_account(db, u)
    assert now is not None and now.data["stops"]["SOL"]["stop_eur"] == "90" and benchmark.plan_of(now)["monthly_eur"] == "120"


# ---------------------------------------------------------------- prices kept for a moment


class CountingPrices:
    def __init__(self, value=100.0):
        self.value, self.asked = value, []

    def price(self, pair):
        self.asked.append(pair)
        return self.value

    def candles(self, pair, interval, start, end):
        self.asked.append((pair, interval))
        return [1] if self.value else []


def test_view_prices_are_asked_once_and_then_again_after_a_moment():
    now = [0.0]
    src, cache = CountingPrices(), paper.ViewCache(lambda: now[0])
    view = paper.ViewPrices(src, cache)
    day = datetime(2026, 1, 1, tzinfo=UTC)
    for _ in range(3):
        assert paper.ViewPrices(src, cache).price("BTCEUR") == 100.0
        view.candles("BTCEUR", "1d", day, day)
    assert src.asked == ["BTCEUR", ("BTCEUR", "1d")]
    now[0] = paper.ViewCache.PRICE_SECONDS + 1
    view.price("BTCEUR")
    assert len(src.asked) == 3


def test_view_prices_never_keep_a_missing_answer():
    src = CountingPrices(None)
    view = paper.ViewPrices(src, paper.ViewCache(lambda: 0.0))
    assert view.price("BTCEUR") is None and view.price("BTCEUR") is None
    assert len(src.asked) == 2


def test_only_the_screens_use_kept_prices():
    from app.api import learning

    assert learning.get_view_factory(paper.default_prices) is paper.view_prices
    other = lambda: (CountingPrices(), lambda: None)  # noqa: E731
    assert learning.get_view_factory(other) is other
    uses = {r.endpoint.__name__ for r in learning.router.routes
            if any(d.call is learning.get_view_factory for d in r.dependant.dependencies)}
    assert uses == {"get_paper", "get_benchmark", "paper_auto", "paper_rule", "get_portfolio_path"}  # the switch shows the page, it buys nothing
