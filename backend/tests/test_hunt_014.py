# ruff: noqa: E501
"""0.14 bug hunt: protection limits that did not hold, lost records, lost messages."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_local
from app.models import (
    DecisionEntry,
    Notification,
    PaperTrade,
    PortfolioSnapshot,
    PortfolioTransaction,
    ResearchCycle,
    SignalOutcome,
    SpendLedgerEntry,
    User,
)
from app.providers.base import ProviderError
from app.services import (
    automation,
    backups,
    benchmark,
    journal,
    notifications,
    outcomes,
    portfolio,
    sizing,
    spend_guard,
    watchlist,
    weekly,
)
from app.services.venues import seed_venues
from tests import test_journal as tj
from tests.test_benchmark import NOW, account, free_venue, market
from tests.test_benchmark import lately as real
from tests.test_money_fixes import HOUR, Tape, _check, _position, _quote
from tests.test_phase4 import _buy, _profile
from tests.test_phase5 import NOON, Fakes, _enable
from tests.test_phase6 import _asset, _signal, _user, fake_source

END = datetime(2026, 12, 20, 17, 0, tzinfo=UTC)
DAY = timedelta(days=1)

# ---------------------------------------------------------------- the drawdown freeze


def _fallen(db: Session) -> User:
    """5 AAA for 500 euro, worth 1.000 a month ago and 750 now: a fall of 25 %."""
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _quote(db, "aaa", 200)
    _buy(db, u, "AAA", "5", "100", days_ago=60)
    db.add(PortfolioSnapshot(user_id=u.id, day=athens_local(utcnow()).date() - timedelta(days=30),
                             data={"unit": "2", "high": "2", "value": "1000", "invested": "500", "received": "0"}))
    db.commit()
    _quote(db, "aaa", 150)
    _quote(db, "bbb", 1)
    return u


def _fall(db: Session, u: User) -> float:
    return portfolio.summary(db, u)["drawdown"]["pct"]


def _frozen(db: Session, u: User) -> bool:
    return "drawdown_freeze" in sizing.size(db, sizing.build_context(db, u), symbol="CCC", coingecko_id="ccc", entry_eur=100, stop_eur=90)["blockers"]


def test_a_forgotten_small_buy_does_not_lift_the_freeze(db: Session) -> None:
    u = _fallen(db)
    assert _fall(db, u) == 25.0 and _frozen(db, u)
    small = _buy(db, u, "BBB", "1", "1", days_ago=45)
    assert 24.5 < _fall(db, u) <= 25.0 and _frozen(db, u)
    portfolio.delete_transaction(db, u, small.id)
    assert 24.5 < _fall(db, u) <= 25.1 and _frozen(db, u)
    assert 24.5 < _fall(db, u) <= 25.1  # and it stays


def test_correcting_the_only_buy_keeps_the_fall(db: Session) -> None:
    u = _fallen(db)
    portfolio.delete_transaction(db, u, db.scalars(select(PortfolioTransaction)).one().id)
    assert _fall(db, u) == 0.0  # nothing is held
    _buy(db, u, "AAA", "5", "100", days_ago=60)
    assert round(_fall(db, u)) == 25 and _frozen(db, u)


def test_a_large_forgotten_buy_weighs_what_it_is_worth(db: Session) -> None:
    u = _fallen(db)
    _buy(db, u, "BBB", "9000", "1", days_ago=45)  # 9.000 euro that never lost anything
    assert 2 < _fall(db, u) < 3 and not _frozen(db, u)  # 250 of 10.000


def test_a_forgotten_loss_is_counted(db: Session) -> None:
    u = _fallen(db)
    _buy(db, u, "BBB", "10", "50", days_ago=45)  # 500 euro, worth 10 now
    assert _fall(db, u) > 45


def test_deleting_a_buy_with_a_wrong_price_removes_its_loss(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _quote(db, "aaa", 100)
    _buy(db, u, "AAA", "1", "100", days_ago=5)
    wrong = _buy(db, u, "AAA", "1", "10000", days_ago=3)
    assert _fall(db, u) > 90
    portfolio.delete_transaction(db, u, wrong.id)
    assert _fall(db, u) == 0.0


def test_dust_after_a_sale_is_not_a_position(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    for s in "abcde":
        _quote(db, s * 3, 10)
        _buy(db, u, s.upper() * 3, "1", "10", days_ago=9)
        portfolio.add_transaction(db, u, kind="sell", symbol=s.upper() * 3, coingecko_id=s * 3, venue_key=None, executed_at=utcnow() - DAY,
                                  quantity=D("0.99999999"), price_eur=D("10"), fee_eur=D("0"))
    s = portfolio.summary(db, u)
    assert s["open_positions"] == 0 and s["holdings"] == [] and s["drawdown"]["known"]
    assert len(portfolio.transactions(db, u)) == 10


# ---------------------------------------------------------------- rule #1


def test_a_restore_forgets_neither_the_spending_nor_the_no(db: Session) -> None:
    u = _user(db)
    spend_guard.set_budget(db, "anthropic", D("10"), u.id)
    blob = backups.file_path(db, backups.create(db).file_name).read_bytes()
    spend_guard.record_spend(db, "anthropic", D("9.90"), "x")
    run = backups.restore(db, blob)
    db.expire_all()
    assert spend_guard.remaining(db, "anthropic") == D("0.10") and run.detail["budgets_revoked"] == 0  # still allowed today
    assert db.scalars(select(SpendLedgerEntry)).one().amount_eur == D("9.90")
    spend_guard.revoke_budget(db, "anthropic", db.scalars(select(User)).one().id)
    run = backups.restore(db, blob)
    db.expire_all()
    assert run.detail["budgets_revoked"] == 1 and spend_guard.remaining(db, "anthropic") == 0
    with pytest.raises(spend_guard.SpendNotApproved):
        spend_guard.authorize_spend(db, "anthropic", D("0.01"))
    assert spend_guard.spent_this_month(db, "anthropic") == D("9.90")


# ---------------------------------------------------------------- paper stops, comparison


def test_a_stop_set_before_the_network_went_away_is_still_found(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    class Off(Tape):
        def price(self, pair: str) -> float | None:
            return None

        def candles(self, *a: Any) -> list[Any]:
            return []

    _, acc = _position(db, monkeypatch, minute=50, stop_eur=D("90"))
    acc.checked_at = HOUR
    for t in db.scalars(select(PaperTrade)):
        t.pair = "SOLUSDT"
    db.commit()
    _check(db, acc, Off(100), 5)
    assert _check(db, acc, Tape(100, {2: (100.0, 100.0, 80.0, 100.0)}), 6) == ["stop"]


def test_a_tiny_amount_does_not_spoil_the_comparison(db: Session) -> None:
    u = _user(db)
    seed_venues(db)
    _asset(db)
    real(db, u, "buy", 60, "1", "100")
    real(db, u, "sell", 40, "1", "120")
    real(db, u, "buy", 30, "1", "120.01")  # one new cent, less than its own fee
    r = benchmark.portfolio_comparison(db, u, market({"SOLUSDT": 100.0, "BTCUSDT": 100.0, "ETHUSDT": 100.0}), NOW)
    assert r is not None and r["known"]


def test_the_last_euro_of_the_plan_stays_in_cash(db: Session) -> None:
    u = _user(db)
    seed_venues(db)
    v = portfolio.active_venue(db)
    assert v is not None
    v.fee_model, v.flat_fee_pct, v.min_fee_eur, v.spread_estimate_pct = "flat", D("0.99"), D("0.99"), D("0")
    db.commit()
    account(db, u, 400, start="1001")
    r = benchmark.paper_comparison(db, u, market({"BTCUSDT": 100.0, "ETHUSDT": 100.0}), NOW)
    assert r["known"] and D(r["simple"]["cash_eur"]) == D("1.00")


# ---------------------------------------------------------------- weekly review


def test_a_signal_that_closed_just_before_the_review_is_in_the_next_one(db: Session) -> None:
    _user(db)
    free_venue(db)
    _signal(db, at=END - timedelta(days=7, minutes=30))
    src = fake_source(lambda p, t: 100.0)
    outcomes.evaluate_due(db, src, END)
    assert weekly._results(db, END - 7 * DAY, END)[0] == {}
    outcomes.evaluate_due(db, src, END + timedelta(hours=1))
    assert db.scalars(select(SignalOutcome).where(SignalOutcome.horizon_days == 7)).one()
    assert weekly._results(db, END, END + 7 * DAY)[0]["7"]["n"] == 1


@pytest.mark.parametrize(("first", "second"), [(datetime(2026, 10, 18, 18, tzinfo=UTC), datetime(2026, 10, 25, 18, tzinfo=UTC)),
                                               (datetime(2026, 3, 22, 18, tzinfo=UTC), datetime(2026, 3, 29, 18, tzinfo=UTC))])
def test_reviews_touch_when_the_clocks_change(db: Session, first: datetime, second: datetime) -> None:
    u = _user(db)
    free_venue(db)
    src = market({"BTCUSDT": 100.0, "ETHUSDT": 100.0})
    a = weekly.write(db, u, src, *weekly.last_due(db, first), first)
    b = weekly.write(db, u, src, *weekly.last_due(db, second), second)
    assert b.data["start"] == a.data["end"]
    weekly.set_review_hour(db, 21)
    third = second + 7 * DAY + timedelta(hours=3)
    c = weekly.write(db, u, src, *weekly.last_due(db, third), third)
    assert c.data["start"] == b.data["end"]


# ---------------------------------------------------------------- journal


def test_a_corrected_trade_keeps_its_thought_and_counts_once(db: Session) -> None:
    u = _user(db)
    r = tj.write(db, u, 1)
    t = db.get(PortfolioTransaction, r.tx_id)
    assert t is not None
    at = t.executed_at
    portfolio.delete_transaction(db, u, t.id)
    db.expire_all()
    assert journal.out(r, tj.NOW)["not_counted"] == "Η κίνηση διαγράφηκε από τα αρχεία σου."
    new = portfolio.add_transaction(db, u, kind="buy", symbol="SOL", coingecko_id="solana", venue_key=None, executed_at=at + timedelta(minutes=5),
                                    quantity=D("1.1"), price_eur=D("100"), fee_eur=D("0"))
    db.expire_all()
    assert db.get(DecisionEntry, r.id).tx_id == new.id and journal.pending(db, u, tj.NOW) == []
    assert journal.out(r, tj.NOW)["not_counted"] is None


def test_the_same_idea_twice_is_one_decision(db: Session) -> None:
    u = _user(db)
    _asset(db)
    idea: dict[str, Any] = {"source": "idea", "action": "skip", "coingecko_id": "solana", "reasons": ["trend"], "confidence": 2, "horizon_days": 7}
    journal.create(db, u, **idea, now=tj.NOW)
    with pytest.raises(journal.JournalError, match="πριν από λίγο"):
        journal.create(db, u, **idea, now=tj.NOW + timedelta(seconds=2))
    journal.create(db, u, **idea, now=tj.NOW + DAY)


def test_a_short_failure_does_not_close_a_decision(db: Session) -> None:
    u = _user(db)
    _asset(db)
    r = tj.write(db, u, 13)  # due six days ago: the computer was off
    base = tj.prices(130.0)

    def broken(pair: str, *a: Any) -> Any:
        if pair == "SOLUSDT":
            raise ProviderError("timeout")
        return base(pair, *a)

    def results() -> dict[str, Any]:
        db.expire_all()
        return db.get(DecisionEntry, r.id).data["results"]

    journal.run(db, broken, tj.NOW)
    assert results() == {}
    journal.run(db, base, tj.NOW + timedelta(hours=1))
    assert results()["7"]["status"] == "done"
    r = tj.write(db, u, 13)
    journal.run(db, broken, tj.NOW)
    journal.run(db, broken, tj.NOW + 4 * DAY)
    assert results()["7"]["reason"] == "provider_error"


def test_bitcoin_needs_no_scan_to_be_measured(db: Session) -> None:
    assert journal._pair(db, "bitcoin") == "BTCUSDT" and journal._pair(db, "unheard-of") is None


# ---------------------------------------------------------------- messages


def _btc(db: Session, state: str, hours: int) -> ResearchCycle:
    at = NOON + timedelta(hours=hours)
    c = ResearchCycle(trigger="scheduled", status="completed", engine_version="t", started_at=at, finished_at=at, market={"btc_trend": {"state": state}})
    db.add(c)
    db.commit()
    return c


def test_the_bitcoin_alert_survives_a_stop_of_the_app(db: Session) -> None:
    _user(db)
    f = Fakes()
    automation.after_cycle(db, _btc(db, "above", 0).id, f)
    _btc(db, "below", 3)  # the app stopped before it told anyone
    automation.after_cycle(db, _btc(db, "below", 6).id, f)
    automation.after_cycle(db, _btc(db, "below", 9).id, f)
    assert len(db.scalars(select(Notification).where(Notification.dedup_key == "btc_trend:below")).all()) == 1


def test_a_message_that_did_not_leave_is_sent_later(db: Session) -> None:
    u = _user(db)
    _enable(db, u)
    n = notifications.notify(db, u, "news", "n1", "HACK", "B", severity="critical", factory=Fakes(fail=True), now=NOON)
    assert n is not None and n.deliveries["telegram"] == "held" and n.delivery_error
    good = Fakes()
    assert notifications.flush_held(db, u, good, NOON + timedelta(minutes=5)) == 1
    assert good.ch["telegram"].sent[0] == ("HACK", "B") and n.deliveries["telegram"] == "sent" and n.delivery_error is None


def test_price_alerts_carry_no_amount_in_the_title(db: Session) -> None:
    u = _user(db)
    _quote(db, "btc", 104000)
    _quote(db, "pepe", 0.00001)
    for c, limit in (("btc", 104250.5), ("pepe", 0.00001234)):
        watchlist.update(db, u, watchlist.add(db, u, c).id, {"alert_below_eur": limit})
    automation.check_watchlist(db, u, Fakes())
    rows = {n.title: n.body for n in db.scalars(select(Notification))}
    assert rows and not any(ch.isdigit() for t in rows for ch in t)
    assert any("104.250,50 €" in b for b in rows.values()) and any("0,00001234 €" in b for b in rows.values())
