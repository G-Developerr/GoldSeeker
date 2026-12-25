# ruff: noqa: E501
"""0.35: the course of the portfolio, what the rule waits for, what happened while the owner was away, old thefts."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api import learning as learning_api
from app.core.db import utcnow
from app.models import AssetAssessment, Notification, PortfolioSnapshot, User
from app.services import (
    agent_answers,
    btc_gate,
    news,
    paper,
    portfolio,
    portfolio_path,
    rule,
    since_visit,
    updates,
)
from app.services import agent_nlu as nlu
from app.services import agent_skills as skills
from app.services.app_settings import get_setting, set_setting
from app.services.research import TREND_REASON
from tests.test_agent_review_031 import says
from tests.test_benchmark import NOW, free_venue, market, real
from tests.test_digest import headline, scan
from tests.test_own_coins import follow
from tests.test_phase6 import _asset, _user


def day(ago: int) -> date:
    return (NOW - timedelta(days=ago)).date()


@pytest.fixture
def u(db: Session) -> User:
    user = _user(db)
    free_venue(db)
    _asset(db)
    _asset(db, "ethereum", "ETH", "ETHUSDT")
    return user


# ---------------------------------------------------------------- the course of the portfolio


def test_new_money_is_never_a_gain(db: Session, u: User) -> None:
    real(db, u, "buy", 10, "2", "100")  # 200 €
    real(db, u, "buy", 4, "1", "150")  # 150 € more, on the day it closes at 150
    src = market({"SOLUSDT": lambda t: 100.0 if t.date() <= day(6) else 150.0 if t.date() <= day(1) else 120.0})
    p = portfolio_path.build(db, u, src, NOW)
    assert p is not None and p.days[0] == day(10) and len(p.days) == 11
    have = [t + c for t, c in zip(p.total, p.pool, strict=True) if t is not None]
    assert have == [D(200)] * 4 + [D(300)] * 2 + [D(450)] * 3 + [D(360)] * 2
    assert p.put_in == [D(200)] * 6 + [D(350)] * 5
    all_ = portfolio_path.between(p, None)
    assert (all_["eur"], all_["new_money_eur"], all_["from_start"]) == ("10.00", "350.00", True)
    assert all_["pct"] == round(10 / 350 * 100, 2) and all_["coins"][0]["eur"] == "10.00"
    # Seven days back the two coins were worth 200: +160 on them, −30 on the third, on 200 and 150 of money at work
    week = portfolio_path.between(p, day(7))
    assert (week["eur"], week["new_money_eur"], week["pct"]) == ("10.00", "150.00", round(10 / 350 * 100, 2))
    # A stretch that ends in the past
    assert portfolio_path.between(p, day(7), day(3))["eur"] == "100.00"


def test_a_swap_and_a_sale_keep_the_result(db: Session, u: User) -> None:
    real(db, u, "buy", 9, "1", "100")
    real(db, u, "sell", 5, "1", "140")
    real(db, u, "buy", 4, "1", "90", "ethereum", "ETH")  # from the 140 € of the sale: no new money
    p = portfolio_path.build(db, u, market({"SOLUSDT": lambda t: 100.0 if t.date() < day(5) else 140.0, "ETHUSDT": 90.0}), NOW)
    assert p is not None
    assert p.put_in[-1] == D(100) and p.pool[-1] == D(50) and p.gain(len(p.days) - 1) == D(40)
    d = portfolio_path.between(p, None)
    assert d["eur"] == "40.00" and {c["symbol"]: c["eur"] for c in d["coins"]} == {"SOL": "40.00", "ETH": "0.00"}


def test_a_day_without_a_price_stays_empty(db: Session, u: User) -> None:
    real(db, u, "buy", 6, "1", "100")
    real(db, u, "buy", 3, "10", "5", "unheard-of", "ZZZ")
    db.add(PortfolioSnapshot(user_id=u.id, day=day(2), data={"unit": "1", "high": "1", "value": "170", "invested": "150", "received": "0"}))
    db.commit()
    v = portfolio_path.view(db, u, market({"SOLUSDT": 110.0}), NOW)
    assert v is not None and v["no_history"] == ["ZZZ"]
    have = {x["day"]: x["have"] for x in v["points"]}
    assert have[day(4).isoformat()] == 110.0 and have[day(3).isoformat()] is None
    assert have[day(2).isoformat()] == 170.0  # written down by the app itself on that day
    everything = v["stretches"][-1]
    assert everything["key"] == "all" and everything["eur"] is None and everything["missing"] == ["ZZZ"]
    assert [s["key"] for s in v["stretches"]] == ["all"]  # younger than a week


def test_no_purchase_no_course(db: Session, owner_client: TestClient) -> None:
    assert portfolio_path.build(db, db.scalars(select(User)).one(), market({}), NOW) is None
    owner_client.app.dependency_overrides[learning_api.get_view_factory] = lambda: lambda: (market({}), lambda: None)  # type: ignore[attr-defined]
    try:
        assert owner_client.get("/api/learning/portfolio-path").json() is None
    finally:
        owner_client.app.dependency_overrides.pop(learning_api.get_view_factory)  # type: ignore[attr-defined]


def test_the_page_asks_for_a_login(client: TestClient) -> None:
    assert client.get("/api/learning/portfolio-path").status_code == 401
    assert client.get("/api/opportunities/gate").status_code == 401
    assert client.post("/api/today/visit", headers={"x-requested-with": "goldseeker"}).status_code in (401, 403)


COINS = [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("SOL", "Solana", 5)]


@pytest.mark.parametrize(("q", "before", "course"), [
    ("πώς πήγε το χαρτοφυλάκιό μου αυτόν τον μήνα;", [], True),
    ("πόσα έχασα τις τελευταίες 30 ημέρες;", [], True),
    ("πόσο έχει αλλάξει το χαρτοφυλάκιό μου από την αρχή;", [], True),
    ("και τον προηγούμενο μήνα;", ["πώς πήγε το χαρτοφυλάκιό μου αυτόν τον μήνα;"], True),
    ("πώς πήγε το bitcoin αυτόν τον μήνα;", [], False),
    ("πόσα σήματα βγήκαν αυτόν τον μήνα;", [], False),
])  # fmt: skip
def test_which_questions_are_about_the_course(q: str, before: list[str], course: bool) -> None:
    p = nlu.understand(q, before, COINS)
    assert ("own" in p.intents and p.about == "course") is course, (p.intents, p.about)


COURSE = "course"


@pytest.mark.parametrize("q", [
    "Τι να κάνω που έχω ζημιά εδώ και μήνες;", "Τι ειδήσεις έχασα αυτή την εβδομάδα;", "Τι κέρδη έχω φέτος για την εφορία;", "Πόσα κέρδη έχω φέτος για δήλωση;",
    "Τι έγινε με τα νομίσματά μου τις μέρες που έλειπα;", "Τι νομίσματα έχω πάνω από μήνα;", "Τι κέρδη και ζημιές είχε η Tesla φέτος;", "Τι φταίει που είμαι κάτω αυτή την εβδομάδα;",
])  # fmt: skip
def test_other_questions_keep_their_own_answer(q: str) -> None:
    p = nlu.understand(q, [], COINS)
    assert p.about != COURSE, p.intents


@pytest.mark.parametrize("q", ["Πόσα έχω χάσει αυτόν τον μήνα;", "Πόσα κερδίσαμε φέτος;", "Πώς πήγαν τα κρυπτονομίσματά μου αυτή την εβδομάδα;", "τι έκαναν τα λεφτά μου το 2025;"])
def test_more_ways_to_ask_for_the_course(q: str) -> None:
    p = nlu.understand(q, [], COINS)
    assert "own" in p.intents and p.about == COURSE, (p.intents, p.about)


def test_a_question_in_between_is_not_skipped() -> None:
    assert nlu.understand("και πέρυσι;", ["Πόσα έχασα φέτος;", "πόσα έβαλα φέτος;"], COINS).about != COURSE
    assert nlu.understand("και γιατί;", ["Πόσα έχασα φέτος;", "Δείξε ειδήσεις χθες"], COINS).intents != ["own"]
    for first, word in (("Πόσα έχω χάσει αυτόν τον μήνα;", "μηνα"), ("Πόσα έχασα φέτος;", "χρονο")):
        p = nlu.understand("και τον προηγούμενο;", [first], COINS)
        assert p.about == COURSE and p.tokens[-1].folded == word
    assert nlu.understand("και τον προηγούμενο;", ["πόσα έβαλα αυτόν τον μήνα;"], COINS).about != COURSE
    assert nlu.understand("τον νοέμβριο;", ["Πόσα έχασα φέτος;", "και πέρυσι;"], COINS).about == COURSE


@pytest.mark.parametrize(("words", "first", "last"), [  # it is Sunday 20 December 2026
    ("αυτόν τον μήνα", date(2026, 11, 30), None),
    ("τον δεκέμβριο", date(2026, 11, 30), None),
    ("τον προηγούμενο μήνα", date(2026, 10, 31), date(2026, 11, 30)),
    ("από την αρχή του χρόνου", date(2025, 12, 31), None),
    ("από την αρχή της εβδομάδας", date(2026, 12, 13), None),
    ("τις τελευταίες μέρες", date(2026, 12, 13), None),
    ("τους τελευταίους μήνες", date(2026, 9, 21), None),
    ("τις τελευταίες δύο εβδομάδες", date(2026, 12, 6), None),
    ("τους τελευταίους τρεις μήνες", date(2026, 9, 21), None),
    ("τον προηγούμενο χρόνο", date(2024, 12, 31), date(2025, 12, 31)),
    ("την προηγούμενη χρονιά", date(2024, 12, 31), date(2025, 12, 31)),
    ("το 2025 όλη τη χρονιά", date(2024, 12, 31), date(2025, 12, 31)),
    ("πέρσι τον Νοέμβριο", date(2025, 10, 31), date(2025, 11, 30)),
    ("τον Μάιο του 2025", date(2025, 4, 30), date(2025, 5, 31)),
    ("από τον Σεπτέμβριο", date(2026, 8, 31), None),
    ("φέτος", date(2025, 12, 31), None),
    ("τις τελευταίες 30 ημέρες", date(2026, 11, 20), None),
    ("την προηγούμενη εβδομάδα", date(2026, 12, 6), date(2026, 12, 13)),
    ("χθες", date(2026, 12, 18), date(2026, 12, 19)),
])  # fmt: skip
def test_the_days_that_are_named_are_the_days_that_are_counted(words: str, first: date, last: date | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_answers, "utcnow", lambda: NOW)
    span = agent_answers._course_span(nlu.tokenize(f"πόσα έχασα {words};"))  # noqa: SLF001
    assert span is not None and (span.first, span.last) == (first, last), span


@pytest.mark.parametrize("words", ["τις πρώτες 10 μέρες του μήνα", "από τον Μάιο μέχρι τον Ιούλιο"])
def test_days_that_are_not_understood_get_no_figure(words: str) -> None:
    assert agent_answers._course_span(nlu.tokenize(f"πόσα έχασα {words};")) is None  # noqa: SLF001


def test_two_coins_with_one_ticker_keep_their_own_prices(db: Session, u: User) -> None:
    _asset(db, "luna-old", "LUNA", "LUNCUSDT")
    _asset(db, "luna-new", "LUNA", "LUNAUSDT")
    real(db, u, "buy", 10, "1000", "1", "luna-old", "LUNA")
    real(db, u, "sell", 6, "1000", "0.5", "luna-old", "LUNA")
    real(db, u, "buy", 3, "1", "50", "luna-new", "LUNA")
    p = portfolio_path.build(db, u, market({"LUNCUSDT": 1.0, "LUNAUSDT": 50.0}), NOW)
    assert p is not None and max(t for t in p.total if t is not None) == D(1000)
    d = portfolio_path.between(p, None)
    assert d["eur"] == "-500.00" and {c["coingecko_id"]: c["eur"] for c in d["coins"]} == {"luna-old": "-500.00", "luna-new": "0.00"}


def test_dust_without_a_price_does_not_hide_the_rest(db: Session, u: User) -> None:
    real(db, u, "buy", 9, "10", "1", "unheard-of", "ZZZ")
    real(db, u, "sell", 8, "9.99999", "1", "unheard-of", "ZZZ")
    real(db, u, "buy", 5, "1", "100")
    p = portfolio_path.build(db, u, market({"SOLUSDT": 100.0}), NOW)
    assert p is not None and p.total[0] is None and None not in p.total[1:]


def test_an_old_moment_does_not_answer_for_today() -> None:
    now = utcnow()
    src = paper.ViewPrices(market({"SOLUSDT": lambda t: 100.0 if t < now - timedelta(days=1) else 200.0}), paper.ViewCache())
    start = now - timedelta(days=5)
    assert src.candles("SOLUSDT", "1d", start, now - timedelta(days=2))[-1].close == 100.0
    assert src.candles("SOLUSDT", "1d", start, now)[-1].close == 200.0


# ---------------------------------------------------------------- the door of the rule


def test_waits_count_whole_runs() -> None:
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(8)]
    up = [False, True, False, False, True, True, False, False]
    w = btc_gate.waits(list(zip(days, up, strict=True)))
    assert [x["days"] for x in w] == [1, 2, 2]
    assert [x["whole"] for x in w] == [False, True, True] and [x["open"] for x in w] == [False, False, True]


def candles(closes: list[float], end: datetime) -> list[Any]:
    first = end.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=len(closes))
    return [SimpleNamespace(close=c, open_time=first + timedelta(days=i)) for i, c in enumerate(closes)]


def test_the_door_says_the_same_as_the_rule() -> None:
    closes = [90 + i * 0.05 for i in range(260)] + [80.0] * 40 + [150.0] * 50 + [60.0] * 12
    g = btc_gate.compute(candles(closes, NOW))
    assert g is not None
    last = rule.btc_trend(closes)
    assert g["state"] == last["state"] == "below" and g["gap_pct"] == last["gap_pct"] and g["ema_200"] == last["ema_200"]
    assert g["days"] == 12 and g["day"] == day(1).isoformat() and g["since"] == day(12).isoformat()
    assert g["need_pct"] == round((last["ema_200"] / 60 - 1) * 100, 1)
    assert g["before"]["all"] == 1 and g["before"]["longest"] == 40 and g["before"]["median"] == 40 and g["before"]["as_long"] == 1
    up = btc_gate.compute(candles(closes[:350], NOW))
    assert up is not None and up["state"] == "above" and up["need_pct"] is None and up["days"] == 50 and up["before"]["as_long"] is None
    assert btc_gate.compute(candles([100.0] * 50, NOW)) is None  # too few days: nothing is said


def test_the_door_never_uses_the_day_that_is_still_open_or_old_prices() -> None:
    done = candles([100.0] * 260, NOW)
    today = SimpleNamespace(close=1.0, open_time=NOW.replace(hour=0, minute=0))
    g = btc_gate.view(SimpleNamespace(candles=lambda *_: [*done, today]), NOW)  # type: ignore[arg-type]
    assert g is not None and g["day"] == day(1).isoformat() and g["close"] == 100.0
    assert btc_gate.view(SimpleNamespace(candles=lambda *_: done[:-3]), NOW) is None  # type: ignore[arg-type]
    assert btc_gate.view(SimpleNamespace(candles=lambda *_: []), NOW) is None  # type: ignore[arg-type]


def test_who_waits_with_bitcoin_is_seen_but_never_a_candidate(db: Session, owner_client: TestClient) -> None:
    reason = TREND_REASON["below"]
    c = scan(db, 0, {"AAA": {"technical_score": 70, "stage": "analysed"}, "BBB": {"technical_score": 80, "stage": "analysed"}})
    for a in db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == c.id)):
        db.execute(update(AssetAssessment).where(AssetAssessment.id == a.id).values(reasons=[reason] if a.symbol == "AAA" else ["technical_below_65"]))
    db.commit()
    r = owner_client.get("/api/opportunities").json()
    assert [a["symbol"] for a in r["waiting"]] == ["AAA"] and r["items"] == []
    headline(db, "AAA hacked for $5M", symbols=("AAA",))
    assert owner_client.get("/api/opportunities").json()["waiting"] == []


# ---------------------------------------------------------------- while the owner was away


def told(db: Session, u: User, title: str, hours_ago: float, severity: str = "info", kind: str = "move") -> None:
    db.add(Notification(user_id=u.id, kind=kind, severity=severity, dedup_key=title + str(hours_ago), title=title, body="x", created_at=NOW - timedelta(hours=hours_ago)))
    db.commit()


def test_openings_close_together_are_one_visit(db: Session, u: User) -> None:
    assert since_visit.remember(db, u, NOW - timedelta(hours=30)) is None  # the first one ever
    assert since_visit.remember(db, u, NOW) == NOW - timedelta(hours=30)
    assert since_visit.last(db, u, NOW + timedelta(hours=1)) == NOW - timedelta(hours=30)  # reads, writes nothing
    assert since_visit.remember(db, u, NOW + timedelta(hours=2)) == NOW - timedelta(hours=30)
    assert since_visit.last(db, u, NOW + timedelta(hours=9)) == NOW + timedelta(hours=2)
    assert since_visit.remember(db, u, NOW + timedelta(hours=9)) == NOW + timedelta(hours=2)
    assert since_visit.remember(db, u, NOW + timedelta(days=90)) is None  # too long ago to say anything
    assert set(get_setting(db, f"visit:{u.id}")) == {"last", "before"}  # only times, never an amount


def test_what_happened_in_between(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    real(db, u, "buy", 10, "2", "90")
    monkeypatch.setattr(portfolio, "latest_quotes", lambda *_: {
        "solana": SimpleNamespace(price_eur=110.0, stale=False), "bitcoin": SimpleNamespace(price_eur=1010.0, stale=False)})  # fmt: skip
    src = market({"SOLUSDT": 100.0, "BTCUSDT": 1000.0})
    set_setting(db, f"visit:{u.id}", {"last": (NOW - timedelta(hours=30)).isoformat(), "before": None})
    told(db, u, "Παλιό", 40)
    told(db, u, "ETH: Hack / κλοπή", 20, "critical", "news")
    told(db, u, "ETH: Hack / κλοπή", 19, "critical", "news")
    told(db, u, "Μικρό", 1)
    told(db, u, "Μεσημέρι: 3 αλλαγές", 2, kind="update")
    v = since_visit.view(db, u, src, NOW)
    assert v is not None and v["hours"] == 30.0 and v["told"] == 3 and v["serious"] == 2
    assert [m["title"] for m in v["messages"]] == ["ETH: Hack / κλοπή", "Μικρό"]
    assert v["mine"]["eur"] == "20.00" and v["mine"]["pct"] == 10.0 and v["btc_pct"] == pytest.approx(1.0)


def test_a_version_that_went_in_is_no_news(db: Session, u: User) -> None:
    for v in (updates.running(), "99.0.0"):
        db.add(Notification(user_id=u.id, kind="system", severity="info", dedup_key=f"new_version:{v}", title=f"Νέα έκδοση {v}", body="x", created_at=NOW - timedelta(hours=2)))
    db.commit()
    f = since_visit.facts(db, u, market({"BTCUSDT": 1000.0}), NOW - timedelta(hours=30), NOW)
    assert [m["title"] for m in f["messages"]] == ["Νέα έκδοση 99.0.0"] and f["told"] == 1


def test_an_unknown_old_price_is_named(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    real(db, u, "buy", 10, "1", "5", "unheard-of", "ZZZ")
    monkeypatch.setattr(portfolio, "latest_quotes", lambda *_: {"unheard-of": SimpleNamespace(price_eur=9.0, stale=False)})
    f = since_visit.facts(db, u, market({"BTCUSDT": 1000.0}), NOW - timedelta(hours=30), NOW)
    assert f["mine"]["eur"] is None and f["mine"]["missing"] == ["ZZZ"] and f["btc_pct"] is None


def test_the_assistant_says_it_too(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(db, 0, {"SOL": {"price_eur": 50.0}})
    now = utcnow()
    set_setting(db, f"visit:{u.id}", {"last": (now - timedelta(hours=30)).isoformat(), "before": None})
    db.add(Notification(user_id=u.id, kind="move", severity="warning", dedup_key="a", title="SOL: έσπασε το stop", body="x", created_at=now - timedelta(hours=3)))
    db.commit()
    monkeypatch.setattr(since_visit, "_money", lambda *_: {"mine": {"eur": "-1.50", "pct": -2.0, "missing": [], "coins": []}, "btc_pct": 1.0})
    monkeypatch.setattr(skills, "_recent_news", lambda *_: [])
    text = says(db, u, "τι έγινε όσο έλειπα;")
    assert "SOL: έσπασε το stop" in text and "-1,50 €" in text.replace("−", "-") and "Σάρωση" not in text[:20]
    assert "έσπασε το stop" not in says(db, u, "τι άλλαξε από χθες;")


# ---------------------------------------------------------------- news about a theft that is over


@pytest.mark.parametrize(("title", "flag"), [
    ("Singapore police, Tether recover $3.8M in stolen crypto in 6 hours", "hack_after"),
    ("Paribu puts hot wallet theft at $13.6M as withdrawals resume", "hack_after"),
    ("Mercado Bitcoin Reopens Crypto Withdrawals Six Weeks After Hack", "hack_after"),
    ("Hacker returns stolen funds to Euler", "hack_after"),
    ("KelpDAO exploited for $290M, recovers $5M of user funds", "hack"),
    ("Bitcoin recovers to $90K. Aave hack hits funds", "hack"),
    ("Bybit hacked again as withdrawals resume", "hack"),
    ("Hackers stole $30M from Phemex; team tries to recover funds", "hack"),
    ("Radiant suffers $50M exploit, vows to reimburse users", "hack"),
    ("Bybit confirms $1.4B hack, pledges to refund all affected users", "hack"),
    ("SwissBorg hit by $41M hack, will reimburse affected users", "hack"),
    ("Cetus exploit: $223M stolen, protocol freezes and works to recover funds", "hack"),
    ("Balancer exploit tops $128M as team races to recover stolen crypto", "hack"),
    ("WazirX hack: $230M missing, exchange offers bounty to recover stolen funds", "hack"),
    ("Attacker refuses to return funds after $20M exploit of KiloEx", "hack"),
    ("KiloEx hacker may return stolen funds", "hack"),
    ("TAC bridge suffers 3rd security breach of 2026 as token plunges 88%", "hack"),
])  # fmt: skip
def test_the_end_of_a_theft_is_not_a_new_one(title: str, flag: str) -> None:
    got = [f for f in news.risk_flags(title) if f.startswith("hack")]
    assert got == [flag]
    assert (news.RISK_SEVERITY[flag] == "critical") is (flag == "hack")


def test_a_headline_kept_by_the_version_before_is_read_again() -> None:
    n = SimpleNamespace(title="Hacker returns stolen funds to Euler", summary=None, symbols=["EUL"], flags=["hack"])
    assert news.flags_of(n) == ["hack_after"]  # type: ignore[arg-type]
    n.flags = []
    assert news.flags_of(n) == []  # type: ignore[arg-type]


# ---------------------------------------------------------------- the map


def test_the_map_knows_what_is_the_owners(db: Session, owner_client: TestClient) -> None:
    scan(db, 0, {"SOL": {"price_eur": 50.0}, "ADA": {"price_eur": 1.0}})
    follow(db, db.scalars(select(User)).one(), "ADA")
    assert owner_client.get("/api/market/overview").json()["own"] == ["ada"]
