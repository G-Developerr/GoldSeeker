# ruff: noqa: E501
"""0.11: the assistant's weekly review, and opening backups made by an older version."""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api import learning as learning_api
from app.models import (
    Notification,
    ResearchCycle,
    SignalLedgerEntry,
    SignalOutcome,
    SpendLedgerEntry,
    User,
    WeeklyReview,
)
from app.services import agent_nlu as nlu
from app.services import automation, backups, jobs, paper, weekly
from tests.test_agent import _agent_client, _ask
from tests.test_benchmark import account, free_venue, market, real, trade
from tests.test_phase5 import Fakes
from tests.test_phase6 import FakePrices, _asset, _signal, _user

# Sunday 20 December 2026, 19:00 in Athens = 17:00 UTC
END = datetime(2026, 12, 20, 17, 0, tzinfo=UTC)
START = END - timedelta(days=7)


@pytest.fixture(autouse=True)
def _no_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(automation, "_last_weekly", None)


def owner(db: Session) -> User:
    u = _user(db)
    u.created_at = END - timedelta(days=60)
    db.commit()
    return u


def flat(**prices: Any) -> FakePrices:
    src = market({"BTCUSDT": 100.0, "ETHUSDT": 100.0, "SOLUSDT": 100.0, **prices})
    src.prices = {"BTCUSDT": 100.0, "EURUSDT": 1.0}
    return src


def factory(src: Any) -> Callable[[], Any]:
    return lambda: (src, lambda: None)


def section(data: dict[str, Any], key: str) -> str:
    return " ".join(ln for s in data["sections"] if s["key"] == key for ln in s["lines"])


# ---------------------------------------------------------------- when


def test_week_closes_on_sunday_evening_in_athens(db: Session) -> None:
    assert weekly.last_due(db, END) == (date(2026, 12, 20), END)
    assert weekly.last_due(db, END - timedelta(minutes=1))[0] == date(2026, 12, 13)
    assert weekly.last_due(db, END + timedelta(days=3))[0] == date(2026, 12, 20)
    assert weekly.next_due(db, END + timedelta(days=3)) == END + timedelta(days=7)
    weekly.set_review_hour(db, 9)
    assert weekly.last_due(db, END)[1] == datetime(2026, 12, 20, 7, 0, tzinfo=UTC)
    # summer time: 19:00 in Athens is 16:00 UTC
    weekly.set_review_hour(db, 19)
    assert weekly.last_due(db, datetime(2026, 7, 6, tzinfo=UTC)) == (date(2026, 7, 5), datetime(2026, 7, 5, 16, 0, tzinfo=UTC))
    with pytest.raises(ValueError):
        weekly.set_review_hour(db, 24)


