# ruff: noqa: E501
"""0.32: the assistant on a sale before it is made, reminders, the calendar and the owner's own past."""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import month_key
from app.models import AgentMessage, MonthlyActual, NewsItem, Notification, User
from app.services import agent, agent_ahead, events, guard, reminders, rule
from app.services import agent_nlu as nlu
from app.services import agent_skills as skills
from tests.test_agent_review_031 import COINS, Live, ask, keep, says
from tests.test_benchmark import free_venue
from tests.test_benchmark import lately as real
from tests.test_digest import headline, scan
from tests.test_phase6 import _user

REAL_CALENDAR = events.scheduled


@pytest.fixture
def u(db: Session) -> User:
    guard.reset()
    free_venue(db)
    u = _user(db)
    scan(db, 0, {"BTC": {"price_eur": 45000.0, "change_7d_pct": -4.0}, "SOL": {"price_eur": 60.0, "change_7d_pct": -1.0}, "ETH": {"price_eur": 1500.0, "change_7d_pct": -9.0}})
    real(db, u, "buy", 60, "1", "50", "sol", "SOL")
    real(db, u, "buy", 40, "1", "100", "sol", "SOL")
    real(db, u, "buy", 40, "0.1", "2000", "eth", "ETH")
    return u


@pytest.mark.parametrize(("q", "intent", "about"), [
    ("πόσα θα πάρω αν πουλήσω τα μισά;", "own", "sale"), ("αν πουλήσω 20€ από το BTC;", "own", "sale"), ("αν πουλούσα το ETH πόσα μένουν;", "own", "sale"), ("αν πουλήσω το SOL στα 200 πόσα θα κερδίσω;", "own", "at"),
    ("αν τα πουλήσω όλα τώρα πόσα παίρνω;", "own", "sell_all"), ("τι φόρο θα πληρώσω αν πουλήσω;", "tell", "tax"), ("να πουλήσω τα μισά;", "own", "keep"),
    ("πότε έχει Fed;", "tell", "events"), ("πότε βγαίνει ο πληθωρισμός;", "tell", "events"), ("πότε λήγουν τα options;", "tell", "events"), ("τι είναι ο πληθωρισμός;", "tell", "macro"),
    ("τι πρέπει να προσέξω αυτή την εβδομάδα;", "tell", "ahead"), ("τι έχουμε την επόμενη εβδομάδα;", "tell", "ahead"), ("τι βρήκες αυτή την εβδομάδα;", "candidates", None), ("πώς πήγε η εβδομάδα μου;", "weekly", None),
    ("ποιος μήνας μου ήταν ο καλύτερος;", "own", "months"), ("ποια ήταν η χειρότερη πώλησή μου;", "own", "best_sale"), ("πόσες φορές έσπασε το stop μου;", "tell", "broke"), ("ποιο νόμισμα έχω πιο πολύ καιρό;", "own", "since"),
    ("πόσα έβαλα στην άκρη αυτόν τον μήνα;", "own", "saved"), ("πόσες μέρες είμαστε κάτω από τον ema200;", "tell", "trend_days"), ("πότε θα αλλάξει η τάση;", "btc_trend", None), ("πες μου όταν αλλάξει η τάση", "tell", "trend_told"),
    ("ποιο έπεσε λιγότερο από το bitcoin;", "tell", "stronger"), ("ποια νομίσματα αντέχουν στην πτώση;", "tell", "stronger"), ("ποιο έχει την καλύτερη ομάδα;", "tell", "team"),
    ("τι με ρώτησες τελευταία;", "tell", "talk"), ("κάνε μου μια περίληψη", "tell", "brief"), ("πες μου με μια πρόταση πώς πάω", "tell", "one_line"), ("σημείωσε ότι φοβάμαι την πτώση", "tell", "note"), ("έχει γίνει κάποιο hack αυτή την εβδομάδα;", "news", None),
    ("ποιες υπενθυμίσεις έχω;", "tell", "reminders"), ("θύμισέ μου αύριο να δω το ETH", "tell", "remind"), ("να μου υπενθυμίσεις το βράδυ να πληρώσω το ρεύμα", "tell", "remind"), ("βάλε μου υπενθύμιση για αύριο", "tell", "remind"),
    ("θύμισέ μου τι είναι το stop", "concept", "stop"), ("θύμισέ μου πόσα έβαλα στο ETH", "own", "put"), ("θύμισέ μου όταν το SOL πάει 200", "watchlist", None), ("μη μου θυμίζεις τίποτα", "other", None),
    ("μπορείς να μου θυμίσεις όταν το SOL πάει 200;", "watchlist", None), ("βάλε υπενθύμιση όταν το SOL πάει στα 200", "watchlist", None), ("όταν το SOL φτάσει 200 θύμισέ μου", "watchlist", None), ("θύμισέ μου να δω αν ανέβηκε το SOL", "tell", "remind"),
    ("θύμισέ μου τα όριά μου", "limits", None), ("θύμισέ μου το stop του SOL", "levels", None), ("θύμισέ μου το ραντεβού με τον λογιστή", "tell", "remind"), ("μην ξεχάσεις να μου θυμίσεις αύριο το SOL", "tell", "remind"), ("δεν θέλω υπενθύμιση", "tell", "reminders"),
    ("αν πουλήσω τα 3/4 του SOL;", "own", "sale"), ("αν πουλήσω το SOL στις 5 Ιανουαρίου;", "own", "sale"), ("αν πουλήσω όταν ανέβει 20% το SOL;", "scenario", None), ("αν πουλήσω SOL με 10% κέρδος;", "scenario", None), ("αν πουλήσω 3 νομίσματα τι γίνεται;", "own", "sell_all"),
    ("ποια έχει ανέβει περισσότερο αυτή την εβδομάδα;", "screen", None), ("τι έχει γίνει αυτή την εβδομάδα;", "weekly", None), ("τι έρχεται αυτή την εβδομάδα;", "tell", "ahead"),
    ("γράψε μου πώς πάει το SOL", "asset", None), ("γράψε ότι πούλησα 1 SOL στα 80", "tell", "note"), ("πες μου σύντομα τι είναι το stop", "concept", None), ("δώσε μου μια περίληψη του χαρτοφυλακίου μου", "portfolio", None),
])  # fmt: skip
def test_which_question(q: str, intent: str, about: str | None) -> None:
    p = ask(q)
    assert (p.intents[0], p.about if intent in ("own", "tell") else about) == (intent, about)


