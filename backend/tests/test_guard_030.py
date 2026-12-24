# ruff: noqa: E501
"""0.30: the guard of what was bought, and signals bought by themselves with virtual money."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.api.learning import get_view_factory
from app.core.db import utcnow
from app.models import AgentMessage, Notification, PaperTrade, PortfolioTransaction, User
from app.providers.base import ProviderError
from app.providers.binance import Candle
from app.services import (
    agent,
    automation,
    autopaper,
    digest,
    guard,
    jobs,
    journal,
    live_prices,
    paper,
    portfolio,
    precheck,
)
from app.services import agent_nlu as nlu
from app.services.venues import seed_venues
from tests.test_benchmark import real
from tests.test_digest import scan
from tests.test_evolution_029 import Ticker, waves
from tests.test_phase5 import Fakes
from tests.test_phase6 import T0, FakePrices, _asset, _signal, _user

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def days(closes: list[float], end: datetime = NOW, spread: float = 1.0) -> list[Candle]:
    """Daily candles that end with today's unfinished one; each goes `spread` above and below its close."""
    today = end.replace(hour=0, minute=0)
    n = len(closes)
    return [Candle(today - DAY * (n - 1 - i), c, c + spread, c - spread, c, 1.0, c) for i, c in enumerate(closes)]


def opened(back: int, price: float) -> guard.Opened:
    return guard.Opened("solana", "SOL", NOW - DAY * back, price)


def test_the_stop_starts_at_the_plan_and_only_moves_up() -> None:
    closes = [100.0] * 40 + [100 + 2 * i for i in range(1, 11)] + [118.0]
    s = guard.follow(opened(10, 102), days(closes), 90.0, NOW)
    assert s is not None and s.start == "research" and s.first_eur == 90 and s.broken_at is None
    assert 110 < s.stop_eur < 118 and s.raised_at is not None
    lower = guard.follow(opened(10, 102), days([*closes[:-1], 116.0]), 90.0, NOW)
    assert lower is not None and lower.stop_eur == s.stop_eur  # today's price does not move it


def test_without_a_plan_it_starts_three_usual_days_under_the_price() -> None:
    s = guard.follow(opened(3, 100), days([100.0] * 45), None, NOW)
    assert s is not None and s.start == "atr" and s.first_eur == pytest.approx(94)  # each day goes 2 up and down
    assert guard.follow(opened(3, 100), days([100.0] * 45), 120.0, NOW).start == "atr"  # type: ignore[union-attr]  # a "stop" above the price is not one
    assert guard.follow(opened(3, 100), days([100.0] * 8), None, NOW) is None  # too little history: nothing is made up


def test_a_broken_stop_stays_where_it_broke() -> None:
    closes = [100.0] * 40 + [101, 102, 103, 80, 81, 82, 83]
    s = guard.follow(opened(6, 100), days([float(c) for c in closes]), 95.0, NOW)
    assert s is not None and s.broken_at == NOW.replace(hour=0) - DAY * 3 and s.stop_eur < 103
    # The low of the day of the purchase may be older than the purchase.
    early = days([100.0] * 40 + [100.0, 101.0, 102.0])
    early[-3] = Candle(early[-3].open_time, 100, 101, 70, 100, 1.0, 100)
    kept = guard.follow(opened(2, 100), early, 95.0, NOW)
    assert kept is not None and kept.broken_at is None


def test_a_position_begins_after_the_last_time_it_was_sold_out(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 40, "1", "50")
    real(db, u, "sell", 30, "1", "60")
    real(db, u, "buy", 20, "1", "70")
    real(db, u, "buy", 10, "1", "90")
    o = guard.opened(portfolio.transactions(db, u))
    assert len(o) == 1 and o[0].price_eur == 70


def test_three_losing_sales_in_a_row_ask_for_a_pause() -> None:
    def r(back: float, pnl: str, symbol: str = "SOL") -> portfolio.Realized:
        at = NOW - DAY * back
        return portfolio.Realized(1, symbol, at, "2026-12", Decimal(1), Decimal(1), Decimal(1), Decimal(pnl))

    rp = portfolio.Replay(realized=[r(9, "5"), r(8, "-1"), r(5, "-1", "ETH"), r(1, "-1")])
    assert guard.streak(rp) == (3, NOW - DAY)
    half = portfolio.Replay(realized=[r(8, "-1"), r(1, "-1"), r(1, "-2")])  # one position sold in two parts
    assert guard.streak(half)[0] == 2
    assert guard.streak(portfolio.Replay(realized=[r(3, "-1"), r(1, "2")]))[0] == 0