def test_written_once_also_when_the_app_was_closed(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = owner(db)
    fakes = Fakes()
    late = END + timedelta(days=2)  # opened again on Tuesday: the same week, once
    assert automation.run_weekly(db, late, factory(flat()), fakes) == 1
    monkeypatch.setattr(automation, "_last_weekly", None)
    assert automation.run_weekly(db, late + timedelta(hours=1), factory(flat()), fakes) is jobs.SKIPPED
    r = db.scalars(select(WeeklyReview)).one()
    assert r.user_id == u.id and r.week_end == date(2026, 12, 20)
    assert r.data["start"] == START.isoformat() and r.data["end"] == END.isoformat()
    assert db.scalar(select(func.count()).select_from(Notification).where(Notification.kind == "weekly")) == 1


def test_new_owner_gets_no_review_of_the_past(db: Session) -> None:
    u = owner(db)
    u.created_at = END + timedelta(hours=1)
    db.commit()
    assert automation.run_weekly(db, END + timedelta(hours=2), factory(flat()), Fakes()) is jobs.SKIPPED


def test_waits_for_prices_then_says_they_are_missing(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    owner(db)
    off = factory(FakePrices({}))
    assert automation.run_weekly(db, END + timedelta(hours=1), off, Fakes()) is jobs.SKIPPED
    monkeypatch.setattr(automation, "_last_weekly", None)
    assert automation.run_weekly(db, END + timedelta(hours=25), off, Fakes()) == 1
    r = db.scalars(select(WeeklyReview)).one()
    assert "δεν ήταν διαθέσιμες" in section(r.data, "market") and r.data["headline"].startswith("Άγνωστη")


# ---------------------------------------------------------------- what


def test_market_research_and_signal_results(db: Session) -> None:
    u = owner(db)
    old = _signal(db, at=START - timedelta(days=3), cg="ethereum", sym="ETH", pair="ETHUSDT")
    _signal(db, at=START + timedelta(days=1))
    for i, status in enumerate(("completed", "failed")):
        at = END - timedelta(hours=5 - i)
        db.add(ResearchCycle(trigger="scheduled", status=status, started_at=at, finished_at=at, heartbeat_at=at, engine_version="3",
                             market={"regime": "neutral", "btc_trend": {"state": "below"}} if status == "completed" else {}))
    db.add(SignalOutcome(signal_id=old.id, horizon_days=7, status="done", window_end=END - timedelta(days=3), return_eur_pct=6.0,
                         btc_return_eur_pct=2.0, return_pct=6.0, evaluated_at=END, engine_version="1"))
    db.commit()
    src = flat(BTCUSDT=lambda t: 100.0 if t <= START + timedelta(hours=1) else 110.0)
    d = weekly.compose(db, u, src, START, END)
    assert "Bitcoin +10,0%, Ethereum 0% σε ευρώ" in section(d, "market") and "κάτω από τον μέσο όρο των 200 ημερών" in section(d, "market")
    research = section(d, "research")
    assert "Έκανα 3 σαρώσεις, 1 απέτυχε" in research and "1 νέο σήμα: SOL" in research
    results = section(d, "results")
    assert "έκλεισαν 7 ημέρες: 1, κερδοφόρα 1, μέση απόδοση +6,0%, +4,0% σε σχέση με το Bitcoin" in results and "λίγα για συμπεράσματα" in results
    assert d["headline"] == "Bitcoin +10,0% · 1 νέο σήμα"
    assert any("κλειστός" in t["text"] for t in d["todo"])


def test_no_scan_is_not_reported_as_no_signal(db: Session) -> None:
    u = owner(db)
    d = weekly.compose(db, u, flat(), START, END)
    assert "Δεν έγινε καμία σάρωση" in section(d, "research") and "φίλτρα" not in section(d, "research")
    assert d["headline"] == "Bitcoin 0% · καμία σάρωση"


def test_paper_week_against_the_monthly_purchase(db: Session) -> None:
    u = owner(db)
    free_venue(db)
    acc = account(db, u, 0, dca={"monthly_eur": "1000", "btc_pct": 100})
    acc.created_at = END - timedelta(days=20)
    db.commit()
    trade(db, acc, "buy", 10, "5", "100")
    rise = START + timedelta(days=2)
    src = flat(SOLUSDT=lambda t: 100.0 if t < rise else 120.0, BTCUSDT=lambda t: 100.0 if t < rise else 95.0)
    d = weekly.compose(db, u, src, START, END)
    text_ = section(d, "paper")
    assert "Αποτέλεσμα εβδομάδας: +100,00 € (+10,0%)" in text_ and "στο ίδιο διάστημα: -50,00 €" in text_
    assert "Καμία εικονική κίνηση" in text_ and "Από την αρχή: εσύ +10,0%, η σταθερή αγορά BTC/ETH -5,0%" in text_
    assert any("χωρίς stop: SOL" in t["text"] for t in d["todo"])


def test_account_opened_during_the_week_counts_from_its_opening(db: Session) -> None:
    u = owner(db)
    free_venue(db)
    acc = account(db, u, 0)
    acc.created_at = END - timedelta(days=2)
    db.commit()
    d = weekly.compose(db, u, flat(), START, END)
    assert "Αποτέλεσμα εβδομάδας: 0,00 € (0%)" in section(d, "paper")


def test_money_added_to_the_real_portfolio_is_not_a_gain(db: Session) -> None:
    u = owner(db)
    free_venue(db)
    _asset(db)
    real(db, u, "buy", 20, "1", "100")
    real(db, u, "buy", 3, "1", "100")
    src = flat(SOLUSDT=lambda t: 100.0 if t < END - timedelta(days=1) else 110.0)
    d = weekly.compose(db, u, src, START, END)
    text_ = section(d, "portfolio")
    assert "+20,00 € (+10,0%)" in text_ and "Κατέγραψες αγορές 100,00 €" in text_
    assert "χαρτοφυλάκιο +10,0%" in d["headline"]


def test_unknown_fees_mean_unknown_result(db: Session) -> None:
    u = owner(db)
    v = free_venue(db)
    v.flat_fee_pct = None
    acc = account(db, u, 0)
    acc.created_at = END - timedelta(days=20)
    db.commit()
    text_ = section(weekly.compose(db, u, flat(), START, END), "paper")
    assert "δεν υπολογίστηκε" in text_ and "€" not in text_


def test_spend_is_reported(db: Session) -> None:
    u = owner(db)
    assert section(weekly.compose(db, u, flat(), START, END), "spend") == "Δεν ξοδεύτηκε τίποτα."
    db.add(SpendLedgerEntry(provider_key="x", amount_eur=D("0.0123"), description="t", created_at=END - timedelta(days=1)))
    db.commit()
    assert "€" in section(weekly.compose(db, u, flat(), START, END), "spend")


# ---------------------------------------------------------------- privacy


def test_stored_encrypted_and_message_without_results(db: Session) -> None:
    u = owner(db)
    free_venue(db)
    _asset(db)
    real(db, u, "buy", 20, "1", "100")
    fakes = Fakes()
    automation.run_weekly(db, END, factory(flat(SOLUSDT=lambda t: 100.0 if t < END - timedelta(days=1) else 137.0)), fakes)
    raw = db.execute(text("SELECT data FROM weekly_reviews")).scalar()
    assert "sections" not in str(raw) and "χαρτοφυλάκιο" not in str(raw)
    n = db.scalars(select(Notification).where(Notification.kind == "weekly")).one()
    assert n.link == "/weekly" and "€" not in n.body and "37" not in n.title + n.body and "SOL" not in n.body


# ---------------------------------------------------------------- API


def test_weekly_api(owner_client: TestClient, db: Session) -> None:
    c = owner_client
    c.app.dependency_overrides[learning_api.get_price_factory] = lambda: factory(flat())  # type: ignore[attr-defined]
    got = c.get("/api/weekly").json()
    assert got["review"] is None and got["weeks"] == [] and got["hour"] == 19 and got["next_at"]
    assert c.get("/api/weekly?week=2026-01-04").status_code == 404
    p = c.get("/api/weekly/preview").json()
    assert {s["key"] for s in p["sections"]} >= {"market", "research", "paper", "spend"} and p["todo"]
    assert db.scalar(select(func.count()).select_from(WeeklyReview)) == 0  # a preview is not stored
    assert c.put("/api/notifications/settings", json={"weekly_review_hour": 21}).json()["weekly_review_hour"] == 21
    assert c.put("/api/notifications/settings", json={"weekly_review_hour": 24}).status_code == 422
    u = db.scalars(select(User)).one()
    u.created_at = END - timedelta(days=30)
    db.commit()
    weekly.write(db, u, flat(), date(2026, 12, 20), END, END)
    got = c.get("/api/weekly?week=2026-12-20").json()
    assert got["review"]["week_end"] == "2026-12-20" and got["weeks"] == ["2026-12-20"] and got["review"]["headline"]


def test_weekly_needs_login(client: TestClient) -> None:
    assert client.get("/api/weekly").status_code == 401
    assert client.get("/api/weekly/preview").status_code == 401


# ---------------------------------------------------------------- the assistant


@pytest.mark.parametrize(("question", "intent"), [
    ("Τελικά κερδίζω κάτι παραπάνω από το να αγόραζα Bitcoin κάθε μήνα;", "dca"),
    ("παω καλυτερα απο το dca;", "dca"),
    ("ειμαι πισω απο τη σταθερη αγορα;", "dca"),
    ("τι έγινε στη βδομάδα που μας πέρασε;", "weekly"),
    ("πως κυλησε η εβδομαδα;", "weekly"),
    ("apologismos vdomadas", "weekly"),
    ("Τι είναι το DCA;", "concept"),
    ("νεα της εβδομαδας", "news"),
    ("πόσα μπορώ να βάζω κάθε μήνα;", "limits"),
    ("ποια έπεσαν πιο πολύ την εβδομάδα", "screen"),
    ("πόσο ανέβηκε το ETH αυτή την εβδομάδα", "price"),
])
def test_assistant_knows_the_new_questions(question: str, intent: str) -> None:
    coins = [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("ETH", "Ethereum", 2)]
    assert nlu.understand(question, [], coins).intents == [intent]


def test_assistant_answers_from_the_review_and_the_comparison(owner_client: TestClient, db: Session) -> None:
    c = _agent_client(owner_client)
    assert "Δεν υπάρχει κάτι να συγκρίνω" in _ask(c, "Νικάμε το DCA;")["content"]
    assert "Οι τελευταίες 7 ημέρες μέχρι τώρα" in _ask(c, "Πώς πήγε η εβδομάδα μου;")["content"]
    u = db.scalars(select(User)).one()
    free_venue(db)
    account(db, u, 0).created_at = datetime.now(UTC) - timedelta(days=9)
    db.commit()
    db.add(WeeklyReview(user_id=u.id, week_end=date(2026, 12, 20), engine_version="1",
                        data=weekly.compose(db, u, flat(), START, END)))
    db.commit()
    a = _ask(c, "Κάνε μου ανασκόπηση της εβδομάδας")
    assert "Η εβδομάδα έως Κυριακή 20/12" in a["content"] and "Paper trading" in a["content"] and a["private"] is True
    assert a["links"][0]["href"] == "/weekly"
    a = _ask(c, "Κερδίζουμε το DCA;")
    assert a["private"] is True and "Εικονικός λογαριασμός, 9 ημέρες" in a["content"]
    assert "εβδομαδιαία ανασκόπηση" in _ask(c, "Πότε είναι η επόμενη σάρωση;")["content"]


# ---------------------------------------------------------------- backups of older versions


def _made_by(db: Session, revision: str, drop: tuple[str, ...] = ()) -> bytes:
    data = backups.dump(db)
    db.rollback()
    data["alembic"], data["app_version"] = revision, "0.10.0"
    for name in drop:
        data["tables"].pop(name)
        data["counts"].pop(name)
    return backups.encrypt_blob(gzip.compress(json.dumps(data).encode()))


def test_backup_of_an_older_version_opens(db: Session) -> None:
    u = owner(db)
    free_venue(db)
    acc = account(db, u, 5)
    trade(db, acc, "buy", 3, "2", "50")
    _signal(db)
    blob = _made_by(db, "0010", ("weekly_reviews", "decision_entries", "improvement_requests", "monthly_actuals", "assessment_archives", "market_pictures", "wallets", "reminders"))
    data, res = backups.verify(blob)
    assert data["alembic"] == "0017" and data["app_version"] == "0.10.0" and data["counts"]["weekly_reviews"] == 0 and res.rows > 0
    db.add(WeeklyReview(user_id=u.id, week_end=date(2026, 12, 20), data={"x": 1}, engine_version="1"))
    db.execute(text("DELETE FROM paper_trades"))
    db.commit()
    backups.restore(db, blob)
    assert db.scalar(select(func.count()).select_from(WeeklyReview)) == 0
    back = paper.active_account(db, db.scalars(select(User)).one())
    assert back is not None and [t.data["quantity"] for t in paper.trades(db, back)] == ["2"]
    assert db.scalar(select(func.count()).select_from(SignalLedgerEntry)) == 1


def test_backup_of_a_newer_version_is_refused(db: Session) -> None:
    owner(db)
    with pytest.raises(backups.BackupError, match="νεότερη"):
        backups.verify(_made_by(db, "9999"))