def test_what_was_said_before_is_used_only_where_it_fits() -> None:
    assert ask("κι αν πουλήσω τα μισά;", "τι κάνει το SOL;").coins == ["SOL"]
    assert ask("ποιο λάθος κάνω συχνά;", "τι κάνει το SOL;").coins == []
    assert ask("αύριο το πρωί", "θύμισέ μου να αλλάξω κωδικό").wish == "θύμισέ μου να αλλάξω κωδικό αύριο το πρωί"
    assert ask("αύριο το πρωί", "θύμισέ μου απόψε να αλλάξω κωδικό").wish == ""  # it had its time
    assert ask("πώς πάει η αγορά;", "θύμισέ μου να αλλάξω κωδικό").about != "remind"


def test_a_sale_is_counted_and_never_proposed(db: Session, u: User) -> None:
    half = says(db, u, "πόσα θα πάρω αν πουλήσω το μισό SOL;")
    assert "θα πάρεις περίπου 60,00 €" in half and "κοστίσει 75,00 €" in half and "όχι πρόταση" in half
    all_of_them = says(db, u, "πόσα θα πάρω αν πουλήσω τα μισά;")
    assert "περίπου 135,00 €" in all_of_them and "• ETH: 75,00 €" in all_of_them
    assert says(db, u, "αν πουλήσω 0,5 SOL;").startswith("Αν πουλήσεις 0,5 SOL")
    none = says(db, u, "αν πουλήσω το BTC;")
    assert "Δεν έχεις BTC" in none and "υπολογισμός" not in none
    assert says(db, u, "αν πουλήσω 20€;").startswith("Από ποιο νόμισμα;")


