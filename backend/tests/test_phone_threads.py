# ruff: noqa: E501
"""The link with the phone when things happen at the same time: two tabs, the job of every minute, a slow GitHub, a restore.
Every thread has a session of its own, like the requests of the app."""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import db as core_db
from app.core.db import session_factory
from app.models import Notification, PortfolioTransaction, User, WatchlistItem
from app.services import backups, phone_data, phone_link, portfolio, watchlist
from tests.fake_github import TOKEN, FakeGitHub
from tests.phone_sides import (
    Handset,
    answer,
    asked,
    buy,
    goes_to_the_computer,
    qr,
    sell,
    sizes,
)

Pc = tuple[Session, User, Handset]


class Thread(threading.Thread):
    """Keeps what came out of it. `act` gets a session and the owner."""

    def __init__(self, act: Callable[[Session, User], Any]) -> None:
        super().__init__(daemon=True)
        self.act, self.out, self.fault = act, None, None

    def run(self) -> None:
        try:
            with session_factory()() as d:
                self.out = self.act(d, d.scalars(select(User)).one())
        except Exception as e:  # noqa: BLE001 - for the test to see
            self.fault = e

    def end(self) -> Any:
        self.join(20)
        assert not self.is_alive(), "it waits for ever"
        return self.fault or self.out


def _yes(db: Session, u: User) -> Callable[[Session, User], Any]:
    """The button on a page that was opened now."""
    w = phone_link.view(db, u)["waiting"][0]
    db.rollback()
    return lambda d, me: phone_link.answer(d, me, w["device"], w["upto"], True, w["seal"])


def _during(hub: FakeGitHub, when: Callable[[str, str], bool], act: Callable[[], Any]) -> list[Any]:
    """`act` runs once, in the middle of the first request that `when` picks."""
    real, done = hub.answer, []

    def slow(method: str, path: str, query: dict[str, str], auth: str | None, body: bytes) -> tuple[int, bytes]:
        if not done and when(method, path):
            done.append(None)
            done[0] = act()
        return real(method, path, query, auth, body)

    hub.answer = slow  # type: ignore[method-assign]
    return done


def test_the_same_yes_twice_adds_it_once(pc: Pc, make: phone_link.Factory) -> None:
    db, u, phone = pc
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    yes = _yes(db, u)
    both = [Thread(yes), Thread(yes)]
    for t in both:
        t.start()
    said = [t.end() for t in both]
    assert sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5"]
    assert sorted(type(x).__name__ for x in said) == ["LinkError", "dict"]


def test_a_yes_counts_only_for_what_was_on_the_screen(pc: Pc, make: phone_link.Factory) -> None:
    db, u, phone = pc
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    yes = _yes(db, u)
    row = phone.app.st["entries"][0]["changes"][0]
    row["new"]["data"].update(quantity="5", price_eur="1")  # the same number, other contents
    row["id"] = phone_data.who("portfolio_transactions", row["new"])
    assert goes_to_the_computer(db, phone, make) == 1  # it is said again
    with pytest.raises(phone_link.LinkError, match="Άλλαξαν στο μεταξύ"):
        yes(db, u)
    assert sizes(db) == ["buy:BTC:0.01"]


