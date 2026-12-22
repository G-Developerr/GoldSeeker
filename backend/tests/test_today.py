# ruff: noqa: E501
"""0.14: the first screen (steps, goals, streak, coins, ranking)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import (
    AssetAssessment,
    BackupRun,
    NewsItem,
    PaperAccount,
    PaperTrade,
    ResearchCycle,
    User,
    WatchlistItem,
)
from app.services import audit, journal, today
from tests.test_benchmark import account, free_venue, real, trade
from tests.test_journal import tx
from tests.test_phase6 import _user

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def paper_since(db: Session, u: User, days: int) -> PaperAccount:
    acc = account(db, u, 0)
    acc.created_at = NOW - days * DAY
    db.commit()
    return acc


def scan(db: Session, at: datetime, scores: dict[str, int], candidates: int = 0) -> ResearchCycle:
    c = ResearchCycle(trigger="manual", status="completed", engine_version="t", started_at=at, finished_at=at, candidates=candidates, market={"btc_trend": {"state": "below"}})
    db.add(c)
    db.flush()
    # No multi-factor score: a falling market has no candidates.
    for i, (coin, score) in enumerate(scores.items(), 1):
        db.add(AssetAssessment(cycle_id=c.id, coingecko_id=coin, symbol=coin[:3].upper(), name=coin.title(), rank=i, stage="analysed", price_eur=100.0,
                               change_24h_pct=1.0, change_7d_pct=-2.0, price_retrieved_at=at, technical_score=score, status="AVOID"))
    db.commit()
    return c


def test_a_new_owner_gets_first_steps_not_zeros(db: Session) -> None:
    u = _user(db)
    d = today.overview(db, u, NOW)
    links = [s["link"] for s in d["steps"]]
    assert "/finance" in links and "/paper" in links and "/security" in links
    assert d["streak"]["days"] is None and d["coins"] == [] and d["ranking"]["rows"] == []
    assert d["cards"] == {"paper": None, "portfolio": None, "btc": None}
    assert {g["key"]: g["value"] for g in d["goals"]} == {"practice": 0, "decisions": 0, "safety": 0}


def test_goals_follow_the_records(db: Session) -> None:
    u = _user(db)
    paper_since(db, u, 47)
    db.add(BackupRun(kind="backup", trigger="manual", status="ok", started_at=NOW - DAY, finished_at=NOW - DAY))
    audit.record(db, "security.recovery_key_shown", user_id=u.id)
    db.commit()
    g = {x["key"]: x for x in today.goals(db, u, NOW, [])}
    assert (g["practice"]["value"], g["practice"]["target"], g["practice"]["pct"]) == (47, 60, 78) and "13 ημέρες" in g["practice"]["text"]
    assert g["safety"]["value"] == 2 and "Λείπουν: κωδικός 2FA, εγκεκριμένο προφίλ" in g["safety"]["text"]
    assert today.goals(db, u, NOW + 30 * DAY, [])[0]["done"]


def _thought(db: Session, u: User, at: datetime, late: timedelta = timedelta(hours=1)) -> None:
    real(db, u, "buy", 0, "1", "100")
    t = tx(db)
    t.executed_at = at
    db.commit()
    journal.create(db, u, source="real", trade_id=t.id, reasons=["plan"], confidence=2, horizon_days=7, now=at + late)


def test_streak_counts_quiet_days_and_breaks_without_a_thought(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 0, "1", "100")
    tx(db).executed_at = NOW - 90 * DAY  # before the journal was ever used: not held against the owner
    db.commit()
    assert today.streak(db, u, NOW, [])["days"] is None
    _thought(db, u, NOW - 30 * DAY)
    assert today.streak(db, u, NOW, journal.entries(db, u))["days"] == 30
    real(db, u, "buy", 0, "1", "100")
    silent = tx(db)
    silent.executed_at = NOW - 12 * DAY
    db.commit()
    s = today.streak(db, u, NOW, journal.entries(db, u))
    assert (s["days"], s["best"]) == (10, 20)  # it breaks when the 48 hours pass, not at the trade
    journal.create(db, u, source="real", trade_id=silent.id, reasons=["plan"], confidence=2, horizon_days=7, now=NOW - DAY)
    assert today.streak(db, u, NOW, journal.entries(db, u))["days"] == 10  # written too late: it stays broken
    silent.executed_at = NOW - DAY
    db.commit()
    assert today.streak(db, u, NOW, journal.entries(db, u))["days"] == 30


def test_the_streak_says_when_a_trade_still_waits_for_its_thought(db: Session) -> None:
    u = _user(db)
    _thought(db, u, NOW - 30 * DAY)
    real(db, u, "buy", 0, "1", "100")
    tx(db).executed_at = NOW - DAY
    db.commit()
    s = today.streak(db, u, NOW, journal.entries(db, u))
    assert s["days"] == 30 and s["text"].startswith("1 κίνηση περιμένει")


def test_a_stop_that_sold_by_itself_needs_no_thought(db: Session) -> None:
    u = _user(db)
    acc = paper_since(db, u, 40)
    _thought(db, u, NOW - 30 * DAY)
    trade(db, acc, "buy", 0, "1", "100")
    t = db.query(PaperTrade).one()
    t.executed_at, t.reason = NOW - 10 * DAY, "stop"
    db.commit()
    assert today.streak(db, u, NOW, journal.entries(db, u))["days"] == 30


def test_coins_are_the_owners_with_alerts_first_in_words(db: Session) -> None:
    u = _user(db)
    scan(db, NOW - timedelta(hours=1), {"bitcoin": 50, "ethereum": 40, "solana": 70}, candidates=2)
    real(db, u, "buy", 0, "1", "100")
    db.add(WatchlistItem(user_id=u.id, coingecko_id="ethereum", symbol="ETH", name="Ethereum", alert_below_eur=150.0))
    db.add(NewsItem(source="x", url="https://x/1", title="t", published_at=NOW - DAY, fetched_at=NOW - DAY, symbols=["SOL"], flags=["hack"]))
    db.commit()
    d = today.overview(db, u, NOW)
    c = {x["symbol"]: x for x in d["coins"]}
    assert list(c) == ["SOL", "ETH", "BIT"] and c["SOL"]["kinds"] == ["real"] and c["ETH"]["kinds"] == ["watch", "market"]
    assert c["ETH"]["state"] == "alert" and "έπεσε" in c["ETH"]["note"] and c["SOL"]["state"] in ("alert", "warn") and c["SOL"]["note"]
    assert d["steps"][0]["level"] == "urgent" and d["steps"][0]["text"].startswith("ETH")
    assert d["steps"][-1]["level"] == "info" and "2 υποψήφια" in d["steps"][-1]["text"]


def test_ranking_compares_with_a_scan_from_a_week_ago(db: Session) -> None:
    scan(db, NOW - 8 * DAY, {"bitcoin": 80, "ethereum": 70, "solana": 60})
    now = scan(db, NOW, {"bitcoin": 50, "ethereum": 75, "solana": 90, "ripple": 60})
    r = today.ranking(db, now)
    assert [(x["symbol"], x["moved"], x["is_new"]) for x in r["rows"]] == [("SOL", 2, False), ("ETH", 0, False), ("RIP", None, True), ("BIT", -3, False)]
    later = scan(db, NOW + 30 * DAY, {"bitcoin": 50})
    alone = today.ranking(db, later)
    assert alone["compared_at"] is None and alone["rows"][0]["moved"] is None and alone["rows"][0]["is_new"] is False


def test_unknown_prices_stay_unknown(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    real(db, u, "buy", 0, "1", "100")
    d = today.overview(db, u, NOW)
    assert d["coins"][0]["price_eur"] is None and d["cards"]["portfolio"]["value_eur"] is None and d["cards"]["portfolio"]["unrealized_pct"] is None


@pytest.mark.parametrize("path", ["/api/today"])
def test_needs_login(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 401


def test_api(owner_client: TestClient) -> None:
    d = owner_client.get("/api/today").json()
    assert d["steps"] and {g["key"] for g in d["goals"]} >= {"practice", "decisions", "safety"}


def test_the_assistant_answers_from_the_same_facts(owner_client: TestClient, db: Session) -> None:
    from tests.test_agent import _agent_client, _ask

    _agent_client(owner_client)
    todo = _ask(owner_client, "Τι να κάνω σήμερα;")
    assert "1. " in todo["content"] and "Οικονομικό Προφίλ" in todo["content"] and todo["private"] is True
    goals = _ask(owner_client, "Πώς πάνε οι στόχοι μου;")["content"]
    assert "δεν έχει ξεκινήσει" in goals and "Εξάσκηση" in goals and "ποτέ το πόσο συχνά αγοράζεις" in goals


def test_a_missing_amount_is_refused_not_zero(owner_client: TestClient) -> None:
    r = owner_client.put("/api/finance/profile/draft", json={"expenses": [{"label": "ενοίκιο", "category": "housing", "essential": True}]})
    assert r.status_code == 422