def test_the_amount_on_paper_risks_one_percent_and_no_more_than_a_fifth() -> None:
    a = autopaper.amount(Decimal(1000), Decimal(1000), Decimal(100), Decimal(90), Decimal(0))
    assert a == Decimal("100.00")
    assert autopaper.amount(Decimal(1000), Decimal(1000), Decimal(100), Decimal(99), Decimal(0)) == Decimal("200.00")
    assert autopaper.amount(Decimal(1000), Decimal(50), Decimal(100), Decimal(90), Decimal(0)) == Decimal("50.00")
    assert autopaper.amount(Decimal(1000), Decimal(1000), Decimal(100), Decimal(101), Decimal(0)) == 0


def test_the_page_adds_everything_up(db: Session) -> None:
    u = _user(db)
    _asset(db)
    real(db, u, "buy", 5, "1", "100")
    guard.reset()
    assert guard.refresh(db, [u], FakePrices({"EURUSDT": 1.0}, waves), NOW) == 1
    v = guard.view(db, u, NOW)
    c = v["coins"][0]
    assert c["symbol"] == "SOL" and c["start"] in ("atr", "again") and 0 < c["stop_eur"] < 103
    guard.reset()
    assert guard.view(db, u, NOW)["coins"][0]["state"] == "unknown"


# ---------------------------------------------------------------- what runs by itself


def now() -> datetime:
    """The worth of the portfolio is always asked for this moment."""
    return utcnow()


def _bought(db: Session, price: str = "100") -> User:
    u = _user(db)
    _asset(db)
    real(db, u, "buy", 5, "1", price)
    return u


def _since(u: User) -> datetime:
    """The purchase the stop belongs to."""
    return guard.opened(portfolio.transactions(object_session(u), u))[0].at


def _kept(u: User, **changes: object) -> None:
    s = guard.Stop("solana", "SOL", _since(u), 100.0, 90.0, "atr", 95.0, None, None, now())
    guard._kept[(u.id, "solana")] = replace(s, **changes)


def _price(db: Session, eur: float) -> None:
    live_prices.refresh(db, ["solana"], Ticker(SOLUSDT=eur), {"solana": eur}, now())


def _sent(db: Session, kind: str) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.kind == kind).order_by(Notification.id)))


def test_a_broken_stop_is_told_once_and_without_amounts(db: Session) -> None:
    u = _bought(db)
    _kept(u)
    _price(db, 97.0)
    assert automation.check_guard(db, u, Fakes(), now()) == 0
    _price(db, 94.0)
    assert automation.check_guard(db, u, Fakes(), now()) == 1
    assert automation.check_guard(db, u, Fakes(), now() + timedelta(hours=1)) == 0
    n = _sent(db, "holding")
    assert len(n) == 1 and "stop" in n[0].title and "€" not in n[0].title + n[0].body and n[0].link == "/guard"


def test_a_stop_that_broke_days_ago_is_no_longer_a_message(db: Session) -> None:
    u = _bought(db)
    _kept(u, broken_at=now() - 3 * DAY)
    assert automation.check_guard(db, u, Fakes(), now()) == 0


def test_a_stop_above_the_cost_is_good_news_only_after_the_fees(db: Session) -> None:
    seed_venues(db)
    u = _bought(db)
    _price(db, 140.0)
    _kept(u, stop_eur=100.05)  # the fees and the difference of the prices eat more than this
    assert automation.check_guard(db, u, Fakes(), now()) == 0
    _kept(u, stop_eur=120.0)
    assert automation.check_guard(db, u, Fakes(), now()) == 1
    assert _sent(db, "holding")[0].severity == "info"