def test_an_answer_while_another_phone_is_read_is_not_lost(pc: Pc, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> None:
    db, u, phone = pc
    second = Handset(tmp_path / "second", hub)
    second.pair(qr(db))
    second.pull()
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    yes = _yes(db, u)
    second.do(lambda d, me: watchlist.update(d, me, 1, {"alert_below_eur": 5}))
    second.push()

    def act() -> Any:
        t = Thread(yes)
        t.start()
        return t.end()  # it does not wait for GitHub

    done = _during(hub, lambda m, p: p.endswith("/contents/data.bin"), act)
    phone_link.sync(db, make)
    assert done[0]["added"] == 1 and sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5"]
    assert [w["device"] for w in phone_link.view(db, u)["waiting"]] == [second.device]


def test_the_copy_and_its_answers_are_of_one_moment(pc: Pc, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    """A yes that comes while the copy is made: the phone sees the purchase once, not twice and not never."""
    db, u, phone = pc
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    t, real = Thread(_yes(db, u)), phone_data.pack

    def pack(d: Session) -> dict[str, Any]:
        if not t.ident:
            t.start()
            t.join(0.5)
        return real(d)

    monkeypatch.setattr(phone_data, "pack", pack)
    phone_link.sync(db, make, force=True)
    assert t.end()["added"] == 1
    for _ in range(2):
        phone.pull()
        assert phone.see(lambda d, me: [x.symbol for x in portfolio.transactions(d, me)]) == ["BTC", "ETH"]
        phone_link.sync(db, make)
    assert phone.app.view()["waiting"] == []


def test_a_slow_github_holds_nobody(pc: Pc, hub: FakeGitHub, make: phone_link.Factory) -> None:
    db, u, phone = pc
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    yes, go, there = _yes(db, u), threading.Event(), threading.Event()
    _during(hub, lambda m, p: True, lambda: (there.set(), go.wait(20)))
    job = Thread(lambda d, _: phone_link.sync(d, make, force=True))
    job.start()
    assert there.wait(5)
    try:
        assert yes(db, u)["added"] == 1
        assert buy(db, u, "SOL", "1", "100").symbol == "SOL"
        assert phone_link.turn_off(db, u, make, wait=0.1) is False and not phone_link.linked(db)
    finally:
        go.set()
    job.end()


def test_a_sale_here_waits_for_the_one_of_the_phone(pc: Pc, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    db, u, phone = pc
    phone.do(lambda d, me: sell(d, me, "BTC", "0.01", "60000", 0.01))
    goes_to_the_computer(db, phone, make)
    t, real = Thread(lambda d, me: sell(d, me, "BTC", "0.01", "61000", 0.02)), phone_data.put_in

    def put_in(*a: Any, **k: Any) -> str | None:
        said = real(*a, **k)
        t.start()
        t.join(0.5)  # it must still be waiting: these rows are not committed
        return said

    monkeypatch.setattr(phone_data, "put_in", put_in)
    assert answer(db, u)["added"] == 1
    assert "ξεπερνά την ποσότητα" in str(t.end()) and sizes(db) == ["buy:BTC:0.01", "sell:BTC:0.01"]
    portfolio.replay(portfolio.transactions(db, u))


def test_the_job_of_the_minute_during_an_answer(pc: Pc, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    db, u, phone = pc
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    t, real = Thread(lambda d, _: phone_link.sync(d, make, force=True)), phone_data.put_in

    def put_in(*a: Any, **k: Any) -> str | None:
        said = real(*a, **k)
        t.start()
        t.join(0.5)
        return said

    monkeypatch.setattr(phone_data, "put_in", put_in)
    assert answer(db, u)["added"] == 1
    t.end()
    db.expire_all()
    assert phone_link.view(db, u)["waiting"] == [] and sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5"]


@pytest.mark.parametrize("where", ["/git/trees", "/git/commits", "/git/matching-refs/heads"])
def test_a_closed_link_is_not_opened_again_by_a_copy_under_way(pc: Pc, hub: FakeGitHub, make: phone_link.Factory, where: str) -> None:
    db, u, phone = pc
    buy(db, u, "ETH")
    closed = _during(hub, lambda m, p: p.endswith(where), lambda: phone_link.turn_off(db, u, make, wait=0.1))
    with session_factory()() as d:
        phone_link.sync(d, make, force=True)
    assert closed == [False] and not phone_link.linked(db)
    assert phone.pull() == "over" and not phone.app.paired


def test_a_code_shown_while_the_link_closes_opens_nothing(pc: Pc, hub: FakeGitHub, make: phone_link.Factory) -> None:
    db, u, phone = pc
    t = Thread(lambda d, me: phone_link.turn_off(d, me, make, wait=0.1))
    _during(hub, lambda m, p: p.endswith("/git/commits"), lambda: (t.start(), t.end()))
    with pytest.raises(phone_link.LinkError, match="έκλεισε στο μεταξύ"):
        phone_link.turn_on(db, u, None, make)
    assert not phone_link.linked(db) and phone.pull() == "over"


def test_two_copies_of_the_app_on_one_phone(pc: Pc, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> None:
    """The page open twice, with the same storage: each writes its own entry with the same number."""
    db, u, phone = pc
    with phone.side.here():
        core_db.get_engine().dispose()
    shutil.copytree(phone.folder, tmp_path / "tab")
    other = Handset(tmp_path / "tab", hub)
    other.side.cipher = phone.side.cipher
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    yes = _yes(db, u)
    first = db.scalars(select(PortfolioTransaction)).one().id
    other.do(lambda d, me: portfolio.delete_transaction(d, me, first))
    assert goes_to_the_computer(db, other, make) == 1
    with pytest.raises(phone_link.LinkError):
        yes(db, u)
    assert sizes(db) == ["buy:BTC:0.01"] and asked(db, u)[0].startswith("Διαγραφή: Αγορά 0,01 BTC")


def test_a_restore_and_the_link(pc: Pc, make: phone_link.Factory) -> None:
    """The link of today stays as it is, on or off, whatever the backup had."""
    db, u, _ = pc

    def bring(run: Any) -> None:
        old = backups.file_path(db, run.file_name).read_bytes()
        db.rollback()
        backups.restore(db, old)
        db.expire_all()

    with_link = backups.create(db)
    phone_link.turn_off(db, u, make)
    without = backups.create(db)
    bring(with_link)
    assert not phone_link.linked(db) and phone_link.view(db, u)["on"] is False
    phone_link.turn_on(db, db.scalars(select(User)).one(), TOKEN, make)
    key = phone_link._secret(db)
    bring(without)
    assert phone_link._secret(db) == key and phone_link.sync(db, make) == 0


def test_what_waits_after_a_restore_does_not_land_on_another_purchase(pc: Pc, make: phone_link.Factory) -> None:
    """The number of a purchase of the phone belongs to another one after the restore."""
    from app.services import proofs

    db, u, phone = pc
    before = backups.create(db)
    eth = phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1).id)
    goes_to_the_computer(db, phone, make)
    answer(db, u)
    phone.do(lambda d, me: proofs.add(d, me, "eth.csv", b"a;b\n1;2\n", [eth]))
    phone.push()
    old = backups.file_path(db, before.file_name or "").read_bytes()
    db.rollback()
    backups.restore(db, old)
    db.expire_all()
    u = db.scalars(select(User)).one()
    buy(db, u, "SOL", "3", "100", 0)
    phone_link.sync(db, make)
    done = answer(db, u)
    db.expire_all()
    assert done["added"] == 0 and "δεν υπάρχει στον υπολογιστή" in done["left_out"][0]["why"]
    assert [b["covered"] for b in proofs.view(db, u)["buys"]] == [False, False]


def test_the_job_has_a_thread_of_its_own(pc: Pc, hub: FakeGitHub, make: phone_link.Factory) -> None:
    from app.models import JobStatus
    from app.services import jobs

    db, u, phone = pc
    phone.do(lambda d, me: watchlist.remove(d, me, 1))
    phone.push()
    go = threading.Event()
    _during(hub, lambda m, p: True, lambda: go.wait(20))
    db.rollback()
    assert phone_link.tick_in_background(db, factory=make) is jobs.SKIPPED
    assert phone_link.tick_in_background(db, factory=make) is jobs.SKIPPED  # the first one is still there: no second
    assert not phone_link._running.acquire(blocking=False)
    go.set()
    assert phone_link._running.acquire(timeout=20)
    phone_link._running.release()
    db.expire_all()
    assert db.get(JobStatus, "phone").last_error is None and asked(db, u) == ["Solana (SOL): εκτός Λίστας παρακολούθησης"]
    assert db.scalar(select(Notification).where(Notification.link == "/devices#phone")) is not None
    assert db.scalars(select(WatchlistItem)).one().symbol == "SOL"
