# ruff: noqa: E501
"""0.29: own coins every hour, midday and evening news, new coins in circulation, two rules side by side,
the table of truth, and less money for wilder coins."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetFundamentals, MarketPicture, Notification, User, Wallet
from app.providers.base import ProviderError
from app.services import (
    automation,
    digest,
    jobs,
    live_prices,
    notifications,
    outcomes,
    pulse,
    race,
    rule,
    slow_trend,
    supply,
    truth,
)
from tests.test_benchmark import real
from tests.test_digest import scan, titles
from tests.test_own_coins import follow
from tests.test_phase5 import NOON, Fakes
from tests.test_phase6 import T0, FakePrices, _asset, _signal, _user, fake_source

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)


def told(db: Session, kind: str) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.kind == kind).order_by(Notification.id)))


# ---------------------------------------------------------------- every hour


def waves(pair: str, t: datetime) -> float:
    """100 on average, 3 % up and down every 8 days: levels to break, and quiet days."""
    if pair == "EURUSDT":
        return 1.0
    return 100 * (1 + 0.03 * math.sin((t - NOW).total_seconds() / 86400 * math.pi / 4))


def ready(db: Session, now: datetime = NOW) -> tuple[User, pulse.Reading]:
    u = _user(db)
    _asset(db)
    real(db, u, "buy", 5, "1", "100")
    src = FakePrices({"EURUSDT": 1.0}, waves)
    assert pulse.refresh(db, ["solana"], src, now) == 1
    r = pulse.of("solana", now)
    assert r is not None
    return u, r


class Ticker:
    def __init__(self, **now: float) -> None:
        self.now = {"EURUSDT": 1.0, **now}

    def prices(self, pairs: list[str]) -> dict[str, float]:
        return {p: self.now[p] for p in pairs}


def price(db: Session, eur: float, now: datetime) -> None:
    before = live_prices.newest("solana")
    live_prices.refresh(db, ["solana"], Ticker(SOLUSDT=eur), {"solana": before.price_eur if before else eur}, now)


def test_the_hourly_reading_knows_levels_and_ages(db: Session) -> None:
    _, r = ready(db)
    assert r.symbol == "SOL" and r.price_eur == pytest.approx(100, abs=1)
    assert r.support_eur is not None and r.support_eur < 100 and 0 < r.usual_day_pct < 4
    assert all(t <= NOW for t, _ in r.recent)  # the quarter that is still running has no last price yet
    assert r.now["sufficient_data"] and r.now["score"] >= 0
    assert pulse.of("solana", NOW + timedelta(hours=3)) is None and pulse.of("other", NOW) is None


def test_the_support_does_not_move_with_the_price_it_is_compared_with(db: Session) -> None:
    def fell(pair: str, t: datetime) -> float:
        return 60.0 if pair != "EURUSDT" and t > NOW.replace(hour=0) else waves(pair, t)

    _, calm = ready(db)
    pulse.refresh(db, ["solana"], FakePrices({"EURUSDT": 1.0}, fell), NOW)
    after = pulse.of("solana", NOW)
    assert after is not None and after.support_eur == pytest.approx(calm.support_eur) and after.price_eur == pytest.approx(60)


def test_a_big_move_is_told_once_and_again_only_when_it_doubles(db: Session) -> None:
    u, r = ready(db)
    hour_bar, _ = pulse.bars(r)
    f = Fakes()
    price(db, r.price_eur, NOW)
    assert automation.check_moves(db, u, f, NOW) == 0
    fall = r.price_eur * (1 - (hour_bar + 0.5) / 100)
    price(db, fall, NOW)
    assert automation.check_moves(db, u, f, NOW) == 1
    assert automation.check_moves(db, u, f, NOW) == 0
    n = told(db, "move")
    assert len(n) == 1 and "την τελευταία ώρα" in n[0].title and "€" not in n[0].title and n[0].severity == "warning"
    price(db, r.price_eur * (1 - 2 * (hour_bar + 0.5) / 100), NOW)
    assert automation.check_moves(db, u, f, NOW) == 1


def test_a_level_needs_two_checks_even_with_two_owners(db: Session) -> None:
    _, r = ready(db)
    assert r.support_eur is not None
    below = r.support_eur * (1 - 0.6 * r.usual_day_pct / 100)
    price(db, below, NOW)

    def broken(at: datetime) -> bool:
        return any(e.kind == "level" and not e.up for e in pulse.events("solana", at))

    assert not broken(NOW) and not broken(NOW)
    later = NOW + timedelta(minutes=5)
    price(db, below, later)
    assert broken(later) and broken(later)
    back = later + timedelta(minutes=5)
    price(db, r.support_eur * 1.001, back)
    assert not broken(back)
    price(db, below, back + timedelta(minutes=5))
    assert not broken(back + timedelta(minutes=5))


def test_when_everything_falls_there_is_one_message(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _user(db)
    for s in ("AAA", "BBB", "CCC"):
        follow(db, u, s)
    monkeypatch.setattr(pulse, "events", lambda coin, now: [pulse.Event(coin, coin.upper(), "move", False, f"move:{coin}:1h:down:1", "−6,0% την τελευταία ώρα")])
    assert automation.check_moves(db, u, Fakes(), NOW) == 3
    n = told(db, "move")
    assert len(n) == 1 and "3 δικά σου" in n[0].title and n[0].severity == "info"
    assert automation.check_moves(db, u, Fakes(), NOW + timedelta(hours=1)) == 0


def test_one_silent_pair_does_not_hide_the_others_and_failure_is_tried_again_soon(db: Session) -> None:
    u = _user(db)
    _asset(db)
    _asset(db, "ripple", "XRP", "XRPUSDT")
    follow(db, u, "solana")
    follow(db, u, "ripple")

    class Half(FakePrices):
        broken = {"SOLUSDT"}

        def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
            if pair in self.broken:
                raise ProviderError("binance_public", "down")
            return super().candles(pair, interval, start, end)

    src = Half({"EURUSDT": 1.0}, waves)
    assert automation.run_pulse(db, NOW, lambda: (src, lambda: None)) == 1  # type: ignore[arg-type,return-value]
    assert pulse.of("solana", NOW) is None and pulse.of("ripple", NOW) is not None
    assert automation.run_pulse(db, NOW + timedelta(minutes=30), lambda: (src, lambda: None)) is jobs.SKIPPED  # type: ignore[arg-type,return-value]
    src.broken = {"SOLUSDT", "XRPUSDT"}
    hour = NOW + timedelta(minutes=61)
    with pytest.raises(ProviderError):
        automation.run_pulse(db, hour, lambda: (src, lambda: None))  # type: ignore[arg-type,return-value]
    src.broken = set()
    assert automation.run_pulse(db, hour + timedelta(minutes=5), lambda: (src, lambda: None)) is jobs.SKIPPED  # type: ignore[arg-type,return-value]
    assert automation.run_pulse(db, hour + timedelta(minutes=11), lambda: (src, lambda: None)) == 2  # type: ignore[arg-type,return-value]


def test_the_digest_shows_the_hourly_picture(db: Session) -> None:
    now = utcnow()
    u = _user(db)
    follow(db, u, "SOL")
    scan(db, 2, {"SOL": {"candle_pair": "SOLUSDT", "price_eur": 100.0}})
    pulse.refresh(db, ["sol"], FakePrices({"EURUSDT": 1.0}, lambda p, t: 1.0 if p == "EURUSDT" else 100 * (1 + 0.03 * math.sin((t - now).total_seconds() / 86400 * math.pi / 4))), now)
    live_prices.refresh(db, ["sol"], Ticker(SOLUSDT=93.0), {"sol": 100.0}, now)
    c = digest.build(db, u, now)["coins"][0]
    assert c["checked_at"] == now and c["score_now"] is not None and c["change_1h_pct"] < -5
    assert any("την τελευταία ώρα" in x for x in c["reasons"]) and c["technical_score"] == 50


# ---------------------------------------------------------------- midday and evening


def test_midday_and_evening_speak_only_when_something_is_new(db: Session) -> None:
    u = _user(db)
    follow(db, u, "SOL")
    f = Fakes()
    morning = NOON.replace(hour=7)  # 09:00 in Athens
    scan(db, 1, {"SOL": {}}, now=morning)
    digest.keep_morning(db, u, morning)
    assert automation.run_updates(db, morning, f) is jobs.SKIPPED
    noon = NOON.replace(hour=13)  # 15:00
    assert automation.run_updates(db, noon, f) == 1 and told(db, "update") == []
    assert automation.run_updates(db, noon + timedelta(minutes=1), f) is jobs.SKIPPED
    evening = NOON.replace(hour=19)  # 21:00
    scan(db, 1, {"SOL": {"change_24h_pct": -12.0}}, now=evening)
    assert automation.run_updates(db, evening, f) == 1
    n = told(db, "update")
    assert len(n) == 1 and n[0].title == "Βράδυ: ένα σημαντικό νέο" and "SOL: −12,0% σε 24 ώρες" in n[0].body
    d = digest.build(db, u, evening)
    assert [i["new"] for i in d["top"] if i["title"].startswith("SOL")] == [True]


def test_the_same_news_with_another_number_is_not_news(db: Session) -> None:
    u = _user(db)
    follow(db, u, "SOL")
    scan(db, 1, {"SOL": {"change_24h_pct": -9.0}}, now=NOON)
    digest.keep_morning(db, u, NOON)
    scan(db, 0, {"SOL": {"change_24h_pct": -9.6}}, now=NOON + timedelta(hours=3))
    assert digest.news_since(db, u, NOON + timedelta(hours=3)) == []


def test_nothing_about_money_or_the_account_leaves_the_app(db: Session) -> None:
    items = [digest._item("urgent", a, t, "", "/", "") for a, t in (("security", "Κλειδώθηκε"), ("money", "Αίτημα"), ("coin", "SOL: έφτασε τα 90 €"), ("coin", "SOL: ok"))]
    assert [i["title"] for i in digest._tellable(items)] == ["SOL: ok"]


def test_a_big_bitcoin_move_is_on_the_page(db: Session) -> None:
    u = _user(db)
    scan(db, 1, {"BTC": {}})
    assert not any("Bitcoin έπεσε" in t for t in titles(digest.build(db, u)))
    c = scan(db, 0.5, {})
    from app.models import AssetAssessment

    db.add(AssetAssessment(cycle_id=c.id, coingecko_id="bitcoin", symbol="BTC", name="Bitcoin", stage="analyzed", reasons=[], price_eur=1.0,
                           change_24h_pct=-7.0, price_retrieved_at=c.started_at, status="AVOID", technical_score=1, technical={}))  # fmt: skip
    db.commit()
    assert "Το Bitcoin έπεσε 7,0% σε 24 ώρες" in titles(digest.build(db, u), "important")


# ---------------------------------------------------------------- new coins in circulation

DAY0 = date(2025, 12, 20)


def chart(jumps: dict[int, float], glitch: dict[int, float] | None = None) -> list[tuple[date, float]]:
    s, out = 1e6, []
    for i in range(365):
        s *= 1 + jumps.get(i, 0.0) / 100
        out.append((DAY0 + timedelta(days=i), s * (1 + (glitch or {}).get(i, 0.0) / 100)))
    return out


def test_a_steady_unlock_is_recognised_and_only_estimated() -> None:
    s = supply.read(chart({i: 2.0 for i in range(26, 365, 30)}))
    assert s is not None and s["every_days"] == 30 and s["next_pct"] == 2.0
    due = date.fromisoformat(s["next_day"])
    assert [f["code"] for f in supply.flags(s, due - timedelta(days=5))] == ["unlock_soon"]
    assert "Εκτίμηση" in supply.flags(s, due - timedelta(days=5))[0]["label"]
    assert supply.flags(s, due - timedelta(days=15)) == []


def test_a_glitch_and_a_recount_are_not_new_coins() -> None:
    glitch = supply.read(chart({}, {200: 12.0, 201: 12.0}))
    assert glitch is not None and glitch["jumps"] == [] and glitch["next_day"] is None
    recount = supply.read(chart({300: 60.0}))
    assert recount is not None and recount["recount"]


def test_new_coins_reach_the_owner_once(db: Session) -> None:
    u = _user(db)
    follow(db, u, "SOL")
    db.add(Wallet(user_id=u.id, network="ethereum", data={"address": "0x0", "label": "w", "coins": {"sol": "1"}}))
    scan(db, 1, {"SOL": {}}, now=NOON)
    grown = supply.read(chart({361: 5.0}))
    assert grown is not None
    db.add(AssetFundamentals(coingecko_id="sol", retrieved_at=NOON, data={"supply": grown}, errors=[]))
    db.commit()
    at = datetime(2026, 12, 20, 12, tzinfo=UTC)
    automation.check_supply(db, u, Fakes(), at)
    automation.check_supply(db, u, Fakes(), at + timedelta(days=1))
    n = told(db, "move")
    assert len(n) == 1 and n[0].title == "SOL: μπήκαν νέα νομίσματα στην κυκλοφορία" and "5,0%" in n[0].body


# ---------------------------------------------------------------- two rules side by side


def test_the_slow_trend_never_looks_ahead_and_never_borrows() -> None:
    closes = [100 * math.exp(0.002 * i + 0.05 * math.sin(i / 9)) for i in range(500)]
    whole = slow_trend.positions(closes)
    assert slow_trend.positions(closes[:400]) == whole[:400]
    assert all(0 <= p <= 1 for p in whole) and whole[-1] > 0
    falling = slow_trend.positions([100 * math.exp(-0.01 * i) for i in range(400)])
    assert falling[-1] == 0


def test_the_slow_trend_buys_at_the_next_open_with_costs() -> None:
    start = date(2026, 1, 1)
    bars = [slow_trend.Bar(start + timedelta(days=i - 400), 0, 100 * math.exp(0.003 * i + 0.02 * math.sin(i))) for i in range(402)]
    bars = [slow_trend.Bar(b.day, prev.close, b.close) for prev, b in zip(bars, bars[1:], strict=False)]
    by = {b.day: b for b in bars}
    w = slow_trend.walk({"BTC": bars}, {"BTC": by}, start, start)
    part = slow_trend.positions([b.close for b in bars])[[b.day for b in bars].index(start - timedelta(days=1))]
    assert w.trades == 1 and w.curve[start] == pytest.approx((1 - part * slow_trend.COST) * (1 + part * (by[start].close / by[start].open - 1)))


def growing(pair: str, t: datetime) -> float:
    d = (t - datetime(2026, 1, 1, tzinfo=UTC)).total_seconds() / 86400
    return 1.1 if pair == "EURUSDT" else 100 * math.exp(0.001 * d + 0.04 * math.sin(d / 5 + len(pair)))


def test_the_race_starts_on_its_day_and_is_the_same_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(race, "COINS", ["BTC", "ETH", "SOL"])
    src = fake_source(growing)
    four = race.compute(src, race.START + timedelta(days=3))
    six = race.compute(src, race.START + timedelta(days=5))
    assert four["days"] == 4 and six["points"][:4] == four["points"] and six["points"][0]["day"] == "2026-12-21"
    assert six["rule"]["coins"] == six["open"]["coins"] == 3 and six["missing"] == []
    assert race.OPEN_RULE == {**rule.LIVE_RULE, "btc_regime": False}  # nothing else differs
    assert "πολύ νωρίς" in race.verdict(six) and "προηγείται" not in race.verdict(six).split("δεν λέω")[0]
    long = {**six, "days": 200, "slow": {"return_pct": 5, "drawdown_pct": 2}, "rule": {"return_pct": 1, "drawdown_pct": 9}, "open": {"return_pct": 2, "drawdown_pct": 9}, "btc": {"return_pct": 3, "drawdown_pct": 20}}
    assert "προηγείται η αργή τάση" in race.verdict(long) and "τύχη" in race.verdict(long)


def test_a_failed_race_keeps_the_last_result_and_waits(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(race, "COINS", ["BTC", "ETH"])
    now = datetime(2026, 12, 24, 1, tzinfo=UTC)
    assert race.refresh(db, lambda: (fake_source(growing), lambda: None), now) == 1
    assert race.refresh(db, lambda: (fake_source(growing), lambda: None), now + timedelta(hours=2)) is jobs.SKIPPED

    def down() -> Any:
        def src(*_: Any) -> Any:
            raise ProviderError("binance_public", "down")
        return src, lambda: None

    tomorrow = now + timedelta(days=1)
    with pytest.raises(ProviderError):
        race.refresh(db, down, tomorrow)
    v = race.view(db)
    assert v["failed"] and v["data"]["end"] == "2026-12-23"
    assert not race.due(db, tomorrow + timedelta(minutes=10)) and race.due(db, tomorrow + timedelta(minutes=31))
    assert not race.due(db, datetime(2026, 12, 21, 12, tzinfo=UTC)) or race.last_day(datetime(2026, 12, 21, 12, tzinfo=UTC)) >= race.START


# ---------------------------------------------------------------- the table of truth


def world(sol: Any, btc_falls: datetime | None = None) -> Any:
    def f(pair: str, t: datetime) -> float:
        if pair == "EURUSDT":
            return 1.0
        if pair == "BTCUSDT":
            up = 100 + (t - T0).total_seconds() / 86400 * 0.05
            return up * (0.5 if btc_falls and t >= btc_falls else 1)
        return float(sol(t))

    return fake_source(f)


def test_a_loss_is_a_loss_with_costs(db: Session) -> None:
    s = _signal(db)
    r = truth.follow(s, world(lambda t: 100 if t < T0 + timedelta(days=2) else 80), T0 + timedelta(days=5))
    assert r["state"] == "closed" and r["why"] == "stop"
    assert r["return_pct"] < -10 and r["btc_pct"] is not None and r["worst_pct"] <= -10


def test_it_leaves_when_bitcoin_turns_and_stays_open_until_then(db: Session) -> None:
    s = _signal(db)
    turns = T0 + timedelta(days=6)
    steady = world(lambda t: 100 + (t - T0).total_seconds() / 86400, turns)
    r = truth.follow(s, steady, T0 + timedelta(days=5))
    assert r["state"] == "open" and r["why"] is None and r["return_pct"] > 0
    r = truth.follow(s, steady, T0 + timedelta(days=12))
    assert r["state"] == "closed" and r["why"] in ("regime", "trail") and r["return_pct"] > 0


def test_what_cannot_be_measured_is_said(db: Session) -> None:
    calm = world(lambda t: 100)
    assert truth.follow(_signal(db, inv=None), calm, T0 + timedelta(days=5))["why"] == "no_stop"
    assert truth.follow(_signal(db, inv=120.0), calm, T0 + timedelta(days=5))["why"] == "missed"
    assert truth.follow(_signal(db), calm, T0)["state"] == "waiting"
    gone = _signal(db)

    def stopped(pair: str, interval: str, start: datetime, end: datetime) -> Any:
        return calm(pair, interval, start, min(end, T0 + timedelta(days=3)) if pair == "SOLUSDT" else end)

    assert truth.follow(gone, stopped, T0 + timedelta(days=20))["why"] == "candles_missing"


def test_the_table_counts_everything_and_finished_ones_stay(db: Session) -> None:
    _signal(db)
    _signal(db, at=T0 + timedelta(hours=3))  # the same idea again
    _signal(db, cg="ripple", sym="XRP", pair="", inv=90.0)
    _signal(db, cg="cardano", sym="ADA", pair="ADAUSDT", inv=60.0, at=T0 + timedelta(days=4))
    asked: list[str] = []
    inner = world(lambda t: 100 if t < T0 + timedelta(days=2) else 80)

    def src(pair: str, interval: str, start: datetime, end: datetime) -> Any:
        asked.append(pair)
        return inner(pair, interval, start, end)

    now = T0 + timedelta(days=5)
    assert truth.refresh(db, lambda: (src, lambda: None), now) == 3
    v = truth.view(db)
    t = v["totals"]
    assert (v["published"], v["repeats"], len(v["rows"])) == (4, 1, 3)
    assert t["closed"] + t["open"] + t["unknown"] == 3 and (t["won"], t["lost"]) == (0, 1)
    assert "πολύ λίγα" in v["verdict"] and t["worst_pct"] < -10
    asked.clear()
    assert truth.refresh(db, lambda: (src, lambda: None), now + timedelta(hours=1)) is jobs.SKIPPED
    truth.refresh(db, lambda: (src, lambda: None), now + timedelta(hours=7))
    assert "SOLUSDT" not in asked and "ADAUSDT" in asked


def test_an_outage_never_becomes_a_result(db: Session) -> None:
    _signal(db)

    def down(*_: Any) -> Any:
        raise ProviderError("binance_public", "down")

    with pytest.raises(ProviderError):  # the job is recorded as failed, what is known stays
        truth.refresh(db, lambda: (down, lambda: None), T0 + timedelta(days=3))
    row = db.get(MarketPicture, truth.KEY)
    assert row is not None and row.error and row.data == {} and truth.view(db)["rows"][0]["state"] == "waiting"


def test_past_years_add_up() -> None:
    assert sum(p["trades"] for p in truth.PAST) == 826 and sum(p["won"] for p in truth.PAST) == 239
    for p in truth.PAST:
        mean = (p["won"] * p["avg_win_pct"] + (p["trades"] - p["won"]) * p["avg_loss_pct"]) / p["trades"]
        assert mean == pytest.approx(p["avg_pct"], abs=0.1)


def test_pages_open_when_empty(owner_client: TestClient) -> None:
    t = owner_client.get("/api/learning/truth").json()
    assert t["rows"] == [] and t["totals"]["closed"] == 0 and len(t["past"]) == 3
    r = owner_client.get("/api/learning/race").json()
    assert r["data"] is None and len(r["study"]) == 2
    kinds = notifications.KINDS
    assert {"move", "update"} <= set(kinds) and {"pulse", "race", "truth", "updates"} <= set(jobs.JOBS)
    assert outcomes.MIN_SAMPLE >= 10


# ---------------------------------------------------------------- the assistant


@pytest.mark.parametrize(("q", "intent"), [
    ("ποιος κανόνας πάει καλύτερα;", "race"), ("πώς πάει η αργή τάση;", "race"), ("πώς δουλεύει ο κανόνας;", "rule"),
    ("πόσα σήματα έχασαν;", "truth"), ("πίνακας αλήθειας", "truth"), ("δείξε μου τις ζημιές των σημάτων", "truth"), ("πόσο ακριβή είναι τα σήματα;", "accuracy"),
    ("πότε ξεκλειδώνουν νομίσματα;", "supply"), ("μπήκαν νέα νομίσματα στο eth;", "supply"), ("έχει unlock το sol;", "supply"), ("τι είναι το unlock;", "concept"),
    ("πόσα κέρδισα;", "portfolio"), ("τι νέα υπάρχουν;", "news"),
])  # fmt: skip
def test_questions_about_the_new_things(q: str, intent: str) -> None:
    from app.services import agent_nlu as nlu
    from tests.test_agent_nlu import COINS

    assert nlu.understand(q, [], COINS).intents[0] == intent


def test_the_assistant_answers_from_the_same_tables(owner_client: TestClient, db: Session) -> None:
    u = db.scalar(select(User))
    assert u is not None
    follow(db, u, "SOL")
    scan(db, 1, {"SOL": {}})
    grown = supply.read(chart({361: 5.0}))
    db.add(AssetFundamentals(coingecko_id="sol", retrieved_at=utcnow(), data={"supply": grown}, errors=[]))
    db.commit()

    def ask(q: str) -> dict[str, Any]:
        r = owner_client.post("/api/agent/chat", json={"message": q})
        assert r.status_code == 200, r.text
        return r.json()

    assert "SOL" in str(ask("μπήκαν νέα νομίσματα στην κυκλοφορία;"))
    assert "3 στις 10" in str(ask("πόσα σήματα έχασαν;"))
    assert "εικονικά" in str(ask("ποιος κανόνας πάει καλύτερα;"))


def test_the_first_calculation_is_not_called_the_start() -> None:
    assert "Υπολογίζεται τώρα" in race.verdict(None, True) and "ξεκινά" in race.verdict(None)
