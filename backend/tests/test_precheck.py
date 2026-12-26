# ruff: noqa: E501
"""0.15: «Πριν αγοράσεις», the same check from the assistant, and «Με μια ματιά»."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import (
    AssetAssessment,
    DecisionEntry,
    NewsItem,
    PaperAccount,
    PortfolioTransaction,
    ResearchCycle,
    User,
)
from app.services import agent_nlu as nlu
from app.services import plain, precheck
from app.services.venues import seed_venues
from tests.test_agent import FakeClaude, _agent_client, _ask
from tests.test_phase4 import _buy, _calm, _profile, _user

TECH = {"sufficient_data": True, "price": 110.0, "ema_50": 104.0, "ema_200": 95.0, "atr_pct": 3.0, "rsi_14": 55.0, "max_drawdown_90d_pct": 18.0,
        "invalidation_eur": 92.0, "resistance_eur": 120.0, "flags": []}


def coin(db: Session, **kw: Any) -> AssetAssessment:
    now = utcnow()
    market = {"btc_trend": {"state": kw.pop("btc", "above")}}
    c = ResearchCycle(trigger="manual", status="completed", engine_version="t", started_at=now, finished_at=now, market=market)
    db.add(c)
    db.flush()
    base: dict[str, Any] = dict(
        coingecko_id="sol", symbol="SOL", name="Solana", stage="candidate", reasons=[], price_eur=100.0, price_retrieved_at=now, technical=TECH,
        status="POTENTIAL OPPORTUNITY", evaluation={"vetoes": []}, venue_available=True, candle_pair="SOLUSDT", change_24h_pct=1.0, change_7d_pct=2.0,
    )
    a = AssetAssessment(cycle_id=c.id, **{**base, **kw})
    db.add(a)
    db.commit()
    return a


def ready(db: Session, practice: int = 70) -> User:
    """An owner whose limits allow 300 € a month and who finished the two paper months."""
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _calm(db, "sol")
    db.add(PaperAccount(user_id=u.id, data={"start_eur": "1000", "stops": {}}, created_at=utcnow() - timedelta(days=practice)))
    db.commit()
    return u


def said(r: dict[str, Any], level: str) -> str:
    return " | ".join(p["text"] for p in r["points"] if p["level"] == level)


def test_inside_the_limits_is_never_called_a_buy(db: Session) -> None:
    u = ready(db)
    coin(db)
    r = precheck.check(db, u, "sol", D("30"))
    assert r["verdict"] == "ok" and r["title"] == "Μέσα στα όριά σου", r["points"]
    assert "Δεν σημαίνει ότι θα ανέβει" in r["text"]
    assert r["numbers"]["known"] and D(r["numbers"]["at_stop_eur"]) < 0 < D(r["numbers"]["at_target_eur"])
    assert r["quantity"] == pytest.approx(0.3)


def test_over_the_limit_says_how_much_and_what_holds_it(db: Session) -> None:
    u = ready(db)
    coin(db)
    r = precheck.check(db, u, "sol", D("200"))
    assert r["verdict"] == "no" and D(r["allowed_eur"]) < 200
    assert "Ζητάς 200,00 €" in said(r, "stop") and "Το κρατάει" in said(r, "stop")


def test_no_profile_and_unknown_coin(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    with pytest.raises(precheck.PrecheckError):
        precheck.check(db, u, "sol", D("50"))
    coin(db)
    r = precheck.check(db, u, "sol", D("50"))
    assert r["verdict"] == "no" and r["allowed_eur"] == "0.00"
    assert "Κέρδος/ρίσκο" in said(r, "ok") and "Απόσταση stop 8,0%" in said(r, "ok")  # known without a profile too


def test_unchecked_vetoes_are_not_reported_as_clean(db: Session) -> None:
    u = ready(db)
    coin(db, stage="analysed", evaluation=None, status="HOLD / MONITOR", reasons=["btc_below_ema200"], btc="below")
    r = precheck.check(db, u, "sol", D("30"))
    assert r["verdict"] == "careful" and "σοβαρό ρίσκο" not in said(r, "ok")
    assert "δική σου ιδέα" in said(r, "warn") and "Το Bitcoin είναι κάτω" in said(r, "warn")


def test_a_filtered_coin_and_a_veto_stop_it(db: Session) -> None:
    u = ready(db)
    coin(db, stage="filtered", technical=None, evaluation=None, status=None, reasons=["market_cap_too_small"])
    r = precheck.check(db, u, "sol", D("30"))
    assert r["verdict"] == "no" and "Πολύ μικρή κεφαλαιοποίηση" in said(r, "stop")
    coin(db, evaluation={"vetoes": ["critical_news:hack"]})
    assert "Σοβαρό ρίσκο" in said(precheck.check(db, u, "sol", D("30")), "stop")


def test_critical_news_stops_a_coin_but_only_warns_for_bitcoin(db: Session) -> None:
    u = ready(db)
    coin(db)
    coin(db, coingecko_id="bitcoin", symbol="BTC", name="Bitcoin")
    now = utcnow()
    db.add(NewsItem(source="coindesk", url="https://x.test/1", title="Solana and Bitcoin wallets hacked", published_at=now, fetched_at=now, symbols=["SOL", "BTC"], flags=["hack"]))
    db.commit()
    assert precheck.check(db, u, "sol", D("20"))["verdict"] == "no"
    btc = precheck.check(db, u, "bitcoin", D("20"))
    assert btc["verdict"] == "careful" and "wallets hacked" in said(btc, "warn")


def test_the_owners_own_history(db: Session) -> None:
    u = ready(db, practice=10)
    coin(db, change_7d_pct=45.0)
    _buy(db, u, "SOL", "0.1", "150", days_ago=40)
    db.add(DecisionEntry(user_id=u.id, source="idea", action="skip", symbol="SOL", coingecko_id="sol", decided_at=utcnow() - timedelta(days=3), horizon_days=30,
                         data={"reasons": ["other"], "confidence": 2, "text": "πολύ ακριβό"}))
    db.commit()
    warn = said(precheck.check(db, u, "sol", D("20")), "warn")
    assert "45,0% σε 7 ημέρες" in warn and "μέση τιμή 150,00 €" in warn
    assert "«πολύ ακριβό»" in warn and "ημέρα 10 από τις 60" in warn


def test_api_stores_nothing_and_needs_a_login(client: TestClient, db: Session) -> None:
    assert client.post("/api/check", json={"coingecko_id": "sol", "amount_eur": "50"}).status_code == 401


def test_api(owner_client: TestClient, db: Session) -> None:
    coin(db)
    r = owner_client.post("/api/check", json={"coingecko_id": "sol", "amount_eur": "50"})
    assert r.status_code == 200 and r.json()["verdict"] == "no"
    assert owner_client.post("/api/check", json={"coingecko_id": "nope", "amount_eur": "50"}).status_code == 404
    for bad in ("0", "-5", "1000001", "abc"):
        assert owner_client.post("/api/check", json={"coingecko_id": "sol", "amount_eur": bad}).status_code == 422
    assert db.query(PortfolioTransaction).count() == 0
    glance = owner_client.get("/api/research/assets/sol").json()["glance"]
    assert glance and {"tone", "text"} == set(glance[0])


# ---------------------------------------------------------------- the assistant

COINS = [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("ETH", "Ethereum", 2), nlu.Coin("SOL", "Solana", 5), nlu.Coin("ADA", "Cardano", 9)]


@pytest.mark.parametrize("q", [
    "Να αγοράσω SOL;", "να βαλω 50 ευρω στο sol", "Αξίζει να πάρω ETH τώρα;", "na agoraso solana;", "Λέω να βάλω 100€ στο bitcoin, τι λες;",
    "Είναι καλή στιγμή να μπω στο ETH;", "Θα πάρω bitcoin σήμερα", "should i buy solana?", "Θέλω να αγοράσω 0,5 SOL",
])  # fmt: skip
def test_a_decision_to_buy_is_checked(q: str) -> None:
    p = nlu.understand(q, [], COINS)
    assert p.intents == ["check"] and len(p.coins) == 1 and p.private


@pytest.mark.parametrize(("q", "want"), [
    ("Πόσα να βάλω στο SOL;", "limits"), ("Πού να μπω στο SOL;", "levels"), ("Που να βάλω stop στο ETH;", "levels"), ("Τι να αγοράσω;", "candidates"),
    ("Αν βάλω 100 στο SOL και πέσει 10%;", "scenario"), ("Αν βάλω 100 ευρώ στο SOL τι κερδίζω;", "scenario"), ("Να αγοράσω BTC ή ETH;", "compare"),
    ("Να πουλήσω το SOL;", "own"), ("Βάλε το SOL στη λίστα μου", "watchlist"), ("Γιατί να αγοράσω ETH;", "asset"), ("Αγόρασε μου 1 BTC", "order"),
])  # fmt: skip
def test_other_questions_keep_their_topic(q: str, want: str) -> None:
    assert nlu.understand(q, [], COINS).intents[0] == want


def test_follow_ups_keep_checking() -> None:
    p = nlu.understand("και το ETH;", ["Να βάλω 50€ στο SOL;"], COINS)
    assert p.intents == ["check"] and p.coins == ["ETH"] and p.amount_eur == 50
    p = nlu.understand("να το αγοράσω;", ["Πώς πάει το SOL;"], COINS)
    assert p.intents == ["check"] and p.coins == ["SOL"]
    p = nlu.understand("με 100 ευρώ;", ["Να αγοράσω SOL;"], COINS)
    assert p.intents == ["check"] and p.coins == ["SOL"] and p.amount_eur == 100


def test_the_assistant_answers_from_the_same_check_and_keeps_it_private(owner_client: TestClient, db: Session) -> None:
    c = _agent_client(owner_client)
    coin(db)
    a = _ask(c, "Να βάλω 50 ευρώ στο SOL;")
    assert a["content"].startswith("SOL με 50,00 €: Όχι τώρα.") and "Δεν είναι πρόταση αγοράς" in a["content"]
    assert a["links"][0]["href"] == "/check?coin=sol" and a["brain"] == "local"
    assert "Δεν είπες ποσό" in _ask(c, "Να αγοράσω SOL;")["content"]
    assert FakeClaude.calls == []


# ---------------------------------------------------------------- at a glance


def test_glance_is_plain_and_says_nothing_about_missing_numbers() -> None:
    def g(**kw: Any) -> list[dict[str, str]]:
        return plain.glance(AssetAssessment(coingecko_id="sol", symbol="SOL", name="Sol", **{"stage": "analysed", "reasons": [], "status": "AVOID", "technical": TECH, **kw}))

    up = " ".join(x["text"] for x in g())
    assert "ανοδική" in up and "16% πάνω" in up and "97 ή 103" in up
    down = " ".join(x["text"] for x in g(technical={**TECH, "price": 90.0}))
    assert "πτωτική" in down
    assert len(g(technical={"sufficient_data": True})) == 1  # only the status
    assert "λίγο ιστορικό" in g(technical={"sufficient_data": False})[-1]["text"]
    out = g(stage="filtered", status=None, technical=None, reasons=["stablecoin"])
    assert len(out) == 1 and "Stablecoin" in out[0]["text"]
