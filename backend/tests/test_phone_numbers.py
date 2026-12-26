# ruff: noqa: E501
"""An open page of the phone keeps its own row, whatever comes from the computer meanwhile, and what the phone does by itself."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import session_factory, utcnow
from app.main import create_app
from app.models import Notification, PortfolioTransaction, Reminder, ResearchCycle, User, WatchlistItem
from app.services import (
    automation,
    phone_app,
    phone_data,
    phone_link,
    phone_numbers,
    portfolio,
    reminders,
)
from tests.phone_sides import Handset, answer, asked, buy, goes_to_the_computer, sizes

Pair = tuple[User, Handset]
Make = phone_link.Factory


def number_of(phone: Handset, sym: str) -> int:
    return phone.see(lambda d, me: d.scalars(select(PortfolioTransaction).where(PortfolioTransaction.symbol == sym)).one().id)


def symbols(phone: Handset) -> list[str]:
    return phone.see(lambda d, me: sorted(t.symbol for t in portfolio.transactions(d, me)))


def test_the_row_on_the_screen_is_the_same_row_after_a_new_copy(db: Session, pair: Pair, make: Make) -> None:
    """The phone asks «να διαγραφεί;» for a purchase, and a newer copy comes in before the answer."""
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    on_screen = number_of(phone, "ETH")
    buy(db, u, "SOL", "3", "150", 1)
    phone_link.sync(db, make)
    assert phone.pull() == "taken" and number_of(phone, "ETH") == on_screen
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, on_screen))
    assert symbols(phone) == ["BTC", "SOL"]


def test_it_stays_the_same_when_the_computer_has_taken_it(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    on_screen = number_of(phone, "ETH")
    goes_to_the_computer(db, phone, make)
    buy(db, u, "SOL", "3", "150", 1)
    answer(db, u)
    phone_link.sync(db, make, force=True)
    assert phone.pull() == "taken" and not phone.app.st["entries"]
    assert number_of(phone, "ETH") == on_screen


def test_the_number_of_a_deleted_row_is_not_given_to_another(db: Session, pair: Pair, make: Make) -> None:
    """On the computer the last number is used again. A page of the phone that still shows the deleted coin must not find the new one."""
    u, phone = pair
    t = buy(db, u, "ETH", "0.5", "2000", 1)
    gone = t.id
    phone_link.sync(db, make)
    phone.pull()
    on_screen = number_of(phone, "ETH")
    portfolio.delete_transaction(db, u, gone)
    if buy(db, u, "SOL", "3", "150", 1).id != gone:
        assert db.get_bind().dialect.name != "sqlite"
    phone_link.sync(db, make, force=True)
    phone.pull()
    assert symbols(phone) == ["BTC", "SOL"] and number_of(phone, "SOL") != on_screen


def test_a_form_that_is_open_keeps_its_coin(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    def follow(d: Session, me: User, coin: str, symbol: str) -> None:
        d.add(WatchlistItem(user_id=me.id, coingecko_id=coin, symbol=symbol, name=coin.title()))
        d.commit()

    phone.do(lambda d, me: follow(d, me, "ethereum", "ETH"))
    mine = phone.see(lambda d, me: d.scalar(select(WatchlistItem.id).where(WatchlistItem.symbol == "ETH")))
    follow(db, u, "bitcoin", "BTC")
    phone_link.sync(db, make)
    phone.pull()
    now = phone.see(lambda d, me: {i.symbol: i.id for i in d.scalars(select(WatchlistItem))})
    assert now["ETH"] == mine and len(set(now.values())) == 3


def test_a_scan_does_not_move_the_numbers(db: Session, pair: Pair, tmp_path: Path) -> None:
    """The second engine works on a copy, and the owner writes meanwhile."""
    _, phone = pair
    there = tmp_path / "second"
    there.mkdir()
    upto = phone.app.st["n"]
    with phone.side.here(), session_factory()() as d:
        d.connection().exec_driver_sql("VACUUM INTO ?", (str(there / "scan.db"),))
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    on_screen = number_of(phone, "ETH")
    with phone.side.here():
        assert phone.app.take_scan(there / "scan.db", upto, phone.app.st["base"]) == "taken"
    assert number_of(phone, "ETH") == on_screen and symbols(phone) == ["BTC", "ETH"]


def test_no_number_is_given_twice_after_going_back(pair: Pair) -> None:
    """phone/boot.py `again`: the storage did not keep it, and everything goes back."""
    _, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    old, back = phone.app.numbers, phone_numbers.Numbers({"free": phone_numbers.FAR, "seen": {}})
    back.follow(old)
    assert back.free == old.free > phone_numbers.FAR and back.seen == old.seen


def test_what_a_page_names_by_its_number_keeps_it() -> None:
    """A new address with a number in it belongs to a table of phone_numbers.NUMBERED, or only reads."""
    tables = {"transactions": "portfolio_transactions", "approvals": "fund_approvals", "watchlist": "watchlist_items", "reminders": "reminders", "journal": "decision_entries",
              "waits": "waits", "wallets": "wallets", "documents": "proof_documents", "improvements": "improvement_requests", "notifications": "notifications",
              "messages": "agent_messages", "chat": "agent_messages", "trades": "paper_trades"}
    strange, seen = [], set()
    for path, ways in create_app().openapi()["paths"].items():
        for way, about in ways.items():
            for name in (x["name"] for x in about.get("parameters", []) if x["in"] == "path" and x["schema"].get("type") == "integer"):
                if not phone_app.allowed(way.upper(), path.replace(f"{{{name}}}", "1")) or way == "get":
                    continue
                part = path[:path.index(f"{{{name}}}")].rstrip("/").rsplit("/", 1)[-1]
                seen.add(part)
                if tables.get(part) not in phone_numbers.NUMBERED:
                    strange.append(path)
    assert not strange and len(seen) >= 8, seen


def test_the_phones_own_messages_stay_and_are_not_told_twice(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    due = utcnow() - timedelta(minutes=5)
    db.add(Reminder(user_id=u.id, due_at=due, repeat="none", data={"text": "δοκιμή", "outside": False}))
    db.commit()
    phone_link.sync(db, make)
    phone.pull()

    def told() -> list[str]:
        return phone.see(lambda d, me: [n.dedup_key for n in d.scalars(select(Notification).where(Notification.kind == "reminder"))])

    with phone.side.here(), session_factory()() as d:
        reminders.run(d, None, automation.channels.default_factory)
    assert len(told()) == 1
    buy(db, u, "SOL", "3", "150", 1)
    phone_link.sync(db, make)
    assert phone.pull() == "taken" and len(told()) == 1
    with phone.side.here(), session_factory()() as d:
        reminders.run(d, None, automation.channels.default_factory)
    assert len(told()) == 1


def test_nothing_of_them_stays_after_erasing(pair: Pair) -> None:
    _, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    free = phone.app.numbers.free
    with phone.side.here():
        phone.app.wipe()
        with session_factory()() as d:
            d.add(User(username="iphone", password_hash="x"))
            d.flush()
            assert buy(d, d.scalars(select(User)).one(), "ETH").id == free
    assert set(phone.app.st) == {"layout"} and not phone.app.numbers.seen


# ------------------------------------------------------------------ scans


@pytest.fixture
def old_scans(pair: Pair) -> Handset:
    _, phone = pair
    with phone.side.here(), session_factory()() as d:
        for c in d.scalars(select(ResearchCycle)).all():
            c.started_at = c.finished_at = c.heartbeat_at = utcnow() - timedelta(hours=5)
        d.commit()
    return phone


def test_a_scan_that_never_came_back_is_not_followed_at_once(old_scans: Handset, tmp_path: Path) -> None:
    phone = old_scans
    with phone.side.here():
        assert phone.app.scan_due()
        assert phone.app.take_scan(tmp_path / "nothing", 1, phone.app.st["base"]) == "failed"
        assert not phone.app.scan_due() and not phone.app.scan_due(utcnow() + timedelta(hours=2))
        assert phone.app.scan_due(utcnow() + timedelta(hours=3, minutes=1))
    phone.closed_and_opened()
    with phone.side.here():
        assert not phone.app.scan_due()


def test_a_scan_that_came_back_clears_it(old_scans: Handset, tmp_path: Path) -> None:
    phone = old_scans
    with phone.side.here(), session_factory()() as d:
        d.connection().exec_driver_sql("VACUUM INTO ?", (str(tmp_path / "scan.db"),))
    with phone.side.here():
        phone.app.take_scan(tmp_path / "nothing", 0, phone.app.st["base"])
        assert phone.app.take_scan(tmp_path / "scan.db", 0, phone.app.st["base"]) == "taken" and phone.app.st["lost_scan"] is None


# ------------------------------------------------------------------ copies


def test_a_copy_from_a_clock_that_was_set_back_comes_in(db: Session, pair: Pair, make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    u, phone = pair
    buy(db, u, "SOL", "3", "150", 1)
    monkeypatch.setattr(phone_link, "utcnow", lambda: utcnow() - timedelta(hours=2))
    monkeypatch.setattr(phone_data, "utcnow", lambda: utcnow() - timedelta(hours=2))
    phone_link.sync(db, make, force=True)
    before = datetime.fromisoformat(phone.app.st["base"])
    assert phone.pull() == "taken" and symbols(phone) == ["BTC", "SOL"]
    assert datetime.fromisoformat(phone.app.st["base"]) < before


def test_a_purchase_written_before_a_new_version_can_be_added(db: Session, pair: Pair, make: Make) -> None:
    """The version that wrote it did not have one of the columns."""
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    row = phone.app.st["entries"][0]["changes"][0]["new"]
    del row["venue_key"]
    phone.push_as_it_is()
    phone_link.sync(db, make)
    assert asked(db, u)[0].startswith("Αγορά 0,5 ETH")
    assert answer(db, u)["added"] == 1 and sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5"]
