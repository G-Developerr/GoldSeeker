# ruff: noqa: E501
"""Regression tests for the 0.10 money review: limits that did not always hold, races, paper stops."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import Base, configure_engine, session_factory, utcnow
from app.core.timeutil import athens_local, month_key, month_start_utc
from app.models import (
    AssetAssessment,
    PortfolioSnapshot,
    PortfolioTransaction,
    ResearchCycle,
    User,
    Venue,
)
from app.providers.binance import Candle
from app.services import opportunity_fund as fund
from app.services import paper, portfolio, risk, scenarios, sizing, spend_guard, today, validator
from app.services import venues as venue_svc
from app.services.venues import seed_venues
from tests.test_phase4 import _buy, _calm, _ctx, _profile, _user
from tests.test_phase6 import FakePrices, _asset


def _quote(db: Session, cid: str, price: float, age_h: float = 0) -> None:
    c = ResearchCycle(trigger="manual", status="completed", engine_version="t")
    db.add(c)
    db.flush()
    db.add(AssetAssessment(cycle_id=c.id, coingecko_id=cid, symbol=cid.upper(), name=cid, stage="analysed", reasons=[],
                           price_eur=price, price_retrieved_at=utcnow() - timedelta(hours=age_h)))
    db.commit()


def _tx(kind: str, cash: str, at: datetime, from_fund: bool = False) -> portfolio.Tx:
    return portfolio.Tx(1, kind, "AAA", "aaa", None, at, D("1"), D(cash), D("0"), None, from_fund)


def _size(db: Session, u: User, sym: str = "AAA", entry: float = 100, stop: float = 90) -> dict[str, Any]:
    return sizing.size(db, _ctx(db, u), symbol=sym, coingecko_id=sym.lower(), entry_eur=entry, stop_eur=stop)


# ---------------------------------------------------------------- opportunity fund


def test_a_full_fund_does_not_refill_itself(db: Session) -> None:
    u = _user(db)
    now = utcnow()
    _profile(db, u, approved_at=now - timedelta(days=400))
    full = fund.state(db, u, [], D("300"), True)
    assert full["balance_eur"] == "900.00"
    spent = [_tx("buy", "900", now, from_fund=True)]
    assert fund.state(db, u, spent, D("300"), True)["balance_eur"] == "0.00"  # it was 900 again before
    # used last month: only what was left unused since then comes back
    last = month_start_utc(month_key(now)) - timedelta(days=5)
    st = fund.state(db, u, [_tx("buy", "900", last, from_fund=True)], D("300"), True)
    assert st["balance_eur"] == "300.00"


# ---------------------------------------------------------------- exposure


def test_exposure_counts_the_recorded_holdings(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)  # 5000 liquid, 30% maximum -> room for 2142.85
    _quote(db, "aaa", 100)
    _buy(db, u, "AAA", "21", "100", days_ago=60)
    ctx = _ctx(db, u)
    assert ctx.summary is not None
    assert ctx.summary.exposure_headroom_eur == D("42.85") and float(ctx.summary.crypto_exposure_pct) == 29.58
    exposure = next(c for c in risk.overview(db, u)["checks"] if c["code"] == "exposure")
    assert exposure["state"] == "warn"
    assert D(next(x for x in _size(db, u, "BBB")["limits"] if x["code"] == "exposure")["max_eur"]) == D("42.85")


def test_a_full_exposure_on_an_empty_portfolio_says_where_it_comes_from(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u, crypto="5000")
    assert next(c for c in risk.overview(db, u)["checks"] if c["code"] == "exposure")["state"] == "blocked"  # it still holds
    steps = [s for s in today.standing(db, u, utcnow()) if "κρυπτό" in s["text"]]
    assert [(s["link"], s["level"]) for s in steps] == [("/finance", "todo")] and "50% των χρημάτων σου, με όριο 30%" in steps[0]["text"]
    assert not any("Έφτασες" in s["text"] for s in steps)


def test_exposure_already_full_is_not_called_paper_only(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    ctx = _ctx(db, u)
    assert ctx.summary is not None
    ctx.summary = ctx.summary.model_copy(update={"crypto_monthly_cap": D("0"), "crypto_cap_reason": "max_crypto_exposure", "real_money_allowed": False})
    out = sizing.size(db, ctx, symbol="AAA", coingecko_id="aaa", entry_eur=100, stop_eur=90)
    assert out["blockers"] == ["exposure_full"] and out["amount_eur"] == "0.00"


# ---------------------------------------------------------------- drawdown


def _snap(db: Session, u: User, days_ago: int, **data: str) -> None:
    db.add(PortfolioSnapshot(user_id=u.id, day=athens_local(utcnow()).date() - timedelta(days=days_ago), data=data))
    db.commit()


def test_new_money_neither_hides_nor_creates_a_loss(db: Session) -> None:
    u = _user(db)
    first = portfolio.Replay(invested=D("100"), put_in=D("100"))
    assert portfolio.drawdown(db, u, D("88"), first, record=True)["pct"] == 12.0
    more = portfolio.Replay(invested=D("1000"), put_in=D("1000"))  # 900 added: worth 988
    assert portfolio.drawdown(db, u, D("988"), more, record=True)["pct"] == 12.0  # it was 1.2 before
    # and the other way round: a gain of 50% followed by a deposit is not a fall
    db.query(PortfolioSnapshot).delete()
    db.commit()
    assert portfolio.drawdown(db, u, D("150"), first, record=True)["pct"] == 0.0
    assert portfolio.drawdown(db, u, D("1050"), more, record=True)["pct"] == 0.0  # it was a false freeze


def test_selling_everything_and_starting_again_keeps_the_fall(db: Session) -> None:
    u = _user(db)
    portfolio.drawdown(db, u, D("80"), portfolio.Replay(invested=D("100"), put_in=D("100")), record=True)
    sold = portfolio.Replay(invested=D("100"), put_in=D("100"), received=D("80"))
    assert portfolio.drawdown(db, u, D("0"), sold, record=True)["pct"] == 20.0
    again = portfolio.Replay(invested=D("200"), put_in=D("200"), received=D("80"))
    assert portfolio.drawdown(db, u, D("100"), again, record=True)["pct"] == 20.0


def test_the_best_point_of_the_day_is_remembered(db: Session) -> None:
    u = _user(db)
    rp = portfolio.Replay(invested=D("100"), put_in=D("100"))
    portfolio.drawdown(db, u, D("130"), rp, record=True)
    portfolio.drawdown(db, u, D("104"), rp, record=True)
    assert portfolio.drawdown(db, u, D("104"), rp, record=True)["pct"] == 20.0


def test_readings_of_older_versions_are_rebased(db: Session) -> None:
    u = _user(db)
    _snap(db, u, 2, index="0.88", value="88", invested="100", received="0")
    _snap(db, u, 1, index="0.988", value="988", invested="1000", received="0")  # 900 added, no gain
    dd = portfolio.drawdown(db, u, D("988"), portfolio.Replay(invested=D("1000"), put_in=D("1000")), record=False)
    assert dd["pct"] == 12.0


def test_a_mistyped_buy_leaves_no_trace_in_the_drawdown(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _quote(db, "aaa", 100)
    _buy(db, u, "AAA", "1", "100", days_ago=5)
    assert portfolio.summary(db, u)["drawdown"]["pct"] == 0.0
    wrong = _buy(db, u, "AAA", "100", "1", days_ago=0)  # quantity and price swapped: a "gain" of 9900
    assert portfolio.summary(db, u)["drawdown"]["peak_index"] > 10
    portfolio.delete_transaction(db, u, wrong.id)
    dd = portfolio.summary(db, u)["drawdown"]
    assert dd["pct"] == 0.0 and dd["peak_index"] == 1.0  # it was a permanent freeze


def test_a_buy_does_not_dilute_a_fall_nobody_had_looked_at(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _quote(db, "aaa", 100)
    _buy(db, u, "AAA", "1", "100", days_ago=5)
    portfolio.summary(db, u)
    _quote(db, "aaa", 80)
    _buy(db, u, "AAA", "10", "80", days_ago=0)  # no screen was opened between the fall and the buy
    assert portfolio.summary(db, u)["drawdown"]["pct"] == 20.0


def test_an_old_price_makes_the_drawdown_unknown(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _quote(db, "aaa", 100, age_h=30)
    _buy(db, u, "AAA", "0.1", "100", days_ago=5)
    s = portfolio.summary(db, u)
    assert s["totals"]["value_eur"] == "10.00" and s["drawdown"]["known"] is False
    assert db.scalars(select(PortfolioSnapshot)).all() == []
    assert "drawdown_unknown" in _size(db, u, "BBB")["blockers"]


# ---------------------------------------------------------------- sizing, fees


def test_risk_counts_what_is_already_held(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _quote(db, "aaa", 100)
    _calm(db, "aaa", "bbb")
    first = _size(db, u)
    assert D(first["amount_eur"]) > 40
    qty = str(D(first["amount_eur"]) / 100)
    _buy(db, u, "AAA", qty, "100", days_ago=0)
    again = _size(db, u)  # same coin, same stop: the risk is taken already
    assert D(again["held_loss_at_stop_eur"]) > 4 and D(again["amount_eur"]) < 2
    assert D(_size(db, u, "BBB")["amount_eur"]) > 40  # another coin still has its own limit


def test_cheapest_venue_looks_at_minimum_fee_and_unknown_spread(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    for v in db.scalars(select(Venue)):
        v.enabled = v.key in ("revolut_x", "kraken", "binance")
    rx, kr, bi = (db.scalar(select(Venue).where(Venue.key == k)) for k in ("revolut_x", "kraken", "binance"))
    assert rx and kr and bi
    rx.maker_fee_pct, rx.min_fee_eur, rx.spread_estimate_pct = D("0"), D("1"), D("0")  # 2 € per round trip
    kr.maker_fee_pct, kr.min_fee_eur, kr.spread_estimate_pct = D("0.25"), None, D("0.1")
    bi.maker_fee_pct, bi.min_fee_eur, bi.spread_estimate_pct = D("0.1"), None, None  # spread unknown
    db.commit()
    venue_svc.set_mode(db, "cheapest_enabled", u.id)
    ctx = _ctx(db, u)
    assert sizing.choose_venue(db, ctx, "AAA", D("50"))[0] is kr
    assert sizing.choose_venue(db, ctx, "AAA", D("5000"))[0] is rx


def test_reward_risk_uses_the_real_cost_of_a_small_order(db: Session) -> None:
    a = AssetAssessment(symbol="AAA", status="POTENTIAL OPPORTUNITY", price_eur=100.0, price_retrieved_at=utcnow(), reasons=[],
                        technical={"invalidation_eur": 95.0, "resistance_eur": 115.0})
    size = {"round_trip_fee_pct": "0.1", "effective_fee_pct": None, "blockers": [], "blockers_el": [], "amount_eur": "20"}
    cheap = validator.validate(a, size)["reward_risk"]
    dear = validator.validate(a, {**size, "effective_fee_pct": "10"})["reward_risk"]
    assert cheap == 2.92 and dear < 0.4


def test_scenarios_break_even_and_no_loss_beyond_the_amount() -> None:
    v = Venue(key="x", name="X", fee_model="flat", flat_fee_pct=D("2"), min_fee_eur=D("1"), supports_limit_orders=True)
    r = scenarios.simulate(v, D("100"))
    at = scenarios.simulate(v, D("100"), moves=[r["breakeven_move_pct"]])["rows"][0]
    below = scenarios.simulate(v, D("100"), moves=[r["breakeven_move_pct"] - 0.05])["rows"][0]
    assert D(at["net_eur"]) >= 0 > D(below["net_eur"])
    wiped = scenarios.simulate(v, D("1.50"), moves=[-150, -99])["rows"]
    assert all(D(x["exit_value_eur"]) >= 0 and D(x["net_eur"]) >= D("-1.50") for x in wiped)


def test_spend_months_follow_athens() -> None:
    # 23:30 UTC on 31 July is already 1 August in Athens
    assert spend_guard.month_start(datetime(2026, 7, 31, 23, 30, tzinfo=UTC)) == datetime(2026, 7, 31, 21, tzinfo=UTC)
    assert spend_guard.month_start(datetime(2026, 7, 31, 20, 0, tzinfo=UTC)) == datetime(2026, 6, 30, 21, tzinfo=UTC)


# ---------------------------------------------------------------- records


def test_a_sell_in_the_same_minute_as_its_buy(db: Session) -> None:
    u = _user(db)
    at = utcnow() - timedelta(hours=1)
    common = {"symbol": "AAA", "quantity": D("1"), "price_eur": D("10"), "fee_eur": D("0"), "executed_at": at, "coingecko_id": "aaa"}
    portfolio.add_transaction(db, u, kind="buy", **common)
    portfolio.add_transaction(db, u, kind="sell", **common)
    assert len(portfolio.transactions(db, u)) == 2


def test_two_coins_with_the_same_symbol_do_not_mix(db: Session) -> None:
    u = _user(db)
    _buy(db, u, "AAA", "1", "10")
    with pytest.raises(portfolio.PortfolioError, match="ίδια θέση"):
        portfolio.add_transaction(db, u, kind="buy", symbol="AAA", quantity=D("1"), price_eur=D("10"), fee_eur=D("0"),
                                  executed_at=utcnow(), coingecko_id="another-aaa")


def test_unit_prices_keep_their_digits() -> None:
    assert portfolio.unit_price(D("0.0000123456789")) == "0.0000123457"
    assert portfolio.unit_price(D("54321.123456")) == "54321.1235"
    assert portfolio.unit_price(None) is None


def _at_once(url: str, work: Callable[[Session, int], None], n: int = 4) -> list[str]:
    """Run `work` in n threads with their own sessions, all starting together. Returns the errors."""
    gate, errors = threading.Barrier(n), []

    def run(i: int) -> None:
        with session_factory()() as s:
            gate.wait()
            try:
                work(s, i)
            except Exception as e:  # noqa: BLE001 - the test looks at what failed
                errors.append(f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


@pytest.fixture
def file_db(tmp_path: Path) -> str:
    """Threads need real connections, not the shared in-memory one."""
    url = f"sqlite:///{tmp_path / 'race.db'}"
    Base.metadata.create_all(configure_engine(url))
    return url


def test_a_double_click_sells_once(file_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with session_factory()() as db:
        seed_venues(db)
        uid = _user(db).id
        _buy(db, db.get(User, uid), "AAA", "1", "10")
    real = portfolio.transactions

    def slow(*a: Any) -> list[portfolio.Tx]:
        rows = real(*a)
        time.sleep(0.05)  # both clicks have read the records before either one writes
        return rows

    monkeypatch.setattr(portfolio, "transactions", slow)

    def sell(s: Session, _: int) -> None:
        portfolio.add_transaction(s, s.get(User, uid), kind="sell", symbol="AAA", quantity=D("1"), price_eur=D("11"),
                                  fee_eur=D("0"), executed_at=utcnow())

    errors = _at_once(file_db, sell)
    assert len(errors) == 3 and all(e.startswith("PortfolioError") for e in errors)
    with session_factory()() as db:
        assert portfolio.summary(db, db.get(User, uid))["open_positions"] == 0


def test_two_screens_at_once_record_one_reading(file_db: str) -> None:
    with session_factory()() as db:
        seed_venues(db)
        uid = _user(db).id
        _quote(db, "aaa", 100)
        _buy(db, db.get(User, uid), "AAA", "1", "100")
        src = FakePrices({"BTCUSDT": 50_000.0, "EURUSDT": 1.0})
        paper.open_account(db, db.get(User, uid), D("1000"), src)

    def look(s: Session, i: int) -> None:
        me = s.get(User, uid)
        portfolio.summary(s, me) if i % 2 else paper.summary(s, me, FakePrices({"BTCUSDT": 50_000.0, "EURUSDT": 1.0}))

    assert _at_once(file_db, look, 8) == []


def test_records_that_contradict_each_other_are_explained(owner_client: TestClient, db: Session) -> None:
    uid = db.scalar(select(User.id))
    db.add(PortfolioTransaction(user_id=uid, kind="sell", symbol="AAA", executed_at=utcnow(),
                                data={"quantity": "1", "price_eur": "1", "fee_eur": "0"}))
    db.commit()
    r = owner_client.get("/api/portfolio")
    assert r.status_code == 409 and "ξεπερνά" in r.json()["detail"]
    assert len(owner_client.get("/api/portfolio/transactions").json()) == 1  # still there to be removed


def test_odd_numbers_get_an_answer_not_a_crash(owner_client: TestClient) -> None:
    body = {"max_loss_eur": 1e9, "entry": 1e9, "stop": "999999999.9999999999999999", "round_trip_fee_pct": 0}
    assert owner_client.post("/api/finance/position-size", json=body).status_code in (200, 422)
    assert owner_client.post("/api/finance/position-size", json={**body, "entry": 1e40}).status_code == 422
    assert owner_client.patch("/api/venues/kraken", json={"supports_limit_orders": None}).status_code == 400


# ---------------------------------------------------------------- paper stops

HOUR = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


class Tape(FakePrices):
    """Hourly candles written out by hand: {hour offset: (open, high, low, close)}, else flat at 100."""

    def __init__(self, live: float, bars: dict[int, tuple[float, float, float, float]] | None = None, online: bool = True) -> None:
        super().__init__({"SOLEUR": live, "ADAEUR": 10.0, "BTCUSDT": 50_000.0, "EURUSDT": 1.0})
        self.bars, self.online = bars or {}, online

    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
        if interval != "1h" or not self.online:
            return []
        out = []
        for h in range(24 * 40):
            at = HOUR + timedelta(hours=h)
            if start <= at < end:
                out.append(Candle(at, *self.bars.get(h, (100.0, 100.0, 100.0, 100.0)), 1.0, 1.0))
        return out


def _position(db: Session, monkeypatch: pytest.MonkeyPatch, minute: int = 20, **levels: Any) -> tuple[User, Any]:
    u = _user(db)
    seed_venues(db)
    _asset(db, pair="SOLEUR")
    monkeypatch.setattr(paper, "utcnow", lambda: HOUR + timedelta(minutes=minute))
    paper.open_account(db, u, D("1000"), Tape(100))
    paper.buy(db, u, Tape(100), coingecko_id="solana", amount_eur=D("200"), **levels)
    return u, paper.active_account(db, u)


def _check(db: Session, acc: Any, src: Tape, hours: float) -> list[str]:
    return [t.reason for t in paper.check_levels(db, acc, src, HOUR + timedelta(hours=hours))]


def test_a_stop_set_later_does_not_close_in_the_past(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u, acc = _position(db, monkeypatch)
    dip = {2: (100.0, 100.0, 80.0, 100.0)}
    monkeypatch.setattr(paper, "utcnow", lambda: HOUR + timedelta(hours=5, minutes=10))
    paper.set_levels(db, u, Tape(100), "SOL", D("90"), None)
    assert _check(db, acc, Tape(100, dip), 9) == []
    assert _check(db, acc, Tape(100, {**dip, 10: (100.0, 100.0, 80.0, 100.0)}), 11.5) == ["stop"]


def test_a_dip_later_in_the_checked_hour_is_found(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _, acc = _position(db, monkeypatch, stop_eur=D("90"))
    assert _check(db, acc, Tape(100), 3.2) == []  # hour 3 is still running, no dip yet
    assert _check(db, acc, Tape(100, {3: (100.0, 100.0, 85.0, 100.0)}), 5) == ["stop"]


def test_hours_without_data_are_checked_again(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _, acc = _position(db, monkeypatch, stop_eur=D("90"))
    dip = {4: (100.0, 100.0, 85.0, 100.0)}
    assert _check(db, acc, Tape(100, dip, online=False), 6) == []
    closed = paper.check_levels(db, acc, Tape(100, dip), HOUR + timedelta(hours=8))
    assert [t.reason for t in closed] == ["stop"] and closed[0].executed_at == HOUR + timedelta(hours=4)


def test_a_long_time_closed_still_finds_the_stop(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _, acc = _position(db, monkeypatch, stop_eur=D("90"))
    assert _check(db, acc, Tape(100, {30: (100.0, 100.0, 85.0, 100.0)}), 24 * 20) == ["stop"]


def test_buying_more_keeps_the_level_that_was_not_given(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u, acc = _position(db, monkeypatch, stop_eur=D("90"))
    paper.buy(db, u, Tape(100), coingecko_id="solana", amount_eur=D("50"), target_eur=D("130"))
    lv = paper.active_account(db, u).data["stops"]["SOL"]
    assert lv["stop_eur"] == "90" and lv["target_eur"] == "130"  # the stop disappeared before


def test_an_automatic_stop_does_not_sell_twice(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u, acc = _position(db, monkeypatch, stop_eur=D("90"))

    class SoldMeanwhile(Tape):
        def candles(self, *a: Any) -> list[Any]:
            if paper.active_account(db, u).data["stops"]:
                paper.sell(db, u, Tape(95), symbol="SOL")  # the owner sells while the prices are loading
            return super().candles(*a)

    assert _check(db, acc, SoldMeanwhile(85, {2: (100.0, 100.0, 85.0, 85.0)}), 3) == []
    s = paper.summary(db, u, Tape(85))
    assert s is not None and s["positions"] == [] and s["closed_trades"] == 1


def test_loss_at_stop_includes_the_sell_fee(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _user(db)
    seed_venues(db)
    _asset(db, pair="SOLEUR")
    rx = db.scalar(select(Venue).where(Venue.key == "revolut_x"))
    assert rx is not None
    rx.taker_fee_pct, rx.spread_estimate_pct = D("1"), D("0")
    db.commit()
    paper.open_account(db, u, D("1000"), Tape(100))
    paper.buy(db, u, Tape(100), coingecko_id="solana", amount_eur=D("200"), stop_eur=D("90"))
    pos = paper.summary(db, u, Tape(100))["positions"][0]  # type: ignore[index]
    assert D(pos["loss_at_stop_eur"]) == D("23.80")  # 20 fall + 2 buy fee + 1.80 sell fee


def test_greek_amounts_are_written_the_same_everywhere() -> None:
    from app.core.format import eur
    from app.services import agent_skills

    for write in (eur, agent_skills.eur):
        assert write(1367.87) == "1.367,87 €"
        assert write(41834.5) == "41.834,50 €"
        assert write(0.00000334) == "0,00000334 €"
        assert write(0.5) == "0,50 €"
        assert write(0) == "0,00 €"
        assert write(-0.27) == "-0,27 €"