def test_all_stops_together_over_the_limit_and_the_pause(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _bought(db)
    v = guard.view(db, u, NOW)
    monkeypatch.setattr(guard, "view", lambda *_: {**v, "at_stops": {**v["at_stops"], "over": True}, "pause_until": NOW + DAY, "losses_in_a_row": 3})
    for hour in (0, 1):
        automation.check_guard_risk(db, u, Fakes(), NOW + timedelta(hours=hour))
    assert len(_sent(db, "risk")) == 2


def test_the_guard_runs_every_hour_and_tries_again_soon_after_a_failure(db: Session) -> None:
    _bought(db)

    class Down(FakePrices):
        def candles(self, *_: object) -> list[Candle]:
            raise ProviderError("down")

    def of(src: FakePrices):  # noqa: ANN202
        return lambda: (src, lambda: None)

    with pytest.raises(ProviderError):
        automation.run_guard(db, NOW, of(Down({"EURUSDT": 1.0}, waves)), Fakes())
    good = of(FakePrices({"EURUSDT": 1.0}, waves))
    assert automation.run_guard(db, NOW + timedelta(minutes=5), good, Fakes()) is jobs.SKIPPED
    assert automation.run_guard(db, NOW + timedelta(minutes=11), good, Fakes()) == 1
    assert automation.run_guard(db, NOW + timedelta(minutes=50), good, Fakes()) is jobs.SKIPPED


def test_with_nothing_bought_the_guard_asks_nobody(db: Session) -> None:
    _user(db)
    assert automation.run_guard(db, NOW, lambda: pytest.fail("asked"), Fakes()) is jobs.SKIPPED


def test_bitcoin_close_to_its_average_is_told_once_a_week(db: Session) -> None:
    u = _user(db)
    c = scan(db, 1, {"SOL": {}})
    for gap, sent in ((5.0, 0), (1.2, 1), (0.8, 1)):
        c.market = {**(c.market or {}), "btc_trend": {"state": "above", "gap_pct": gap}}
        automation._near_trend(db, u, c, Fakes())
        assert len(_sent(db, "risk")) == sent
    assert "1,2%" in _sent(db, "risk")[0].title


def test_three_losses_in_a_row_are_said_before_the_next_purchase(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    c = scan(db, 0, {"SOL": {}})
    now = utcnow()
    for i, s in enumerate(("AAA", "BBB", "CCC")):
        for kind, price, ago in (("buy", "100", 20 - i), ("sell", "80", 3 - i)):
            db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol=s, coingecko_id=s.lower(), executed_at=now - timedelta(days=ago, hours=1),
                                        data={"quantity": "1", "price_eur": price, "fee_eur": "0"}))  # fmt: skip
    db.commit()
    assert c.id and any("στη σειρά" in p["text"] for p in precheck.check(db, u, "sol", Decimal("50"), now)["points"])


def test_the_page_and_the_digest_show_the_same_stop(owner_client: TestClient, db: Session) -> None:
    u = db.scalar(select(User))
    scan(db, 0, {"SOL": {"price_eur": 97.0}})
    real(db, u, "buy", 5, "1", "100", "sol", "SOL")
    s = guard.Stop("sol", "SOL", _since(u), 100.0, 90.0, "atr", 96.0, None, None, utcnow())
    guard._kept[(u.id, "sol")] = s
    page = owner_client.get("/api/portfolio/guard").json()["coins"][0]
    card = digest.build(db, u)["coins"][0]
    assert page["stop_eur"] == card["stop_eur"] == 96.0 and page["state"] == "near" and not card["stop_broken"]


# ---------------------------------------------------------------- virtual money by itself


def _rising(pair: str, t: datetime) -> float:
    return 1000 + (t - T0).total_seconds() / 86400 if pair == "BTCUSDT" else 1.0 if pair == "EURUSDT" else 100.0


def _pilot(db: Session, on: bool = True) -> tuple[User, FakePrices]:
    seed_venues(db)
    u = _user(db)
    _asset(db)
    src = FakePrices({"SOLUSDT": 100.0, "EURUSDT": 1.0, "BTCUSDT": 1000.0}, _rising)
    paper.open_account(db, u, Decimal(1000), src)
    if on:
        autopaper.switch(db, u, True, T0 - timedelta(hours=1))
    return u, src


def _run(db: Session, src: FakePrices, now: datetime) -> object:
    return automation.run_autopaper(db, now, lambda: (src, lambda: None), Fakes())