@pytest.mark.parametrize(("q", "first"), [
    ("αν πουλήσω τα 3/4 του SOL;", "Αν πουλήσεις 1,5 SOL (75% από όσα έχεις)"), ("αν πουλήσω τα δύο τρίτα του SOL;", "Αν πουλήσεις 1,333333 SOL"), ("αν πουλήσω ένα SOL;", "Αν πουλήσεις 1 SOL (50%"),
    ("αν πουλήσω 1/2 SOL;", "Αν πουλήσεις 0,5 SOL"), ("αν πουλήσω 1,5 SOL;", "Αν πουλήσεις 1,5 SOL"), ("αν πουλήσω 1,5 από το SOL;", "Δεν κατάλαβα το 1,5"), ("αν πουλήσω 50 δολάρια SOL;", "Το είπες σε δολάρια"),
    ("αν πουλήσω 150% του SOL;", "Το ποσοστό είναι από 1 έως 100"), ("πόσα θα είχα αν πουλούσα το SOL πριν έναν μήνα;", "Για παλιότερη τιμή δεν κάνω"), ("αν πουλήσω 1 SOL και 0,05 ETH;", "Αν πουλήσεις 1 SOL (50%"),
])  # fmt: skip
def test_how_much_is_understood_or_asked_never_guessed(db: Session, u: User, q: str, first: str) -> None:
    assert says(db, u, q).startswith(first), says(db, u, q)


def test_a_part_at_a_price(db: Session, u: User) -> None:
    said = says(db, u, "αν πουλήσω 1 SOL στα 200;")
    assert "Για 1 SOL, με κόστος 75,00 €" in said and "θα έπαιρνες 200,00 €" in said and "+125,00 €" in said
    assert "θα έπαιρνες 400,00 €" in says(db, u, "αν πουλήσω το SOL στα 200;")


def test_old_prices_are_said_for_all_of_them(db: Session, u: User) -> None:
    scan(db, 40, {"SOL": {"price_eur": 60.0}, "ETH": {"price_eur": 1500.0}})
    assert "Η τιμή είναι παλιά για" in says(db, u, "αν πουλήσω τα μισά;")


def test_a_monthly_reminder_says_what_it_cannot_repeat(db: Session, u: User) -> None:
    assert "Αυτή την επανάληψη δεν την έχω" in says(db, u, "θύμισέ μου κάθε Δευτέρα και Πέμπτη να δω τα stop")


def test_the_answers_load_in_any_order() -> None:
    for name in ("agent_answers", "agent_ahead", "agent_skills", "said_time"):
        subprocess.run([sys.executable, "-c", f"import app.services.{name}"], check=True, timeout=60)  # noqa: S603 - our own modules


def test_a_reminder_is_prepared_and_the_owner_saves_it(owner_client: TestClient, db: Session) -> None:
    def chat(q: str) -> dict[str, Any]:
        return owner_client.post("/api/agent/chat", json={"message": q}).json()["answer"]

    a = chat("θύμισέ μου αύριο στις 18:00 να δω το ETH")
    assert a["remind"] and a["private"] and "«να δω το ETH» αύριο στις 18:00" in a["content"]
    assert owner_client.get("/api/reminders").json()["items"] == []  # nothing by itself
    w = owner_client.post("/api/reminders/read", json={"message_id": a["id"]}).json()
    assert w["text"] == "να δω το ETH" and not w["saved"] and not w["past"]
    assert owner_client.post("/api/reminders", json={"due_at": w["due_at"], "text": "να δω το ETH και το BTC", "message_id": a["id"]}).status_code == 200
    assert owner_client.post("/api/reminders/read", json={"message_id": a["id"]}).json()["saved"]
    assert "να δω το ETH και το BTC (αύριο στις 18:00)" in chat("ποιες υπενθυμίσεις έχω;")["content"]
    b = chat("πώς πάει η αγορά;")
    assert not b["remind"] and owner_client.post("/api/reminders/read", json={"message_id": b["id"]}).status_code == 404


