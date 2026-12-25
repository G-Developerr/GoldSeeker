# ruff: noqa: E501
"""0.32: «Πριν πουλήσεις», reminders and the calendar of announcements."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.timeutil import athens_local
from app.models import Notification, Reminder, User
from app.services import (
    digest,
    events,
    guard,
    jobs,
    notifications,
    portfolio,
    precheck,
    presell,
    privacy,
    reminders,
    sizing,
)
from tests.test_benchmark import free_venue
from tests.test_benchmark import lately as real
from tests.test_digest import scan
from tests.test_phase5 import Fakes
from tests.test_phase6 import _user
from tests.test_precheck import coin, ready, said

REAL_CALENDAR = events.scheduled
THURSDAY = datetime(2026, 12, 24, 8, 20, tzinfo=UTC)  # 10:20 in Athens


@pytest.fixture
def calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(events, "scheduled", REAL_CALENDAR)


# ---------------------------------------------------------------- before selling


def bought(db: Session, price_now: float = 60.0) -> User:
    free_venue(db)
    u = _user(db)
    scan(db, 0, {"SOL": {"price_eur": price_now}})
    real(db, u, "buy", 40, "1", "50", "sol", "SOL")
    real(db, u, "buy", 20, "1", "100", "sol", "SOL")  # two pieces for 150 €: 75 € on average
    return u


def test_half_of_it_takes_half_of_the_cost(db: Session) -> None:
    u = bought(db)
    r = presell.check(db, u, "sol", percent=D("50"))
    assert (r["quantity"], r["gross_eur"], r["net_eur"], r["cost_eur"], r["result_eur"], r["result_pct"]) == ("1", "60.00", "60.00", "75.00", "-15.00", -20.0)
    assert r["left"] == {"quantity": "1", "value_eur": "60.00", "cost_eur": "75.00"} and not r["everything"]
    assert r["month_eur"] == "0.00" and r["month_after_eur"] == "-15.00"


def test_what_it_says_is_what_the_portfolio_shows_after_the_sale(db: Session) -> None:
    u = bought(db)
    v = portfolio.active_venue(db)
    assert v is not None
    v.flat_fee_pct, v.spread_estimate_pct = D("0.5"), D("0.4")
    db.commit()
    r = presell.check(db, u, "SOL", amount_eur=D("30"))
    assert r["quantity"] == "0.5" and D(r["costs_eur"]) == D("0.27") and D(r["net_eur"]) == D("29.73")
    portfolio.add_transaction(db, u, kind="sell", symbol="SOL", coingecko_id="sol", quantity=D(r["quantity"]), price_eur=D("60"), fee_eur=D(r["costs_eur"]), executed_at=utcnow())
    after = portfolio.summary(db, u)
    assert after["totals"]["realized_eur"] == r["result_eur"]
    assert after["holdings"][0]["cost_eur"] == r["left"]["cost_eur"] and after["holdings"][0]["quantity"] == r["left"]["quantity"]


def test_everything_and_what_cannot_be_sold(db: Session) -> None:
    u = bought(db)
    r = presell.check(db, u, "SOL", amount_eur=D("120"))
    assert r["everything"] and r["left"]["quantity"] == "0" and r["left"]["cost_eur"] == "0.00" and r["result_eur"] == "-30.00"
    for kw, why in (({"amount_eur": D("121")}, "αξίζει τώρα 120,00 €"), ({"quantity": D("3")}, "Έχεις 2 SOL"), ({"percent": D("0")}, "1 έως 100"), ({}, "Διάλεξε πόσο"),
                    ({"percent": D("5"), "quantity": D("1")}, "Διάλεξε πόσο")):
        with pytest.raises(presell.PresellError, match=why):
            presell.check(db, u, "SOL", **kw)
    with pytest.raises(presell.PresellError, match="Δεν έχεις ETH"):
        presell.check(db, u, "ETH", percent=D("50"))


def test_unknown_fees_give_no_result_and_an_unknown_price_no_answer(db: Session) -> None:
    u = bought(db)
    v = portfolio.active_venue(db)
    assert v is not None
    v.fee_model, v.flat_fee_pct = "flat", None
    db.commit()
    r = presell.check(db, u, "SOL", percent=D("100"))
    assert r["net_eur"] is None and r["result_eur"] is None and r["result_pct"] is None and r["month_after_eur"] is None and r["gross_eur"] == "120.00"
    assert "Δεν ξέρω τι χρεώνει" in said(r, "unknown")
    real(db, u, "buy", 3, "1", "5", "zzz", "ZZZ")
    with pytest.raises(presell.PresellError, match="Δεν έχω τιμή για το ZZZ"):
        presell.check(db, u, "ZZZ", percent=D("50"))


def test_a_loss_over_the_months_limit_and_a_broken_stop_are_said(db: Session) -> None:
    u = ready(db)
    coin(db, price_eur=20.0)
    real(db, u, "buy", 10, "2", "100", "sol", "SOL")
    o = guard.opened(portfolio.transactions(db, u))[0]
    guard._kept[(u.id, "sol")] = guard.Stop("sol", "SOL", o.at, 100.0, 90.0, "atr", 90.0, None, utcnow(), utcnow())  # noqa: SLF001
    r = presell.check(db, u, "SOL", percent=D("100"))
    assert "περνά το όριο του μήνα" in said(r, "warn") and "δεν σου απαγορεύει να πουλήσεις" in said(r, "warn")
    assert "λέει έξοδο. Αποφασίζεις εσύ" in said(r, "warn")
    guard.reset()


def test_a_month_in_profit_takes_the_loss_first(db: Session) -> None:
    u = ready(db)
    coin(db, price_eur=80.0)
    real(db, u, "buy", 10, "2", "100", "sol", "SOL")
    real(db, u, "buy", 10, "1", "10", "eth", "ETH")
    real(db, u, "sell", 0, "1", "300", "eth", "ETH")
    before = sizing.monthly_loss_left(sizing.build_context(db, u))
    r = presell.check(db, u, "SOL", percent=D("100"))
    assert D(r["result_eur"]) < -before and D(r["month_after_eur"]) > 0
    assert "περνά το όριο" not in said(r, "warn") and f"θα απομένουν {eur(before)}" in said(r, "info")


def test_the_sale_page_answers_the_owner_only_and_keeps_nothing(owner_client: TestClient, db: Session) -> None:
    free_venue(db)
    u = db.scalar(select(User))
    assert u is not None
    scan(db, 0, {"SOL": {"price_eur": 60.0}})
    real(db, u, "buy", 5, "1", "50", "sol", "SOL")
    assert [c["symbol"] for c in owner_client.get("/api/check/sell").json()["coins"]] == ["SOL"]
    r = owner_client.post("/api/check/sell", json={"symbol": "SOL", "percent": "25"})
    assert r.status_code == 200 and r.json()["result_eur"] == "2.50"
    assert owner_client.post("/api/check/sell", json={"symbol": "SOL", "percent": "250"}).status_code == 422
    assert owner_client.post("/api/check/sell", json={"symbol": "NOPE", "percent": "25"}).json()["detail"].startswith("Δεν έχεις NOPE")
    assert len(portfolio.transactions(db, u)) == 1
    owner_client.cookies.clear()
    assert owner_client.post("/api/check/sell", json={"symbol": "SOL", "percent": "25"}).status_code == 401


# ---------------------------------------------------------------- reading «θύμισέ μου …»

WISHES = [
    ("θύμισέ μου να κοιτάξω το eth αύριο", "2026-12-25 09:00", "none", "να κοιτάξω το eth"),
    ("θύμισε μου στις 6 να δω τα stop", "2026-12-24 18:00", "none", "να δω τα stop"),
    ("θύμισέ μου στις 9 να δω τα stop", "2026-12-25 09:00", "none", "να δω τα stop"),
    ("Θύμισέ μου σε 2 ώρες να ξαναδώ το SOL", "2026-12-24 12:20", "none", "να ξαναδώ το SOL"),
    ("θύμισέ μου σε μισή ώρα να φάω", "2026-12-24 10:50", "none", "να φάω"),
    ("θύμισέ μου σε μιάμιση ώρα κάτι", "2026-12-24 11:50", "none", "κάτι"),
    ("θυμισε μου την Παρασκευή στις 18:30 να γράψω τα έξοδα", "2026-12-25 18:30", "none", "να γράψω τα έξοδα"),
    ("θύμισέ μου την Πέμπτη να δω το SOL", "2026-12-31 09:00", "none", "να δω το SOL"),
    ("θύμισέ μου κάθε Κυριακή βράδυ να γράψω τα έξοδα", "2026-12-27 21:00", "week", "να γράψω τα έξοδα"),
    ("θύμισέ μου κάθε μήνα στις 1 να βάλω 150€", "2027-01-01 09:00", "month", "να βάλω 150€"),
    ("θύμισέ μου κάθε μήνα στις 28 στις 6 το απόγευμα να δω", "2026-12-28 18:00", "month", "να δω"),
    ("θύμισέ μου κάθε μέρα στις 8 το πρωί να διαβάζω τη σύνοψη", "2026-12-25 08:00", "day", "να διαβάζω τη σύνοψη"),
    ("θύμισέ μου στις 15/1 να δω τον πληθωρισμό", "2027-01-15 09:00", "none", "να δω τον πληθωρισμό"),
    ("θύμισέ μου στις 15 Ιανουαρίου το απόγευμα να πληρώσω 50 ευρώ", "2027-01-15 18:00", "none", "να πληρώσω 50 ευρώ"),
    ("θύμισέ μου σήμερα στις 9 το βράδυ τα stop μου", "2026-12-24 21:00", "none", "τα stop μου"),
    ("θύμισέ μου μεθαύριο στις 10 και μισή τον γιατρό", "2026-12-26 10:30", "none", "τον γιατρό"),
    ("βάλε μου μια υπενθύμιση για αύριο στις 5 μ.μ.: τηλέφωνο", "2026-12-25 17:00", "none", "τηλέφωνο"),
    ("μπορείς να μου θυμίσεις τη Δευτέρα να δω το BTC;", "2026-12-28 09:00", "none", "να δω το BTC"),
    ("θύμισέ μου σε 3 μέρες για το SOL στα 100", "2026-12-27 09:00", "none", "το SOL στα 100"),
    ("θύμισέ μου να πάρω 3 SOL αύριο στις 7 το πρωί", "2026-12-25 07:00", "none", "να πάρω 3 SOL"),
    ("θύμισέ μου σε έναν μήνα να δω αν ανέβηκε", "2027-01-24 09:00", "none", "να δω αν ανέβηκε"),
    ("Θύμισέ μου την άλλη εβδομάδα να δω το ADA", "2026-12-31 09:00", "none", "να δω το ADA"),
    ("thimise mou avrio na do to eth", "2026-12-25 09:00", "none", "na do to eth"),
    # a figure, a price and a part are not dates
    ("θύμισέ μου αύριο να πουλήσω 1.5 ETH", "2026-12-25 09:00", "none", "να πουλήσω 1.5 ETH"),
    ("θύμισέ μου αύριο να πουλήσω το 1/2 του SOL", "2026-12-25 09:00", "none", "να πουλήσω το 1/2 του SOL"),
    ("θύμισέ μου αύριο ότι το RSI είναι 30.5", "2026-12-25 09:00", "none", "το RSI είναι 30.5"),
    ("θύμισέ μου σε 2.5 ώρες να δω", "2026-12-24 12:50", "none", "να δω"),
    ("θύμισέ μου σε 2 ώρες και 15 λεπτά να δω", "2026-12-24 12:35", "none", "να δω"),
    # the part of the day goes with the hour, wherever it is said
    ("θύμισέ μου κάθε βράδυ στις 9 να δω", "2026-12-24 21:00", "day", "να δω"),
    ("θύμισέ μου στις 9 κάθε βράδυ να δω", "2026-12-24 21:00", "day", "να δω"),
    ("θύμισέ μου απόψε στις 11 να δω", "2026-12-24 23:00", "none", "να δω"),
    ("θύμισέ μου σήμερα στις 12 το βράδυ να δω", "2026-12-25 00:00", "none", "να δω"),
    ("θύμισέ μου αύριο στις 12 πμ να δω", "2026-12-25 00:00", "none", "να δω"),
    ("θύμισέ μου αύριο στις 5 τα ξημερώματα να δω", "2026-12-25 05:00", "none", "να δω"),
    ("θύμισέ μου αύριο στις 11 το μεσημέρι να φάω", "2026-12-25 11:00", "none", "να φάω"),
    ("θύμισέ μου αύριο στις 8.30 το βράδυ να δω", "2026-12-25 20:30", "none", "να δω"),
    ("θύμισέ μου αύριο 8 το πρωί να δω", "2026-12-25 08:00", "none", "να δω"),
    ("θύμισέ μου αύριο 9μμ να δω", "2026-12-25 21:00", "none", "να δω"),
    ("θύμισέ μου αύριο στις δέκα να δω", "2026-12-25 10:00", "none", "να δω"),
    ("θύμισέ μου στις οκτώ παρά τέταρτο το βράδυ να δω", "2026-12-24 19:45", "none", "να δω"),
    # days
    ("θύμισέ μου στις 5 του άλλου μήνα να πληρώσω", "2027-01-05 09:00", "none", "να πληρώσω"),
    ("θύμισέ μου τον άλλο μήνα στις 5 να πληρώσω", "2027-01-05 09:00", "none", "να πληρώσω"),
    ("θύμισέ μου στις 15 του μηνός να πληρώσω", "2027-01-15 09:00", "none", "να πληρώσω"),
    ("θύμισέ μου μετά από 3 μέρες στις 9 να δω", "2026-12-27 09:00", "none", "να δω"),
    ("θύμισέ μου το βράδυ της Κυριακής να δω", "2026-12-27 21:00", "none", "να δω"),
    ("θύμισέ μου την άλλη εβδομάδα την Τρίτη να δω", "2026-12-29 09:00", "none", "να δω"),
    ("θύμισέ μου σε δύο εβδομάδες τη Δευτέρα να δω", "2027-01-04 09:00", "none", "να δω"),
    ("θύμισέ μου την Παρασκευή 8/1 στις 9 να δω", "2027-01-08 09:00", "none", "να δω"),
    ("θύμισέ μου κάθε 15 του μήνα να δω", "2027-01-15 09:00", "month", "να δω"),
    ("thimise mou methavrio stis 9 na do to eth", "2026-12-26 09:00", "none", "na do to eth"),
    ("thimise mou deftera stis 8 to vradi na do to eth", "2026-12-28 20:00", "none", "na do to eth"),
    ("thimise mou kathe mera stis 9 na do to eth", "2026-12-25 09:00", "day", "na do to eth"),
]


@pytest.mark.parametrize(("question", "due", "repeat", "words"), WISHES)
def test_the_time_is_read_out_of_the_owners_words(question: str, due: str, repeat: str, words: str) -> None:
    w = reminders.read(question, THURSDAY)
    assert w.due is not None and not w.past
    assert (f"{athens_local(w.due):%Y-%m-%d %H:%M}", w.repeat, w.text) == (due, repeat, words)


def test_a_time_that_was_not_said_or_is_over_is_not_made_up() -> None:
    assert reminders.read("θύμισέ μου να αλλάξω κωδικό", THURSDAY).due is None
    assert reminders.read("θύμισέ μου στις 31/2 κάτι", THURSDAY).due is None
    assert reminders.read("θύμισέ μου σήμερα το πρωί να δω", THURSDAY).past
    for q in ("του χρόνου στις 9 να δω", "2 μέρες πριν τη Fed στις 9", "τον Ιανουάριο να δω", "το Σαββατοκύριακο να δω", "τη Δευτέρα 5/1 να δω"):
        assert reminders.read(f"θύμισέ μου {q}", THURSDAY).due is None, q
    for q in ("κάθε Δευτέρα και Πέμπτη", "κάθε δεύτερη Δευτέρα", "κάθε 2 ώρες", "κάθε χρόνο στις 5 Ιανουαρίου", "καθημερινές στις 9", "κάθε πρωί και βράδυ"):
        w = reminders.read(f"θύμισέ μου {q} να δω", THURSDAY)
        assert w.due is None and "επανάληψη" in w.note and w.text == "να δω", q


def test_a_duration_runs_on_the_real_clock_when_the_hour_changes() -> None:
    before = datetime(2027, 3, 28, 0, 0, tzinfo=UTC)  # 02:00, an hour before summer time
    assert reminders.read("θύμισέ μου σε 3 ώρες να δω", before).due == before + timedelta(hours=3)
    twice = datetime(2027, 10, 31, 1, 10, tzinfo=UTC)  # 03:10 for the second time
    assert reminders.read("θύμισέ μου σε 10 λεπτά να δω", twice).due == twice + timedelta(minutes=10)


# ---------------------------------------------------------------- telling at the right minute


def _told(db: Session) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.kind == "reminder").order_by(Notification.id)))


def _phone(db: Session, u: User) -> None:
    notifications.set_prefs(db, u, {"channels": {"telegram": True}, "quiet": {"enabled": True, "start": "23:00", "end": "08:00"}})


def test_it_is_told_once_even_at_night_and_without_the_words(db: Session) -> None:
    u = _user(db)
    _phone(db, u)
    at = datetime(2026, 12, 25, 1, 30, tzinfo=UTC)  # 03:30 in Athens: quiet hours
    r = reminders.add(db, u, at, "να πουλήσω το μυστικό νόμισμα", now=THURSDAY)
    f = Fakes()
    assert reminders.run(db, at - timedelta(minutes=1), f) is jobs.SKIPPED
    assert reminders.run(db, at, f) == 1 and reminders.run(db, at + timedelta(minutes=1), f) is jobs.SKIPPED
    sent = f.ch["telegram"].sent
    assert len(sent) == 1 and "μυστικό" not in str(sent) and "υπενθύμισ" in str(sent)
    assert len(_told(db)) == 1 and "μυστικό" not in _told(db)[0].title + _told(db)[0].body
    assert reminders.waiting(r) and reminders.items(db, u) == [r]
    reminders.done(db, u, r.id)
    assert reminders.items(db, u) == []


def test_the_words_leave_only_when_asked_and_never_with_a_figure(db: Session) -> None:
    u = _user(db)
    _phone(db, u)
    at = THURSDAY + timedelta(hours=1)
    reminders.add(db, u, at, "να δω τα stop", outside=True, now=THURSDAY)
    reminders.add(db, u, at, "να βάλω 150€", outside=True, now=THURSDAY)
    f = Fakes()
    assert reminders.run(db, at, f) == 2
    assert "να δω τα stop" in str(f.ch["telegram"].sent) and "150" not in str(f.ch["telegram"].sent)


def test_a_computer_that_was_off_tells_it_when_it_opens_and_a_repeat_only_once(db: Session) -> None:
    u = _user(db)
    r = reminders.add(db, u, datetime(2026, 12, 25, 7, 0, tzinfo=UTC), "να διαβάσω", "day", now=THURSDAY)
    opened = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    assert reminders.run(db, opened, Fakes()) == 1 and len(_told(db)) == 1
    assert r.due_at == datetime(2026, 12, 30, 7, 0, tzinfo=UTC) and not reminders.waiting(r)


def test_every_month_keeps_the_last_day_and_the_clock_on_the_wall(db: Session) -> None:
    u = _user(db)
    r = reminders.add(db, u, datetime(2027, 1, 31, 7, 0, tzinfo=UTC), "να δω", "month", now=THURSDAY)
    seen = []
    for _ in range(3):
        reminders.run(db, r.due_at, Fakes())
        seen.append(f"{athens_local(r.due_at):%d/%m %H:%M}")
    assert seen == ["28/02 09:00", "31/03 09:00", "30/04 09:00"]


def test_the_day_and_the_hour_it_was_made_for_survive_short_months_and_the_clock(db: Session) -> None:
    u = _user(db)
    said = datetime(2027, 2, 1, 5, 0, tzinfo=UTC)
    w = reminders.read("θύμισέ μου κάθε μήνα στις 31 να δω", said)
    assert w.due is not None and w.day == 31 and athens_local(w.due).day == 28
    r = reminders.add(db, u, w.due, w.text, w.repeat, now=said, day=w.day)
    reminders.change(db, u, r.id, due=r.due_at, text="να δω τα έξοδα", repeat="month", outside=False, now=said)
    reminders.run(db, r.due_at, Fakes())
    assert athens_local(r.due_at).day == 31 and r.data["text"] == "να δω τα έξοδα"
    n = reminders.add(db, u, datetime(2027, 3, 27, 1, 30, tzinfo=UTC), "νυχτερινό", "day", now=said)  # 03:30, an hour that 28/3 does not have
    for _ in range(3):
        reminders.run(db, n.due_at, Fakes())
    assert f"{athens_local(n.due_at):%d/%m %H:%M}" == "30/03 03:30"


def test_a_message_that_fails_is_tried_again_and_does_not_stop_the_others(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _user(db)
    at = THURSDAY + timedelta(hours=1)
    first, second = reminders.add(db, u, at, "πρώτη", "week", now=THURSDAY), reminders.add(db, u, at, "δεύτερη", now=THURSDAY)
    real_notify, broken = reminders.notifications.notify, f"reminder:{first.id}:"

    def notify(db_: Session, user: User, kind: str, key: str, *a: object, **k: object) -> object:
        if key.startswith(broken):
            raise RuntimeError("disk")
        return real_notify(db_, user, kind, key, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(reminders.notifications, "notify", notify)
    with pytest.raises(reminders.ReminderError):
        reminders.run(db, at, Fakes())
    assert first.due_at == at and first.told_at is None and reminders.waiting(second)
    monkeypatch.setattr(reminders.notifications, "notify", real_notify)
    assert reminders.run(db, at + timedelta(minutes=1), Fakes()) == 1 and first.due_at == at + timedelta(days=7) and len(_told(db)) == 2


def test_a_recovery_phrase_is_never_kept(db: Session) -> None:
    words = "abandon ability about above absent absorb abstract absurd abuse access accident account"
    with pytest.raises(reminders.ReminderError, match="ιδιωτικό κλειδί"):
        reminders.add(db, _user(db), THURSDAY + timedelta(hours=1), words, now=THURSDAY)


def test_tomorrow_moves_it_a_day_and_mistakes_are_refused(db: Session) -> None:
    u = _user(db)
    r = reminders.add(db, u, THURSDAY + timedelta(hours=1), "να δω", now=THURSDAY)
    assert reminders.add(db, u, THURSDAY + timedelta(hours=1), "να δω", now=THURSDAY).id == r.id  # pressed twice
    reminders.run(db, r.due_at, Fakes())
    reminders.later(db, u, r.id, THURSDAY + timedelta(days=3))
    assert r.due_at == THURSDAY + timedelta(days=4, hours=1) and not reminders.waiting(r)
    for due, words, why in ((THURSDAY, "α", "πέρασε"), (THURSDAY + timedelta(days=2000), "α", "τρία χρόνια"), (THURSDAY + timedelta(days=1), "  ", "Γράψε τι")):
        with pytest.raises(reminders.ReminderError, match=why):
            reminders.add(db, u, due, words, now=THURSDAY)


def test_the_words_are_encrypted_exported_and_shown_in_the_digest(db: Session) -> None:
    u = _user(db)
    now = utcnow()
    reminders.add(db, u, now + timedelta(days=2), "να ρωτήσω τον λογιστή", now=now)
    due = reminders.add(db, u, now + timedelta(minutes=1), "να κλείσω τον υπολογιστή", now=now)
    raw = str(db.execute(text("SELECT data FROM reminders")).all())
    assert "λογιστή" not in raw
    reminders.run(db, now + timedelta(minutes=2), Fakes())
    d = digest.build(db, u, now + timedelta(minutes=3))
    top = [i for i in d["top"] if i["area"] == "reminder"]
    assert [i["title"] for i in top] == [f"Υπενθύμιση: {due.data['text']}"]
    assert digest._tellable(top) == []  # noqa: SLF001 - it never leaves with the noon message
    assert [r["text"] for r in d["ahead"]["reminders"]] == ["να ρωτήσω τον λογιστή"]
    assert len(privacy.records(db, u)["reminders"]) == 2


def test_reminders_through_the_app(owner_client: TestClient, db: Session) -> None:
    at = (utcnow() + timedelta(days=1)).isoformat()
    r = owner_client.post("/api/reminders", json={"due_at": at, "text": "να δω", "repeat": "week"}).json()
    assert r["repeat_el"] == "Κάθε εβδομάδα" and not r["outside"]
    url = f"/api/reminders/{r['id']}"
    assert owner_client.post(url + "/tomorrow").status_code == 422
    assert owner_client.put(url, json={"due_at": at, "text": "άλλο", "outside": True}).json()["text"] == "άλλο"
    assert owner_client.post("/api/reminders", json={"due_at": "2020-01-01T10:00:00Z", "text": "να δω"}).json()["detail"].startswith("Αυτή η ώρα πέρασε")
    assert owner_client.post("/api/reminders", json={"due_at": "2030-01-01T10:00:00", "text": "χωρίς ζώνη"}).status_code == 422
    assert owner_client.post("/api/reminders/read", json={"text": "αύριο στις 6 να δω το ETH"}).json()["text"] == "να δω το ETH"
    assert owner_client.delete(url).status_code == 200 and owner_client.delete(url).status_code == 404
    assert owner_client.get("/api/reminders").json() == {"items": []} and db.scalar(select(Reminder)) is None


# ---------------------------------------------------------------- the calendar


def _at(kind: str, year: int = 2027) -> list[str]:
    return [f"{athens_local(e.at):%d/%m %H:%M}" for e in REAL_CALENDAR(year) if e.kind == kind]


def test_the_hours_follow_both_clocks() -> None:
    # New York changes its clock on 14/03 and 07/11, Athens on 28/03 and 31/10.
    assert _at("fed") == ["27/01 21:00", "17/03 20:00", "28/04 21:00", "09/06 21:00", "28/07 21:00", "15/09 21:00", "17/11 21:00"]
    assert _at("cpi")[:3] == ["13/01 15:30", "11/02 15:30", "10/03 15:30"] and len(_at("cpi")) == 12
    assert {x[6:] for x in _at("ecb")} == {"15:15"} and len(_at("ecb")) == 8
    assert _at("options", 2026)[-1] == "25/12 10:00" and _at("options") == ["26/03 10:00", "25/06 11:00", "24/09 11:00", "31/12 10:00"]


def test_every_date_is_a_working_day_with_a_source() -> None:
    every = [e for y in (2026, 2027) for e in REAL_CALENDAR(y)]
    assert all(e.at.weekday() < 5 for e in every) and all(e.at.weekday() == 2 for e in every if e.kind == "fed")
    assert all(k["link"].startswith("https://") and k["source"] for k in events.KINDS.values())
    m = events.FED_MEASURED
    assert m["wider"] <= m["decisions"] == 32 and f"{m['wider']} από τις {m['decisions']}" in events.KINDS["fed"]["text"]


def test_the_calendar_knows_where_it_ends(calendar: None) -> None:
    assert events.whole(datetime(2027, 12, 1, tzinfo=UTC), 30) and not events.whole(datetime(2027, 12, 20, tzinfo=UTC), 30)
    assert events.LAST_DAY == date(2027, 12, 31)


def test_the_digest_and_the_check_before_buying_say_what_is_coming(calendar: None, db: Session) -> None:
    u = ready(db)
    coin(db)
    day = datetime(2027, 1, 27, 9, 0, tzinfo=UTC)
    r: dict[str, Any] = precheck.check(db, u, "sol", D("30"), day)
    assert "Η Fed ανακοινώνει επιτόκια: σήμερα στις 21:00" in said(r, "warn") and r["verdict"] == "careful"
    assert "Fed" not in said(precheck.check(db, u, "sol", D("30"), day - timedelta(days=3)), "warn")
    a = digest.build(db, u, day - timedelta(days=2))["ahead"]
    assert [e["when"] for e in a["events"]] == ["Τετάρτη 27/01 στις 21:00"] and a["next"] is None and a["known"]
    quiet = digest.build(db, u, datetime(2027, 1, 15, 9, 0, tzinfo=UTC))["ahead"]
    assert quiet["events"] == [] and quiet["next"]["kind"] == "fed"
