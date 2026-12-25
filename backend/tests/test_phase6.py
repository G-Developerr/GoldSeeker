# ruff: noqa: E501
"""Phase 6: signal outcomes (MAE/MFE, benchmarks, Brier), paper trading, walk-forward backtests."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import (
    AssetAssessment,
    BacktestRun,
    Notification,
    PaperTrade,
    ResearchCycle,
    SignalLedgerEntry,
    SignalOutcome,
    User,
)
from app.models.market import ImmutableRecordError
from app.providers.binance import Candle
from app.services import automation, backtest, history, notifications, outcomes, paper, rule
from app.services.venues import seed_venues

T0 = datetime(2026, 6, 1, 10, 20, tzinfo=UTC)
PriceFn = Callable[[str, datetime], float]


def fake_source(fn: PriceFn, missing: set[str] | None = None) -> history.CandleSource:
    """Candles from a price function: open = f(t), close = f(t + step), wicks from both ends."""

    def src(pair: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        if missing and pair in missing:
            return []
        step = history.INTERVALS[interval]
        out, t = [], history.ceil_to(start, interval)
        while t < end:
            o, c = fn(pair, t), fn(pair, t + step)
            lo, hi = min(o, c, fn(pair, t + step / 2)), max(o, c, fn(pair, t + step / 2))
            out.append(Candle(t, o, hi, lo, c, 1.0, 1.0))
            t += step
        return out

    return src


def linear(rates: dict[str, tuple[float, float]]) -> PriceFn:
    """price = a + b * hours since T0, per pair."""

    def f(pair: str, t: datetime) -> float:
        a, b = rates.get(pair, (1.0, 0.0))
        return a + b * (t - T0).total_seconds() / 3600

    return f


def _user(db: Session) -> User:
    u = User(username="owner", password_hash="x", role="owner")
    db.add(u)
    db.commit()
    return u


def _cycle(db: Session, at: datetime = T0) -> ResearchCycle:
    c = ResearchCycle(trigger="scheduled", status="completed", started_at=at, finished_at=at, heartbeat_at=at, engine_version="3.0.0", market={})
    db.add(c)
    db.flush()
    return c


def _signal(db: Session, at: datetime = T0, cg: str = "solana", sym: str = "SOL", pair: str = "SOLUSDT", price: float = 100.0,
            inv: float | None = 90.0, res: float | None = 130.0, score: int = 70, rate: float = 1.0, status: str = "POTENTIAL OPPORTUNITY") -> SignalLedgerEntry:
    c = _cycle(db, at)
    s = SignalLedgerEntry(
        cycle_id=c.id, created_at=at, symbol=sym, coingecko_id=cg, status=status, price_eur_at_publication=price,
        price_retrieved_at=at, technical_score=score, invalidation=inv, resistance=res,
        thesis={"levels_basis": f"binance:{pair}", "eur_per_quote": rate, "composite_score": score}, engine_version="3.0.0",
    )
    db.add(s)
    db.commit()
    return s


# ---------------------------------------------------------------- outcomes


def test_outcome_entry_exit_mae_mfe_and_benchmarks(db: Session) -> None:
    _signal(db)
    # SOL +1/h from 100; BTC flat; ETH -0.1/h; EURUSDT flat 1.0
    src = fake_source(linear({"SOLUSDT": (100.0, 1.0), "BTCUSDT": (50_000.0, 0.0), "ETHUSDT": (100.0, -0.1), "EURUSDT": (1.0, 0.0)}))
    now = T0 + timedelta(days=2)
    assert outcomes.evaluate_due(db, src, now) == 1  # only the 1-day horizon is due
    o = db.scalar(select(SignalOutcome))
    assert o.horizon_days == 1 and o.status == "done" and o.interval == "1h"
    # entry = open of the 11:00 candle (first after 10:20) = 100 + 40/60; exit = close of the last candle before +1 day
    start = history.ceil_to(T0, "1h")
    assert o.window_start == start
    entry = 100 + (start - T0).total_seconds() / 3600
    last_close = history.ceil_to(T0 + timedelta(days=1), "1h") - timedelta(hours=1)  # 10:00 next day
    exit_ = 100 + (last_close - T0).total_seconds() / 3600
    assert o.entry_quote == pytest.approx(entry)
    assert o.exit_quote == pytest.approx(exit_)
    assert o.return_pct == pytest.approx((exit_ / entry - 1) * 100, abs=1e-3)
    assert o.return_eur_pct == pytest.approx(o.return_pct, abs=1e-3)  # flat FX
    assert o.mae_pct == 0.0 and o.mfe_pct == pytest.approx(o.return_pct, abs=1e-3)
    assert o.btc_return_eur_pct == pytest.approx(0.0) and o.eth_return_eur_pct < 0
    assert o.stop_hit is False and o.target_hit is False and o.first_touch is None
    assert outcomes.evaluate_due(db, src, now) == 0  # written once


def test_outcome_euro_conversion_uses_eurusdt(db: Session) -> None:
    _signal(db)
    # SOL flat in USDT, but EURUSDT rises 1.00 -> 1.24 over a day: the euro got stronger, so the coin lost value in euro
    src = fake_source(linear({"SOLUSDT": (100.0, 0.0), "EURUSDT": (1.0, 0.01)}))
    outcomes.evaluate_due(db, src, T0 + timedelta(days=2))
    o = db.scalar(select(SignalOutcome))
    assert o.return_pct == pytest.approx(0.0)
    assert o.return_eur_pct is not None and o.return_eur_pct < -15


def test_outcome_stop_touched_first_and_eur_pair(db: Session) -> None:
    # EUR pair: price dips to 80 (below the 90 stop) after 3 hours, then rallies to 140 (above the 130 target)
    def f(pair: str, t: datetime) -> float:
        h = (t - T0).total_seconds() / 3600
        return 100 - 7 * h if h < 3 else min(140.0, 79 + 10 * (h - 3))

    def g(pair: str, t: datetime) -> float:
        return f(pair, t) if pair == "SOLEUR" else 1.0

    _signal(db, pair="SOLEUR")
    outcomes.evaluate_due(db, fake_source(g), T0 + timedelta(days=2))
    o = db.scalar(select(SignalOutcome))
    assert o.stop_hit is True and o.target_hit is True and o.first_touch == "stop"
    assert o.return_eur_pct == o.return_pct  # euro pair needs no conversion
    assert o.btc_return_eur_pct == pytest.approx(0.0)  # benchmarks still converted with EURUSDT
    assert o.mae_pct < -15 and o.mfe_pct > 30


def test_outcome_missing_candles_retry_then_unavailable(db: Session) -> None:
    _signal(db)
    src = fake_source(linear({}), missing={"SOLUSDT"})
    assert outcomes.evaluate_due(db, src, T0 + timedelta(days=2)) == 0  # retried later
    assert db.scalar(select(SignalOutcome)) is None
    assert outcomes.evaluate_due(db, src, T0 + timedelta(days=5)) == 1
    o = db.scalar(select(SignalOutcome))
    assert o.status == "unavailable" and o.reason == "candles_missing" and o.return_pct is None
    with pytest.raises(ImmutableRecordError):
        o.reason = "x"
        db.commit()
    db.rollback()


def test_outcome_without_pair_is_unavailable(db: Session) -> None:
    s = _signal(db)
    s2 = SignalLedgerEntry(**{k: getattr(s, k) for k in ("cycle_id", "symbol", "coingecko_id", "status", "price_eur_at_publication", "price_retrieved_at", "technical_score", "engine_version")}, created_at=T0, thesis={})
    db.add(s2)
    db.commit()
    outcomes.evaluate_due(db, fake_source(linear({"SOLUSDT": (100.0, 0.1)})), T0 + timedelta(days=2))
    rows = {o.signal_id: o for o in db.scalars(select(SignalOutcome))}
    assert rows[s2.id].status == "unavailable" and rows[s2.id].reason == "no_pair"
    assert rows[s.id].status == "done"


def test_all_horizons_use_the_right_interval(db: Session) -> None:
    _signal(db)
    src = fake_source(linear({"SOLUSDT": (100.0, 0.01), "EURUSDT": (1.0, 0.0)}))
    outcomes.evaluate_due(db, src, T0 + timedelta(days=200), limit=100)
    got = {o.horizon_days: o.interval for o in db.scalars(select(SignalOutcome))}
    assert got == {1: "1h", 7: "1h", 30: "4h", 90: "4h", 180: "1d"}


def test_episodes_and_stats(db: Session) -> None:
    a = _signal(db, at=T0)
    _signal(db, at=T0 + timedelta(hours=3))  # repeat of the same coin: not a new episode
    c = _signal(db, at=T0 + timedelta(days=8))  # 8 days later: new episode
    d = _signal(db, at=T0 + timedelta(hours=1), cg="ethereum", sym="ETH", pair="ETHUSDT", score=90)
    assert outcomes.episode_ids(list(db.scalars(select(SignalLedgerEntry)))) == {a.id, c.id, d.id}
    src = fake_source(linear({"SOLUSDT": (100.0, 0.5), "ETHUSDT": (100.0, -0.5), "BTCUSDT": (100.0, 0.0), "EURUSDT": (1.0, 0.0)}))
    outcomes.evaluate_due(db, src, T0 + timedelta(days=10), limit=100)
    st = outcomes.stats(db, "episodes")
    h1 = next(h for h in st["horizons"] if h["days"] == 1)
    assert st["signals"] == 4 and st["episodes"] == 3
    assert h1["n"] == 3 and h1["hit_rate_pct"] == pytest.approx(66.7)
    assert h1["beat_btc_pct"] == pytest.approx(66.7)
    assert h1["small_sample"] is True
    assert set(h1["by_status"]) == {"POTENTIAL OPPORTUNITY"}
    assert outcomes.stats(db, "all")["horizons"][0]["n"] == 4


def test_brier_score_and_calibration() -> None:
    b = outcomes.brier([(0.8, 1), (0.8, 0), (0.6, 1), (0.6, 1)])
    assert b["brier"] == pytest.approx(((0.2**2) + (0.8**2) + (0.4**2) * 2) / 4, abs=1e-4)
    # reference: always predicting the base rate 0.75
    assert b["reference"] == pytest.approx(0.1875, abs=1e-4)
    assert b["skill"] == pytest.approx(1 - b["brier"] / 0.1875, abs=1e-3)
    buckets = {x["range"]: x for x in b["buckets"]}
    assert buckets["80–100"]["observed_pct"] == 50.0 and buckets["60–70"]["observed_pct"] == 100.0
    assert outcomes.brier([])["brier"] is None


def test_outcomes_api(owner_client: TestClient, db: Session) -> None:
    _signal(db)
    outcomes.evaluate_due(db, fake_source(linear({"SOLUSDT": (100.0, 1.0), "EURUSDT": (1.0, 0.0)})), T0 + timedelta(days=2))
    r = owner_client.get("/api/learning/outcomes")
    assert r.status_code == 200 and r.json()["horizons"][0]["n"] == 1
    r = owner_client.get("/api/learning/signals?limit=10")
    item = r.json()["items"][0]
    assert item["symbol"] == "SOL" and item["episode"] is True and item["outcomes"]["1"]["status"] == "done"


def test_scheduler_hook_opens_no_client_when_nothing_is_due(db: Session) -> None:
    calls: list[int] = []

    def factory():  # type: ignore[no-untyped-def]
        calls.append(1)
        return fake_source(linear({})), lambda: None

    assert outcomes.run(db, factory, T0) == 0 and calls == []
    _signal(db)
    assert outcomes.run(db, factory, T0 + timedelta(days=2)) == 1 and calls == [1]


# ---------------------------------------------------------------- paper trading


class FakePrices:
    def __init__(self, prices: dict[str, float], fn: PriceFn | None = None) -> None:
        self.prices, self.fn = prices, fn

    def price(self, pair: str) -> float | None:
        return self.prices.get(pair)

    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
        return fake_source(self.fn)(pair, interval, start, end) if self.fn else []


def _asset(db: Session, cg: str = "solana", sym: str = "SOL", pair: str = "SOLUSDT") -> None:
    c = _cycle(db)
    db.add(AssetAssessment(cycle_id=c.id, coingecko_id=cg, symbol=sym, name=cg.title(), stage="candidate", reasons=[], candle_pair=pair, price_eur=100.0,
                           technical={"eur_per_quote": 1.0}))
    db.commit()


def test_paper_buy_sell_with_real_fees_and_spread(db: Session) -> None:
    u = _user(db)
    seed_venues(db)
    _asset(db)
    src = FakePrices({"SOLUSDT": 110.0, "EURUSDT": 1.1, "BTCUSDT": 55_000.0})
    with pytest.raises(paper.PaperError, match="λογαριασμό"):
        paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("100"))
    paper.open_account(db, u, D("1000"), src)
    t = paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("100"), stop_eur=D("90"), target_eur=D("130"))
    # 110 USDT / 1.1 = 100 EUR; Revolut X taker 0.09 % -> 0.09 EUR
    assert D(t.data["market_price_eur"]) == D("100")
    assert D(t.data["fee_eur"]) == D("0.09")
    assert D(t.data["quantity"]) == D("1")
    s = paper.summary(db, u, src)
    assert s["cash_eur"] == "899.91"
    pos = s["positions"][0]
    assert pos["symbol"] == "SOL" and pos["stop_eur"] == "90" and pos["target_eur"] == "130"
    assert s["btc_return_pct"] == 0.0
    with pytest.raises(paper.PaperError, match="μετρητά"):
        paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("950"))
    with pytest.raises(paper.PaperError, match="stop"):
        paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("10"), stop_eur=D("120"))
    src.prices["SOLUSDT"] = 132.0  # +20 %
    paper.sell(db, u, src, symbol="SOL", fraction=D("0.5"))
    s = paper.summary(db, u, src)
    assert s["closed_trades"] == 1 and s["win_rate_pct"] == 100.0
    assert D(s["realized_eur"]) > D("9.8")
    paper.sell(db, u, src, symbol="sol")
    s = paper.summary(db, u, src)
    assert s["positions"] == [] and D(s["equity_eur"]) == D(s["cash_eur"]) > D("1000")


def test_paper_refuses_unknown_fees_and_unknown_pair(db: Session) -> None:
    u = _user(db)
    seed_venues(db)
    _asset(db)
    from app.models import Venue
    from app.services import venues as venue_svc

    venue_svc.create_venue(db, "other", "Άλλη", u.id)
    venue_svc.activate(db, "other", u.id)  # fees unknown
    src = FakePrices({"SOLUSDT": 110.0, "EURUSDT": 1.1})
    paper.open_account(db, u, D("500"), src)
    with pytest.raises(paper.PaperError, match="άγνωστες"):
        paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("50"))
    with pytest.raises(paper.PaperError, match="ζεύγος"):
        paper.buy(db, u, src, coingecko_id="unknown-coin", amount_eur=D("50"))
    assert db.scalar(select(Venue).where(Venue.key == "other")).is_active
    # Another platform is chosen before the first trade: the account follows it, and keeps it from then on.
    venue_svc.activate(db, "crypto_com", u.id)
    t = paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("50"))
    assert t.data["fee_eur"] == "0.25"  # 0,50% of the published schedule
    venue_svc.activate(db, "revolut_x", u.id)
    seen = paper.summary(db, u, src)["account"]
    assert (seen["venue_key"], seen["active_venue_name"]) == ("crypto_com", "Revolut X")
    assert paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("50")).data["fee_eur"] == "0.25"


def test_paper_stop_closes_automatically_with_notification(db: Session) -> None:
    u = _user(db)
    seed_venues(db)
    _asset(db, pair="SOLEUR")
    bought = T0
    src = FakePrices({"SOLEUR": 100.0, "BTCUSDT": 50_000.0, "EURUSDT": 1.0})
    paper.open_account(db, u, D("1000"), src)
    t = paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("200"), stop_eur=D("90"))
    t.executed_at = bought
    acc = paper.active_account(db, u)
    acc.checked_at = bought
    db.commit()

    # three hours later the price falls through 90 (gap from 95 to 85 inside one candle)
    def f(pair: str, at: datetime) -> float:
        h = (at - bought).total_seconds() / 3600
        return 100.0 if h < 3 else 85.0

    src = FakePrices({"SOLEUR": 86.0, "EURUSDT": 1.0, "BTCUSDT": 50_000.0}, f)
    sent = []
    from tests.test_phase5 import Fakes

    fakes = Fakes()
    notifications.set_prefs(db, u, {"channels": {"telegram": True}})
    n = automation.run_paper(db, bought + timedelta(hours=6), lambda: (src, lambda: None), fakes)
    assert n == 1
    sell = db.scalars(select(PaperTrade).where(PaperTrade.kind == "sell")).one()
    assert sell.reason == "stop"
    assert D(sell.data["price_eur"]) <= D("90")  # filled at the stop or worse, never better
    note = db.scalar(select(Notification).where(Notification.kind == "paper"))
    assert "SOL" in note.title and "€" not in note.body and "200" not in note.body
    sent = fakes.ch["telegram"].sent
    assert sent and "€" not in sent[0][1]
    assert paper.summary(db, u, src)["positions"] == []
    assert (paper.active_account(db, u).data.get("stops") or {}) == {}
    assert t.id != sell.id


def test_paper_amounts_encrypted_at_rest(db: Session) -> None:
    u = _user(db)
    seed_venues(db)
    _asset(db)
    src = FakePrices({"SOLUSDT": 123.45, "EURUSDT": 1.0, "BTCUSDT": 1.0})
    paper.open_account(db, u, D("777.77"), src)
    paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("55.55"))
    raw = " ".join(str(r) for r in db.execute(text("SELECT data FROM paper_trades UNION ALL SELECT data FROM paper_accounts")).all())
    assert "55.55" not in raw and "777.77" not in raw and "123.45" not in raw


class RulePrices:
    """SOL climbs 1 € a day from 100, then drops 12 € on day 12. BTC rises, or breaks down on `btc_down`."""

    def __init__(self, now: datetime, btc_down: int | None = None) -> None:
        self.now, self.btc_down = now, btc_down

    def value(self, pair: str, at: datetime) -> float:
        d = (at - T0).total_seconds() / 86400
        if pair == "BTCUSDT":
            return 40_000.0 if self.btc_down is not None and d >= self.btc_down else 60_000.0 + 10 * d
        return 100.0 + max(0.0, min(d, 12.0)) - (12.0 if d >= 12 else 0.0)

    def price(self, pair: str) -> float | None:
        return 1.0 if pair == "EURUSDT" else self.value(pair, self.now)

    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
        step = timedelta(days=1) if interval == "1d" else timedelta(hours=1)
        out, at = [], history.ceil_to(start, interval)
        while at < min(end, self.now):
            o, c = self.value(pair, at), self.value(pair, at + step - timedelta(seconds=1))
            out.append(Candle(at, o, max(o, c), min(o, c), c, 1, 1))
            at += step
        return out


def _rule_position(db: Session, monkeypatch: pytest.MonkeyPatch) -> User:
    u = _user(db)
    seed_venues(db)
    _asset(db, pair="SOLEUR")
    monkeypatch.setattr(paper, "utcnow", lambda: T0)
    src = RulePrices(T0)
    paper.open_account(db, u, D("1000"), src)
    with pytest.raises(paper.PaperError, match="αρχικό stop"):
        paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("200"), follow_rule=True)
    with pytest.raises(paper.PaperError, match="στόχο"):
        paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("200"), stop_eur=D("90"), target_eur=D("120"), follow_rule=True)
    with pytest.raises(paper.PaperError, match="ο κανόνας περιμένει"):
        paper.buy(db, u, RulePrices(T0, btc_down=-1), coingecko_id="solana", amount_eur=D("200"), stop_eur=D("90"), follow_rule=True)
    paper.buy(db, u, src, coingecko_id="solana", amount_eur=D("200"), stop_eur=D("90"), follow_rule=True)
    return u


def test_paper_rule_trails_the_stop_and_closes_there(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _rule_position(db, monkeypatch)
    acc = paper.active_account(db, u)
    now = T0 + timedelta(days=6)
    assert paper.check_levels(db, acc, RulePrices(now), now) == []
    pos = paper.summary(db, u, RulePrices(now))["positions"][0]
    first = D(pos["trail_stop_eur"])
    assert pos["follow_rule"] is True and pos["stop_eur"] == "90" and D("95") < first < D("106")
    # the app stays closed for a week; the drop on day 12 is still found, at the stop of that day
    now = T0 + timedelta(days=13)
    closed = paper.check_levels(db, acc, RulePrices(now), now)
    assert [t.reason for t in closed] == ["trail"]
    assert closed[0].executed_at.date() == (T0 + timedelta(days=12)).date()
    filled = D(closed[0].data["market_price_eur"])
    assert first < filled < D("112")  # at the raised stop: above where it stood on day 6, not at the later low of 100


def test_paper_rule_leaves_when_bitcoin_breaks_down(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _rule_position(db, monkeypatch)
    now = T0 + timedelta(days=8)
    closed = paper.check_levels(db, paper.active_account(db, u), RulePrices(now, btc_down=4), now)
    assert [t.reason for t in closed] == ["regime"]
    assert closed[0].executed_at.hour == 0 and closed[0].executed_at > T0 + timedelta(days=4)


def test_btc_trend_change_notifies_once(db: Session) -> None:
    u = _user(db)
    from tests.test_phase5 import Fakes

    f = Fakes()

    def cycle(state: str) -> ResearchCycle:
        c = _cycle(db)
        c.market = {"btc_trend": {"state": state}}
        db.commit()
        automation.check_btc_trend(db, u, c, f)
        return c

    def titles() -> list[str]:
        return [n.title for n in db.scalars(select(Notification).where(Notification.dedup_key.like("btc_trend:%")).order_by(Notification.id)).all()]

    cycle("above")
    cycle("unknown")
    assert titles() == []
    cycle("below")
    cycle("below")
    cycle("unknown")
    cycle("below")
    assert len(titles()) == 1 and "κάτω" in titles()[0]
    cycle("above")
    assert len(titles()) == 2 and "πάνω" in titles()[1]


def test_paper_api(owner_client: TestClient, db: Session) -> None:
    from app.api.learning import get_price_factory
    from app.main import create_app  # noqa: F401

    seed_venues(db)
    _asset(db)
    src = FakePrices({"SOLUSDT": 100.0, "EURUSDT": 1.0, "BTCUSDT": 50_000.0})
    owner_client.app.dependency_overrides[get_price_factory] = lambda: (lambda: (src, lambda: None))
    assert owner_client.get("/api/learning/paper").json()["summary"] is None
    r = owner_client.post("/api/learning/paper/account", json={"start_eur": "1000"})
    assert r.status_code == 200 and r.json()["summary"]["equity_eur"] == "1000.00"
    r = owner_client.post("/api/learning/paper/buy", json={"coingecko_id": "solana", "amount_eur": "100", "stop_eur": "80"})
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["positions"][0]["loss_at_stop_eur"] is not None
    r = owner_client.put("/api/learning/paper/levels/SOL", json={"stop_eur": "150"})
    assert r.status_code == 400 and "stop" in r.json()["detail"]
    r = owner_client.post("/api/learning/paper/sell", json={"symbol": "SOL"})
    assert r.status_code == 200 and r.json()["summary"]["positions"] == []
    r = owner_client.post("/api/learning/paper/account", json={"start_eur": "500"})
    assert len(r.json()["accounts"]) == 2 and r.json()["summary"]["start_eur"] == "500.00"


# ---------------------------------------------------------------- backtesting


def _wave(i: int, base: float, drift: float, amp: float, period: int) -> float:
    return base * math.exp(drift * i) * (1 + amp * math.sin(2 * math.pi * i / period))


def synthetic(n: int, base: float, drift: float, amp: float, period: int, end: datetime) -> list[Candle]:
    start = end - timedelta(days=n)
    out = []
    for i in range(n):
        o, c = _wave(i, base, drift, amp, period), _wave(i + 1, base, drift, amp, period)
        out.append(Candle(start + timedelta(days=i), o, max(o, c) * 1.01, min(o, c) * 0.99, c, 1.0, 1e6))
    return out


END = datetime(2026, 12, 1, tzinfo=UTC)
SERIES = {
    "BTCUSDT": synthetic(1500, 20_000, 0.0010, 0.08, 60, END),
    "AAAUSDT": synthetic(1500, 10, 0.0015, 0.15, 45, END),
    "BBBEUR": synthetic(1500, 5, -0.0005, 0.10, 30, END),
}


def fake_data() -> backtest.DataSource:
    def candles(pair: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        if pair == "EURUSDT":
            return [Candle(start + timedelta(days=i), 1.1, 1.1, 1.1, 1.1, 1, 1) for i in range((end - start).days)]
        return [c for c in SERIES.get(pair, []) if start <= c.open_time < end]

    pairs = {"BTC": "BTCUSDT", "AAA": "AAAUSDT", "BBB": "BBBEUR"}
    return backtest.DataSource(lambda: pairs, candles, lambda: None)


def test_simulate_stop_gap_target_and_time_exit() -> None:
    day0 = date(2026, 1, 1)
    days = [day0 + timedelta(days=i) for i in range(8)]

    def series(rows: list[tuple[float, float, float, float]], sigs: list[Any]) -> backtest.Series:
        cs = [Candle(datetime(d.year, d.month, d.day, tzinfo=UTC), *r, 1, 1) for d, r in zip(days, rows, strict=True)]
        return backtest.Series("X", "XEUR", cs, [1.0] * len(cs), sigs, {d: i for i, d in enumerate(days)})

    buy = ("WAIT FOR CONFIRMATION", 80, 90.0, 120.0)
    flat = (100.0, 101.0, 99.0, 100.0)
    # gap down through the stop on day 2: fills at the open (85), not at the stop (90)
    s = series([flat, flat, (85.0, 86.0, 80.0, 82.0)] + [flat] * 5, [buy, None, None, None, None, None, None, None])
    r = backtest.simulate(s, days, {"min_score": 65, "max_hold": 30, "use_target": True}, 0.0, 0.0)
    assert r.trades[0].reason == "stop" and r.trades[0].ret_pct == pytest.approx(-15.0)
    # target hit on day 3
    s = series([flat, flat, flat, (110.0, 125.0, 109.0, 121.0)] + [flat] * 4, [buy] + [None] * 7)
    r = backtest.simulate(s, days, {"min_score": 65, "max_hold": 30, "use_target": True}, 0.0, 0.0)
    assert r.trades[0].reason == "target" and r.trades[0].ret_pct == pytest.approx(20.0)
    # same path without target and max_hold 2: time exit at day 2's close
    r = backtest.simulate(s, days, {"min_score": 65, "max_hold": 2, "use_target": False}, 0.0, 0.0)
    assert r.trades[0].reason == "time" and r.trades[0].hold_days == 2
    # score below the threshold: no trade; fees make a flat trade lose money
    r = backtest.simulate(s, days, {"min_score": 85, "max_hold": 2, "use_target": False}, 0.0, 0.0)
    assert r.trades == []
    s = series([flat] * 8, [buy] + [None] * 7)
    r = backtest.simulate(s, days, {"min_score": 65, "max_hold": 3, "use_target": False}, 0.01, 0.0)
    assert r.trades[0].ret_pct == pytest.approx((1 / 1.01 * 0.99 - 1) * 100, abs=1e-3)


def test_simulate_trailing_stop_and_bitcoin_regime() -> None:
    day0 = date(2026, 1, 1)
    days = [day0 + timedelta(days=i) for i in range(8)]
    buy = ("WAIT FOR CONFIRMATION", 80, 90.0, 105.0)
    rows = [(100.0, 101.0, 99.0, 100.0), (100.0, 101.0, 99.0, 100.0), (110.0, 131.0, 109.0, 130.0), (128.0, 129.0, 120.0, 121.0)]
    rows += [(121.0, 122.0, 118.0, 119.0)] * 4
    cs = [Candle(datetime(d.year, d.month, d.day, tzinfo=UTC), *r, 1, 1) for d, r in zip(days, rows, strict=True)]

    def run(regime: dict[date, bool], atr: float | None = 3.0) -> list[backtest.Trade]:
        s = backtest.Series("X", "XEUR", cs, [1.0] * 8, [buy] + [None] * 7, {d: i for i, d in enumerate(days)}, [atr] * 8)
        return backtest.simulate(s, days, backtest.LIVE_RULE, 0.0, 0.0, regime).trades

    up = dict.fromkeys(days, True)
    # high 131 - 3 x 3 = 122: hit the next day. The old target (105) is ignored.
    t = run(up)[0]
    assert t.reason == "trail" and t.ret_pct == pytest.approx(22.0) and t.exit_day == days[3]
    # unknown ATR: the stop stays where it was, and nothing closes until the end of the window
    assert run(up, None)[0].reason == "end"
    # Bitcoin below / unknown on the signal day: no entry at all
    assert run({**up, days[0]: False}) == [] and run({}) == []
    # Bitcoin closes below on day 1: out at day 2's open (110)
    t = run({**up, days[1]: False})[0]
    assert t.reason == "regime" and t.exit_day == days[2] and t.ret_pct == pytest.approx(10.0)
    # an unknown day is not a reason to sell
    assert run({k: v for k, v in up.items() if k != days[1]})[0].reason == "trail"


def test_btc_trend_needs_200_closes() -> None:
    assert rule.btc_trend([100.0] * 199)["state"] == "unknown" and rule.btc_trend([])["state"] == "unknown"
    assert rule.btc_trend([100.0] * 250 + [101.0])["state"] == "above"
    assert rule.btc_trend([100.0] * 250 + [99.0])["state"] == "below"


def test_backtest_validation() -> None:
    with pytest.raises(backtest.BacktestError, match="χρέωση"):
        backtest.validate({"symbols": ["BTC"]})
    with pytest.raises(backtest.BacktestError, match="10"):
        backtest.validate({"symbols": [f"C{i}" for i in range(11)], "fee_pct": 0.1})
    with pytest.raises(backtest.BacktestError, match="χωράνε"):
        backtest.validate({"symbols": ["BTC"], "fee_pct": 0.1, "history_days": 400, "train_days": 365, "test_days": 90})
    with pytest.raises(backtest.BacktestError):
        backtest.validate({"symbols": ["BTC;DROP"], "fee_pct": 0.1})
    p = backtest.validate({"symbols": ["btc", "BTC", "eth"], "fee_pct": "0.09"})
    assert p["symbols"] == ["BTC", "ETH"] and p["fee_pct"] == 0.09 and p["history_days"] == 1000


def test_backtest_run_walk_forward(db: Session) -> None:
    u = _user(db)
    queued: list[int] = []
    run = backtest.start(db, u, {"symbols": ["BTC", "AAA", "BBB", "ZZZ"], "fee_pct": 0.09, "history_days": 800, "train_days": 365, "test_days": 90}, queued.append)
    assert queued == [run.id] and run.status == "running"
    with pytest.raises(backtest.BacktestError, match="ήδη"):
        backtest.start(db, u, {"symbols": ["BTC"], "fee_pct": 0.1}, queued.append)
    backtest.execute(run.id, fake_data, now=END + timedelta(hours=5))
    db.expire_all()
    run = db.get(BacktestRun, run.id)
    assert run.status == "done", run.error
    res = run.result
    assert res["missing_symbols"] == ["ZZZ"]
    folds = res["folds"]
    assert folds and all(f["train_to"] < f["test_from"] for f in folds)
    assert res["period"]["from"] == folds[0]["test_from"] and res["period"]["days"] == 800 - 365
    for f in folds:
        p = f["params"]
        assert p in backtest.grid()
    assert res["live_rule"]["params"]["btc_regime"] is True and res["previous_rule"]["params"]["max_hold"] == 30
    assert len(res["chart"]["previous_rule"]) == len(res["chart"]["days"])
    assert res["benchmarks"]["cash"]["return_pct"] == 0.0 and res["benchmarks"]["btc"] is not None
    assert len(res["chart"]["days"]) == len(res["chart"]["walk_forward"]) == len(res["chart"]["btc"])
    assert res["calibration"]["n"] > 0 and res["calibration"]["forward_days"] == 30
    assert res["limits"] and res["trades_total"] >= len(res["trades"])
    for t in res["trades"]:
        assert res["period"]["from"] <= t["entry_day"] <= t["exit_day"] <= res["period"]["to"]
    assert db.scalar(select(Notification).where(Notification.kind == "learning")) is not None


def test_backtest_fees_cost_money(db: Session) -> None:
    from app.services.backtest import build_series

    eur = {}
    s = [build_series("AAA", "AAAUSDT", SERIES["AAAUSDT"][-900:], eur)]
    days = sorted(s[0].by_day)[-500:]
    up = dict.fromkeys(s[0].by_day, True)
    free = backtest._run_window(s, days, backtest.LIVE_RULE, 0.0, 0.0, up)
    costly = backtest._run_window(s, days, backtest.LIVE_RULE, 0.01, 0.005, up)
    assert free[1], "the synthetic wave must produce trades"
    assert costly[0][-1] < free[0][-1]


def test_backtest_api(owner_client: TestClient, db: Session) -> None:
    from app.api.learning import get_backtest_runner

    owner_client.app.dependency_overrides[get_backtest_runner] = lambda: (lambda rid: backtest.execute(rid, fake_data, now=END))
    seed_venues(db)
    r = owner_client.get("/api/learning/backtests")
    assert r.status_code == 200 and r.json()["default_fee_pct"] == 0.09 and "BTC" in r.json()["suggestions"]
    r = owner_client.post("/api/learning/backtests", json={"symbols": ["BTC", "AAA"], "fee_pct": 0.09, "history_days": 700, "train_days": 365, "test_days": 90})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    full = owner_client.get(f"/api/learning/backtests/{rid}").json()
    assert full["status"] == "done" and full["result"]["walk_forward"]["return_pct"] is not None
    lst = owner_client.get("/api/learning/backtests").json()["runs"]
    assert lst[0]["headline"]["trades"] is not None
    r = owner_client.post("/api/learning/backtests", json={"symbols": ["BTC"], "history_days": 700})
    assert r.status_code == 400 and "χρέωση" in r.json()["detail"]


def test_stale_backtest_is_released(db: Session) -> None:
    u = _user(db)
    run = backtest.start(db, u, {"symbols": ["BTC"], "fee_pct": 0.1}, lambda _: None)
    backtest.release_stale(db, now=run.heartbeat_at + timedelta(minutes=20))
    db.refresh(run)
    assert run.status == "failed" and "Διακόπηκε" in run.error