def test_the_pilot_is_off_until_it_is_turned_on(db: Session) -> None:
    _, src = _pilot(db, on=False)
    _signal(db)
    assert _run(db, src, T0 + timedelta(minutes=5)) is jobs.SKIPPED
    assert db.scalars(select(PaperTrade)).all() == []


def test_a_new_signal_becomes_one_virtual_position_with_a_stop(db: Session) -> None:
    u, src = _pilot(db)
    s = _signal(db)
    assert _run(db, src, T0 + timedelta(minutes=5)) == 1
    assert _run(db, src, T0 + timedelta(minutes=10)) == 0
    t = db.scalars(select(PaperTrade)).one()
    assert t.signal_id == s.id and t.kind == "buy"
    state = paper.summary(db, u, src, record_snapshot=False)
    assert state is not None and state["positions"][0]["follow_rule"] and state["positions"][0]["stop_eur"]
    assert Decimal(state["positions"][0]["loss_at_stop_eur"]) <= Decimal("10.5")  # 1 % of 1000 €
    assert db.scalars(select(PortfolioTransaction)).all() == []  # the real portfolio is another world
    assert autopaper.state(paper.active_account(db, u))["last"]["bought"] == ["SOL"]
    assert t.reason == "auto" and journal.pending(db, u) == []  # nobody is asked why the pilot bought


def test_signals_from_before_the_switch_are_not_bought(db: Session) -> None:
    u, src = _pilot(db, on=False)
    _signal(db)
    autopaper.switch(db, u, True, T0 + timedelta(minutes=30))
    assert _run(db, src, T0 + timedelta(minutes=35)) == 0


def test_the_switch_on_the_page(owner_client: TestClient, db: Session) -> None:
    src = FakePrices({"SOLUSDT": 100.0, "EURUSDT": 1.0, "BTCUSDT": 1000.0})
    owner_client.app.dependency_overrides[get_view_factory] = lambda: lambda: (src, lambda: None)
    r = owner_client.post("/api/learning/paper/auto", json={"on": True})
    assert r.status_code == 400  # no account yet
    paper.open_account(db, db.scalar(select(User)), Decimal(1000), src)
    assert owner_client.post("/api/learning/paper/auto", json={"on": True}).json()["auto"]["on"] is True
    assert owner_client.post("/api/learning/paper/auto", json={"on": False}).json()["auto"]["on"] is False


def test_the_pilot_knows_nothing_of_real_money() -> None:
    import inspect

    source = inspect.getsource(autopaper)
    assert "PortfolioTransaction" not in source and "portfolio.record" not in source


def _says(db: Session, u: User, question: str) -> AgentMessage:
    return agent.chat(db, u, question)[1]


def test_what_was_done_on_one_day_comes_from_the_owners_own_records(db: Session) -> None:
    u = _bought(db)
    t = db.scalars(select(PortfolioTransaction)).one()
    assert "καμία κίνησή σου" in (_says(db, u, "τι έκανα χθες;").secret or "")
    t.executed_at = utcnow() - DAY
    db.commit()
    for question in ("τι έκανα χθες;", "τι αγόρασα εχθές"):
        row = _says(db, u, question)
        assert "αγορά SOL 100,00 €" in row.secret and row.private and row.content == ""  # stays here, encrypted
    assert "καμία κίνησή σου" in (_says(db, u, "ti ekana simera").secret or "")


@pytest.mark.parametrize("question", ["τι άλλαξε από χθες;", "τι να κάνω σήμερα;", "τι έκανε το SOL χθες;", "τι σήματα έβγαλες χθες;"])
def test_the_market_of_yesterday_is_another_question(question: str) -> None:
    assert nlu.understand(question, [], [nlu.Coin("SOL", "Solana", 3)]).intents[0] != "did"


def test_the_assistant_does_not_say_if_about_a_stop_that_broke(db: Session) -> None:
    seed_venues(db)
    u = _bought(db)
    _price(db, 60.0)
    _kept(u, broken_at=now() - 3 * DAY)
    assert "Αν τα πουλούσες όλα τώρα" in (_says(db, u, "πού είναι τα stop μου;").secret or "")