def test_links_and_next_questions_of_private_answers_are_encrypted(db: Session, u: User) -> None:
    agent.chat(db, u, "πόσα έβαλα στο SOL;", live_factory=Live)  # type: ignore[arg-type]
    row = db.query(AgentMessage).order_by(AgentMessage.id.desc()).first()
    assert row is not None and row.private and "SOL" in str(row.extra["ask"])
    assert not re.search(r"\bSOL\b", str(db.execute(text("SELECT content, meta, secret, secret_meta FROM agent_messages")).all()))
    old = AgentMessage(role="agent", content="", secret="x", private=True, meta={"links": [], "ask": ["Πόσα έβαλα στο SOL;"]})
    db.add(old)
    db.commit()
    agent.hide_own_money(db)
    assert old.meta is None and old.extra["ask"] == ["Πόσα έβαλα στο SOL;"]


def test_the_calendar_and_the_week(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "δεν έχω" in says(db, u, "πότε έχει Fed;").lower()
    soon = utcnow() + timedelta(days=2)
    monkeypatch.setattr(events, "scheduled", lambda year: [events.Event("fed", soon)] if soon.year == year else [])
    assert "Η Fed ανακοινώνει επιτόκια: " in says(db, u, "πότε έχει Fed;")
    reminders.add(db, u, utcnow() + timedelta(days=1), "να δω τα stop μου")
    week = says(db, u, "τι πρέπει να προσέξω αυτή την εβδομάδα;")
    assert "Η Fed ανακοινώνει" in week and "να δω τα stop μου" in week


def test_the_best_month_and_the_best_sale(db: Session, u: User) -> None:
    assert "καμία πώληση" in says(db, u, "ποιος μήνας μου ήταν ο καλύτερος;")
    real(db, u, "sell", 35, "0.5", "90", "sol", "SOL")
    real(db, u, "sell", 1, "0.5", "60", "sol", "SOL")
    assert "+7,50 €" in says(db, u, "ποιος μήνας μου ήταν ο καλύτερος;").split("\n")[0]
    assert "-7,50 €" in says(db, u, "ποια ήταν η χειρότερη πώλησή μου;").split("\n")[0]


def test_the_period_of_what_was_put_in(db: Session, u: User) -> None:
    assert says(db, u, "πόσα έβαλα στο ETH χθες;").startswith("Χθες δεν αγόρασες ETH")
    assert "200,00 €" in says(db, u, "πόσα έβαλα στο ETH;")


def test_savings_are_not_guessed(db: Session, u: User) -> None:
    said = says(db, u, "πόσα έβαλα στην άκρη αυτόν τον μήνα;")
    assert "Δεν έχεις συμπληρώσει" in said and "€" not in said


def test_savings_of_the_time_that_was_asked(db: Session, u: User) -> None:
    now = date.fromisoformat(month_key(utcnow()) + "-01")
    for month, left in ((f"{now.year - 1}-03", "100"), (f"{now.year - 1}-04", "200"), (month_key(utcnow()), "50")):
        db.add(MonthlyActual(user_id=u.id, month=month, data={"income": left, "expenses": [{"label": "Λοιπά", "category": "other", "amount": "0"}]}))
    db.commit()
    assert "300,00 €" in says(db, u, "πόσα έβαλα στην άκρη πέρυσι;")
    assert "50,00 €" in says(db, u, "πόσα αποταμίευσα φέτος;")
    assert "350,00 €" in says(db, u, "πόσα έβαλα στην άκρη;")


def test_broken_stops_count_the_messages_and_say_what_is_broken_now(db: Session, u: User) -> None:
    keep(db, u, "SOL", 70.0, utcnow() - timedelta(days=5))
    said = says(db, u, "πόσες φορές έσπασε το stop μου;")
    assert "Δεν έχει σταλεί" in said and "κάτω από το stop το: SOL" in said
    db.add(Notification(user_id=u.id, kind="price", severity="warning", title="SOL: έσπασε το stop", body="", dedup_key="guard:broken:sol:1"))
    db.commit()
    assert "Έσπασε 1 φορά" in says(db, u, "πόσες φορές έσπασε το stop μου;")


def test_better_than_bitcoin(db: Session, u: User) -> None:
    said = says(db, u, "ποιο έπεσε λιγότερο από το bitcoin;")
    assert "Το Bitcoin έκανε -4,0%" in said and "1. SOL" in said and "ETH" not in said


def test_days_under_the_average(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    first = date(2026, 1, 1)
    monkeypatch.setattr(agent_ahead.history, "binance_source", lambda _: lambda *a: [])
    monkeypatch.setattr(rule, "regime_by_day", lambda _: {first + timedelta(days=i): i < 30 for i in range(50)})

    class Up(Live):
        binance = object()  # type: ignore[assignment]

    said = says(db, u, "πόσες μέρες είμαστε κάτω από τον ema200;", Up)
    assert "κάτω από τον μέσο όρο των 200 ημερών εδώ και 20 ημέρες, από τις 31/01/2026" in said
    monkeypatch.setattr(rule, "regime_by_day", lambda _: {})
    monkeypatch.setattr(skills, "btc_trend", lambda ctx: skills.Section("Είναι κάτω."))
    assert "Δεν ήρθε τώρα το ιστορικό" in says(db, u, "πόσες μέρες είμαστε κάτω από τον ema200;")


def test_the_longest_spell_is_not_left_out(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = [(10, True), (100, False), (5, True), (6, False), (5, True), (7, False), (5, True), (8, False), (5, True), (3, False)]
    state = [s for n, s in runs for _ in range(n)]
    monkeypatch.setattr(agent_ahead.history, "binance_source", lambda _: lambda *a: [])
    monkeypatch.setattr(rule, "regime_by_day", lambda _: {date(2026, 1, 1) + timedelta(days=i): s for i, s in enumerate(state)})

    class Up(Live):
        binance = object()  # type: ignore[assignment]

    said = says(db, u, "πόσες μέρες είμαστε κάτω από τον ema200;", Up)
    assert "Στις 4 προηγούμενες φορές" in said and "κράτησε 100 ημέρες" in said


def test_a_question_about_today_is_answered_for_today(db: Session, u: User) -> None:
    headline(db, "Old bridge hack drained")
    db.query(NewsItem).update({"published_at": utcnow() - timedelta(hours=80)})
    db.commit()

    class Quiet(Live):
        def refresh_news(self, _: Session) -> None:
            pass

    said = says(db, u, "έχει γίνει κάποιο hack σήμερα;", Quiet)
    assert said.startswith("Σήμερα δεν βρήκα κάτι") and "Old bridge hack" in said


def test_what_was_asked_before(db: Session, u: User) -> None:
    assert "πρώτη σου ερώτηση" in says(db, u, "τι με ρώτησες τελευταία;")
    db.add(AgentMessage(role="user", content="", secret="πόσα έχω;", private=True, created_at=datetime(2026, 1, 1, tzinfo=UTC)))
    db.commit()
    assert "«πόσα έχω;»" in says(db, u, "τι με ρώτησες τελευταία;")
    assert says(db, u, "τι σου είπα χθες;").startswith("Χθες δεν με ρώτησες")


def test_the_safest_without_names_is_a_list(db: Session, u: User) -> None:
    p = nlu.understand("ποιο είναι πιο ασφαλές;", [], COINS)
    assert "Για ποιο νόμισμα" not in skills.SKILLS[p.intents[0]](skills.Ctx(db, u, p, "Τζίνι", Live, skills.latest_cycle(db))).text  # type: ignore[arg-type]
