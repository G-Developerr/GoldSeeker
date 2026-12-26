# ruff: noqa: E501
"""The computer and the phone that works by itself: what goes, what comes back, and that the computer stays as it was
until the owner says yes."""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable, Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.phone import get_repo
from app.core import crypto
from app.core import db as core_db
from app.core.crypto import Cipher, generate_key
from app.core.db import session_factory, utcnow
from app.models import (
    AgentMessage,
    AppSetting,
    BackupRun,
    DecisionEntry,
    Notification,
    PaperAccount,
    PaperTrade,
    PortfolioTransaction,
    ProviderSecret,
    Reminder,
    ResearchCycle,
    SignalLedgerEntry,
    User,
    UserSession,
    Venue,
    WatchlistItem,
)
from app.providers.data_repo import DataRepo, DataRepoError
from app.services import (
    automation,
    backups,
    journal,
    paper,
    phone_app,
    phone_data,
    phone_link,
    portfolio,
    watchlist,
)
from app.services.app_settings import get_setting, set_setting
from tests.conftest import OWNER
from tests.fake_github import REPO, TOKEN, FakeGitHub
from tests.test_remote import enable_totp


@pytest.fixture
def hub() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def make(hub: FakeGitHub) -> phone_link.Factory:
    return lambda token: DataRepo(REPO, token, hub.transport())


class Side:
    """One of the two devices: its own database, its own key."""

    def __init__(self) -> None:
        self.engine, self.maker, self.cipher = None, None, Cipher.from_config(generate_key())

    @contextlib.contextmanager
    def here(self) -> Iterator[None]:
        kept = core_db._engine, core_db._SessionLocal, crypto._cipher
        core_db._engine, core_db._SessionLocal, crypto._cipher = self.engine, self.maker, self.cipher
        try:
            yield
        finally:
            self.engine, self.maker = core_db._engine, core_db._SessionLocal
            core_db._engine, core_db._SessionLocal, crypto._cipher = kept


class Handset:
    def __init__(self, folder: Path, hub: FakeGitHub) -> None:
        self.side, self.hub, self.folder = Side(), hub, folder
        with self.side.here():
            self.app = phone_app.Phone(folder)
            self.app.open()

    def pair(self, qr: str) -> None:
        with self.side.here():
            self.app.pair(qr)

    def pull(self) -> str:
        blob = DataRepo(REPO, TOKEN, self.hub.transport()).read(self.hub.refs["pc"])
        assert blob
        with self.side.here():
            return self.app.adopt(blob)

    def push(self) -> None:
        with self.side.here():
            blob = self.app.outgoing()
        api, branch = DataRepo(REPO, TOKEN, self.hub.transport()), f"phone-{self.app.st['device']}"
        api.write(branch, blob, branch in api.heads())

    def do(self, act: Callable[[Session, User], Any]) -> Any:
        """An action of the owner on the phone, written down like phone/ does it."""
        with self.side.here(), session_factory()() as db:
            before = self.app.before()
            out = act(db, db.scalars(select(User)).one())
            db.commit()
            self.app.after(before)
            return out

    def see(self, look: Callable[[Session, User], Any]) -> Any:
        with self.side.here(), session_factory()() as db:
            return look(db, db.scalars(select(User)).one())


def _user(db: Session) -> User:
    u = User(username="owner", password_hash="secret-hash", totp_secret="TOTPKEY", totp_enabled=True)
    db.add(u)
    db.commit()
    return u


def _scan(db: Session, days_ago: float = 0) -> ResearchCycle:
    at = utcnow() - timedelta(days=days_ago)
    c = ResearchCycle(status="completed", started_at=at, finished_at=at, heartbeat_at=at, engine_version="t")
    db.add(c)
    db.commit()
    return c


def _venue(db: Session) -> None:
    db.add(Venue(key="crypto_com", name="Crypto.com", fee_model="maker_taker", maker_fee_pct=Decimal("0.25"), taker_fee_pct=Decimal("0.5"), is_active=True, enabled=True))
    db.commit()


def _buy(db: Session, u: User, sym: str = "BTC", qty: str = "0.01", price: str = "50000", days: float = 2, kind: str = "buy") -> PortfolioTransaction:
    return portfolio.add_transaction(db, u, kind=kind, symbol=sym, quantity=Decimal(qty), price_eur=Decimal(price), fee_eur=Decimal("1"),
                                     executed_at=utcnow() - timedelta(days=days), coingecko_id={"BTC": "bitcoin", "ETH": "ethereum"}[sym])


def _qr(db: Session) -> str:
    s = phone_link._secret(db)
    assert s
    return phone_link.pairing(s)


@pytest.fixture
def pair(db: Session, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> tuple[User, Handset]:
    """A computer with some data and a phone that just took its copy."""
    u = _user(db)
    _venue(db)
    _scan(db)
    _buy(db, u)
    db.add(WatchlistItem(user_id=u.id, coingecko_id="solana", symbol="SOL", name="Solana", note="μια σκέψη"))
    db.add(Notification(user_id=u.id, kind="system", dedup_key="a", title="τίτλος", body="κείμενο"))
    db.add(UserSession(user_id=u.id, token_hash="h", expires_at=utcnow()))
    db.add(ProviderSecret(provider_key="anthropic", secret="sk-very-secret"))
    set_setting(db, "agent.name", "Τζίνι")
    set_setting(db, "backups", {"dir": str(tmp_path / "copies")})
    db.commit()
    phone_link.turn_on(db, u, TOKEN, make)
    phone = Handset(tmp_path / "phone", hub)
    phone.pair(_qr(db))
    assert phone.pull() == "taken"
    return u, phone


def _sizes(db: Session) -> list[str]:
    db.expire_all()
    return [f"{t.kind}:{t.symbol}:{t.quantity.normalize():f}" for t in portfolio.transactions(db, db.scalars(select(User)).one())]


def _answer(db: Session, u: User, yes: bool = True) -> dict[str, Any]:
    w = phone_link.view(db)["waiting"][0]
    return phone_link.answer(db, u, w["device"], w["upto"], yes)


# ---------------------------------------------------------------- the copy


def test_the_phone_gets_everything_but_the_secrets(db: Session, pair: tuple[User, Handset], hub: FakeGitHub) -> None:
    _, phone = pair

    def look(d: Session, u: User) -> None:
        assert (u.username, u.password_hash, u.totp_secret, u.totp_enabled) == ("owner", "!", None, False)
        assert [t.symbol for t in portfolio.transactions(d, u)] == ["BTC"]
        assert d.scalars(select(WatchlistItem)).one().note == "μια σκέψη"
        assert get_setting(d, "agent.name") == "Τζίνι" and get_setting(d, "backups") is None and get_setting(d, "phone_link") is None
        assert not d.scalars(select(ProviderSecret)).all() and not d.scalars(select(UserSession)).all()
        assert d.scalars(select(ResearchCycle)).one().status == "completed"

    phone.see(look)
    stored = b"".join(json.dumps(x).encode() for x in hub.things.values())
    assert b"Solana" not in stored and b"goldseeker.invalid" in stored
    raw = (phone.folder / "goldseeker.db").read_bytes() + b"".join(p.read_bytes() for p in phone.folder.glob("*-wal"))
    assert "μια σκέψη".encode() not in raw  # locked again with the phone's own key


def test_a_copy_is_sent_only_when_something_changed(db: Session, pair: tuple[User, Handset], hub: FakeGitHub, make: phone_link.Factory) -> None:
    def times() -> int:
        return sum(1 for m, p in hub.seen if p.endswith("/git/blobs"))

    n = times()
    assert phone_link.sync(db, make) == 0 and times() == n
    phone_link.wrote()
    phone_link.sync(db, make)
    assert times() == n + 1
    _scan(db)
    phone_link.sync(db, make)
    assert times() == n + 2
    phone_link.reset()  # the app was closed and opened: nothing changed
    phone_link.sync(db, make)
    assert times() == n + 2
    db.add(WatchlistItem(user_id=1, coingecko_id="cardano", symbol="ADA", name="Cardano"))
    db.commit()
    phone_link.reset()  # written just before it closed
    phone_link.sync(db, make)
    assert times() == n + 3
    phone_link.sync(db, make, now=utcnow() + timedelta(hours=7))
    assert times() == n + 4


def test_only_the_scans_the_phone_needs(db: Session, make: phone_link.Factory) -> None:
    _user(db)
    for i in range(12):
        c = _scan(db, 12 - i)
        db.add(phone_data_row(c.id, "bitcoin"))
    db.commit()
    got = phone_data.pack(db)["tables"]
    assert len(got["research_cycles"]["rows"]) == 12 and len(got["asset_assessments"]["rows"]) == phone_data.FULL_SCANS
    db.add(WatchlistItem(user_id=1, coingecko_id="bitcoin", symbol="BTC", name="Bitcoin"))
    db.commit()
    assert len(phone_data.pack(db)["tables"]["asset_assessments"]["rows"]) == 12  # a coin of the owner keeps its story


def phone_data_row(cycle: int, coin: str) -> Any:
    from app.models import AssetAssessment

    return AssetAssessment(cycle_id=cycle, coingecko_id=coin, symbol="BTC", name="Bitcoin", stage="analysed")


def test_a_wrong_key_or_a_swapped_file_does_not_open(db: Session, pair: tuple[User, Handset], hub: FakeGitHub) -> None:
    key = phone_link._key(phone_link._secret(db) or {})
    blob = phone_data.lock(key, "pc", {"a": 1})
    assert phone_data.unlock(key, "pc", blob) == {"a": 1}
    for k, who, b in ((b"0" * 32, "pc", blob), (key, "phone-1", blob), (key, "pc", blob[:-1] + bytes([blob[-1] ^ 1])), (key, "pc", b"x")):
        with pytest.raises(phone_data.WrongKey):
            phone_data.unlock(k, who, b)


def test_an_older_copy_is_not_taken_but_a_wrong_clock_does_not_block(db: Session, pair: tuple[User, Handset], hub: FakeGitHub, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    u, phone = pair
    first = hub.refs["pc"]
    _buy(db, u, "ETH", "1", "2000")
    phone_link.sync(db, make, force=True)
    assert phone.pull() == "taken" and phone.pull() == "same"
    now, hub.refs["pc"] = hub.refs["pc"], first
    assert phone.pull() == "same" and phone.see(lambda d, _: len(_sizes(d))) == 2
    hub.refs["pc"] = now
    with monkeypatch.context() as m:
        m.setattr(phone_data, "utcnow", lambda: utcnow() + timedelta(days=400))  # the computer thinks that it is next year
        phone_link.sync(db, make, force=True)
        assert phone.pull() == "taken"
    _buy(db, u, "ETH", "2", "2000")
    phone_link.sync(db, make, force=True)
    assert phone.pull() == "taken" and phone.see(lambda d, _: len(_sizes(d))) == 3


# ---------------------------------------------------------------- what comes back


def test_nothing_enters_the_computer_before_a_yes(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair
    phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1))
    phone.push()
    assert phone_link.sync(db, make) == 1
    v = phone_link.view(db)
    assert v["ask"] == 1 and re.match(r"Αγορά 0,5 ETH στα 2\.000,00 € με προμήθεια 1,00 €, \d\d/", v["waiting"][0]["entries"][0]["lines"][0])
    assert _sizes(db) == ["buy:BTC:0.01"]

    done = _answer(db, u)
    assert done == {"added": 1, "left_out": []} and _sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5"]
    assert db.scalars(select(BackupRun).where(BackupRun.trigger == "phone")).one().status == "ok"
    assert phone_link.view(db)["ask"] == 0
    phone_link.sync(db, make)
    assert phone.pull() == "taken"
    assert phone.app.st["entries"] == [] and phone.app.view()["results"][0]["ok"] is True
    assert phone.see(lambda d, me: [t.symbol for t in portfolio.transactions(d, me)]) == ["BTC", "ETH"]
    phone.push()
    phone_link.sync(db, make)
    assert _sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5"]


def test_a_no_leaves_the_computer_and_cleans_the_phone(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair
    phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1))
    phone.push()
    phone_link.sync(db, make)
    assert _answer(db, u, yes=False)["added"] == 0
    assert _sizes(db) == ["buy:BTC:0.01"] and not db.scalars(select(BackupRun).where(BackupRun.trigger == "phone")).all()
    phone_link.sync(db, make)
    phone.pull()
    assert phone.see(lambda d, me: len(portfolio.transactions(d, me))) == 1 and phone.app.view()["results"][0]["ok"] is False


def test_both_write_at_the_same_time_and_nothing_is_lost(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    """The row the phone wrote has a number that the computer gave to another row in the meantime."""
    u, phone = pair
    there = phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1).id)
    here = _buy(db, u, "BTC", "0.02", "50000", 1).id
    assert there == here
    phone_link.wrote()
    phone_link.sync(db, make)
    phone.pull()  # the newer copy, with the phone's own purchase still on top of it
    assert phone.see(lambda d, me: sorted(f"{t.symbol}{t.quantity.normalize():f}" for t in portfolio.transactions(d, me))) == ["BTC0.01", "BTC0.02", "ETH0.5"]
    mine = phone.see(lambda d, me: next(t.id for t in portfolio.transactions(d, me) if t.symbol == "ETH"))
    phone.do(lambda d, me: portfolio.add_transaction(d, me, kind="sell", symbol="ETH", quantity=Decimal("0.2"), price_eur=Decimal("2100"), fee_eur=Decimal(0), executed_at=utcnow(), coingecko_id="ethereum"))
    phone.push()
    phone_link.sync(db, make)
    assert _answer(db, u)["added"] == 2
    assert _sizes(db) == ["buy:BTC:0.01", "buy:BTC:0.02", "buy:ETH:0.5", "sell:ETH:0.2"] or sorted(_sizes(db)) == ["buy:BTC:0.01", "buy:BTC:0.02", "buy:ETH:0.5", "sell:ETH:0.2"]
    assert mine != here


def test_a_later_entry_finds_the_row_of_an_earlier_one(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    """Written on the phone, added on the computer, and then deleted on the phone before the new copy reached it."""
    u, phone = pair
    _buy(db, u, "BTC", "0.02", "50000", 1)
    i = phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1).id)
    phone.push()
    phone_link.sync(db, make)
    _answer(db, u)
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, i))
    phone.push()
    phone_link.sync(db, make)
    assert phone_link.view(db)["waiting"][0]["entries"][0]["lines"][0].startswith("Διαγραφή: Αγορά 0,5 ETH")
    assert _answer(db, u)["added"] == 1
    assert sorted(_sizes(db)) == ["buy:BTC:0.01", "buy:BTC:0.02"]


def test_more_cannot_be_sold_than_what_is_held(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair

    def sell(d: Session, me: User) -> None:
        portfolio.add_transaction(d, me, kind="sell", symbol="BTC", quantity=Decimal("0.01"), price_eur=Decimal("60000"), fee_eur=Decimal(0), executed_at=utcnow(), coingecko_id="bitcoin")

    phone.do(sell)
    phone.do(lambda d, me: watchlist.remove(d, me, d.scalars(select(WatchlistItem)).one().id))
    sell(db, u)  # the same sale was written on the computer too
    phone.push()
    phone_link.sync(db, make)
    done = _answer(db, u)
    assert done["added"] == 1 and "ξεπερνά την ποσότητα" in done["left_out"][0]["why"]
    assert _sizes(db) == ["buy:BTC:0.01", "sell:BTC:0.01"] and not db.scalars(select(WatchlistItem)).all()


def test_the_computer_keeps_what_it_changed_itself(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair
    phone.do(lambda d, me: watchlist.update(d, me, 1, {"note": "από το κινητό"}))
    phone.do(lambda d, me: watchlist.update(d, me, 1, {"alert_below_eur": 10.0}))
    watchlist.update(db, u, 1, {"note": "από τον υπολογιστή"})
    phone.push()
    phone_link.sync(db, make)
    done = _answer(db, u)
    assert done["added"] == 1 and "Κρατήθηκε αυτό που έχει ο υπολογιστής" in done["left_out"][0]["why"]
    db.expire_all()
    w = db.scalars(select(WatchlistItem)).one()
    assert (w.note, w.alert_below_eur) == ("από τον υπολογιστή", 10.0)


def test_deleted_on_the_phone_and_changed_here_stays(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair
    phone.do(lambda d, me: watchlist.remove(d, me, 1))
    watchlist.update(db, u, 1, {"note": "νέα σκέψη"})
    phone.push()
    phone_link.sync(db, make)
    assert "δεν σβήστηκε" in _answer(db, u)["left_out"][0]["why"]
    db.expire_all()
    assert db.scalars(select(WatchlistItem)).one().note == "νέα σκέψη"


def test_the_same_coin_followed_on_both(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair
    row = {"coingecko_id": "cardano", "symbol": "ADA", "name": "Cardano"}
    phone.do(lambda d, me: d.add(WatchlistItem(user_id=me.id, **row)))
    db.add(WatchlistItem(user_id=u.id, **row))
    db.commit()
    phone.push()
    phone_link.sync(db, make)
    assert _answer(db, u) == {"added": 1, "left_out": []}
    assert len(db.scalars(select(WatchlistItem)).all()) == 2


def test_trades_and_thoughts_keep_their_connections(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    """A paper trade of a signal and a journal entry about a purchase: the numbers are different on each side."""
    u, phone = pair
    c = db.scalars(select(ResearchCycle)).one()
    for coin in ("bitcoin", "ethereum"):
        db.add(SignalLedgerEntry(cycle_id=c.id, symbol=coin[:3].upper(), coingecko_id=coin, status="X", price_eur_at_publication=1.0, price_retrieved_at=utcnow(), technical_score=70, engine_version="t"))
        db.commit()
    phone_link.wrote()
    phone_link.sync(db, make)
    phone.pull()

    def act(d: Session, me: User) -> None:
        t = _buy(d, me, "ETH", "0.5", "2000", 1)
        journal.create(d, me, source="real", trade_id=t.id, action=None, coingecko_id=None, reasons=[next(iter(journal.REASONS))], confidence=2, horizon_days=30, text="γιατί", against=None)

    def trade(d: Session, me: User) -> None:
        a = PaperAccount(user_id=me.id, data={"start_eur": "1000", "stops": {}})
        d.add(a)
        d.flush()
        d.add(PaperTrade(account_id=a.id, kind="buy", symbol="ETH", coingecko_id="ethereum", pair="ETHUSDT", reason="signal", signal_id=2, executed_at=utcnow(),
                         data={"quantity": "0.1", "price_eur": "2000", "fee_eur": "1", "market_price_eur": "2000", "note": None}))

    phone.do(act)
    phone.do(trade)
    _buy(db, u, "BTC", "0.02", "50000", 1)
    phone.push()
    phone_link.sync(db, make)
    assert _answer(db, u) == {"added": 2, "left_out": []}
    e, t, a = db.scalars(select(DecisionEntry)).one(), db.scalars(select(PaperTrade)).one(), db.scalars(select(PaperAccount)).one()
    bought = db.get(PortfolioTransaction, e.tx_id)
    assert bought is not None and bought.symbol == "ETH" and e.data["text"] == "γιατί"
    assert (t.account_id, t.signal_id) == (a.id, 2) and paper.cash(a, [t]) == Decimal("799")


def test_a_second_paper_account_is_refused(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair
    phone.do(lambda d, me: d.add(PaperAccount(user_id=me.id, data={"start_eur": "1000"})))
    db.add(PaperAccount(user_id=u.id, data={"start_eur": "500"}))
    db.commit()
    phone.push()
    phone_link.sync(db, make)
    assert "ήδη" in _answer(db, u)["left_out"][0]["why"]
    assert [a.data["start_eur"] for a in db.scalars(select(PaperAccount))] == ["500"]


def test_settings_merge_by_key(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, phone = pair
    set_setting(db, "notifications:1", {"kinds": {"a": True, "b": True}, "quiet": {"start": "23:00"}})
    db.commit()
    phone_link.wrote()
    phone_link.sync(db, make)
    phone.pull()
    phone.do(lambda d, me: set_setting(d, "notifications:1", {"kinds": {"a": False, "b": True}, "quiet": {"start": "23:00"}}))
    set_setting(db, "notifications:1", {"kinds": {"a": True, "b": True}, "quiet": {"start": "22:00"}})
    db.commit()
    phone.push()
    phone_link.sync(db, make)
    assert phone_link.view(db)["waiting"][0]["entries"][0]["lines"] == ["Ρυθμίσεις: ποιες ειδοποιήσεις θέλεις"]
    _answer(db, u)
    db.expire_all()
    assert get_setting(db, "notifications:1") == {"kinds": {"a": False, "b": True}, "quiet": {"start": "22:00"}}


def test_small_things_do_not_ask(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    """A message that was read and a chat travel together with the next real change."""
    u, phone = pair

    def read(d: Session, me: User) -> None:
        for n in d.scalars(select(Notification)):
            n.read_at = utcnow()

    with phone.side.here(), session_factory()() as d:  # written by the phone itself, unknown to the computer
        d.add(Notification(user_id=1, kind="system", dedup_key="b", title="του κινητού", body="x"))
        d.commit()
    phone.do(read)
    phone.do(lambda d, me: d.add(AgentMessage(role="user", content="γεια")))
    phone.push()
    assert phone_link.sync(db, make) == 0
    v = phone_link.view(db)
    assert v["ask"] == 0 and v["waiting"][0]["small"] == 2 and v["waiting"][0]["entries"] == []
    phone.do(lambda d, me: watchlist.remove(d, me, 1))
    phone.push()
    assert phone_link.sync(db, make) == 1
    assert _answer(db, u) == {"added": 1, "left_out": []}  # what was asked; the other two go in with it
    db.expire_all()
    assert db.scalars(select(Notification)).one().read_at is not None and db.scalars(select(AgentMessage)).one().content == "γεια"


def test_what_is_not_the_phones_business_is_refused(db: Session, pair: tuple[User, Handset]) -> None:
    u, _ = pair
    for c in ({"t": "app_settings", "id": "phone_link", "old": None, "new": {"value": {}}}, {"t": "users", "id": 1, "old": {"role": "owner"}, "new": {"role": "x"}}):
        with pytest.raises(phone_data.DoesNotFit):
            phone_data.put_in(db, u, {"n": 1, "changes": [c]}, {})
        db.rollback()
    with pytest.raises(phone_data.DoesNotFit):  # damaged
        phone_data.put_in(db, u, {"n": 1, "changes": [{"t": "reminders", "id": "1.0", "old": None, "new": {"due_at": "x"}}]}, {})


def test_an_unknown_file_changes_nothing(db: Session, pair: tuple[User, Handset], hub: FakeGitHub, make: phone_link.Factory) -> None:
    api = make(TOKEN)
    api.write("phone-" + "a" * 16, b"rubbish", False)
    api.write("phone-x", b"rubbish", False)
    key = phone_link._key(phone_link._secret(db) or {})
    api.write("phone-" + "b" * 16, phone_data.lock(key, "phone-" + "b" * 16, {"format": 9}), False)
    assert phone_link.sync(db, make) == 0
    v = phone_link.view(db)
    assert v["waiting"] == [] and "νεότερη έκδοση" in v["error"]


def test_the_fall_of_the_portfolio_counts_what_came_from_the_phone(db: Session, pair: tuple[User, Handset], make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    u, phone = pair
    seen = []
    real = portfolio.before_change
    phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1))
    monkeypatch.setattr(portfolio, "before_change", lambda *a: (seen.append(a[2]), real(*a)))
    phone.push()
    phone_link.sync(db, make)
    _answer(db, u)
    assert len(seen) == 1


def test_a_failed_backup_adds_nothing(db: Session, pair: tuple[User, Handset], make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    u, phone = pair
    phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1))
    phone.push()
    phone_link.sync(db, make)

    def fail(*_: Any) -> None:
        raise backups.BackupError("γέμισε ο δίσκος")

    monkeypatch.setattr(backups, "create", fail)
    with pytest.raises(phone_link.LinkError, match="γέμισε ο δίσκος"):
        _answer(db, u)
    assert _sizes(db) == ["buy:BTC:0.01"] and phone_link.view(db)["ask"] == 1


# ---------------------------------------------------------------- on the phone itself


def test_a_scan_on_the_phone_keeps_what_was_written_meanwhile(pair: tuple[User, Handset], tmp_path: Path) -> None:
    _, phone = pair
    import shutil

    with phone.side.here():
        core_db.get_engine().dispose()
    file = tmp_path / "scan.db"
    shutil.copy(phone.folder / "goldseeker.db", file)
    upto = phone.app.st["n"]
    phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1))
    other = Side()
    other.cipher = phone.side.cipher
    with other.here():
        core_db.configure_engine(core_db.sqlite_url(file))
        with session_factory()() as d:
            _scan(d)
        core_db.get_engine().dispose()
    with phone.side.here():
        assert phone.app.take_scan(file, upto, phone.app.st["base"])
        assert not phone.app.take_scan(file, upto, "older")
    assert phone.see(lambda d, me: (len(d.scalars(select(ResearchCycle)).all()), [t.symbol for t in portfolio.transactions(d, me)])) == (2, ["BTC", "ETH"])
    assert len(phone.app.st["entries"]) == 1


def test_the_phone_survives_being_closed_and_a_new_layout(pair: tuple[User, Handset], monkeypatch: pytest.MonkeyPatch) -> None:
    _, phone = pair
    phone.do(lambda d, me: _buy(d, me, "ETH", "0.5", "2000", 1))
    monkeypatch.setattr(phone_app, "_layout", lambda: "another")
    with phone.side.here():
        core_db.get_engine().dispose()
        phone.app = phone_app.Phone(phone.folder)
        phone.app.open()
    assert phone.see(lambda d, me: [t.symbol for t in portfolio.transactions(d, me)]) == ["BTC", "ETH"]
    assert phone.app.ready and len(phone.app.st["entries"]) == 1


def test_an_action_that_changed_nothing_is_not_written_down(pair: tuple[User, Handset]) -> None:
    _, phone = pair
    phone.do(lambda d, me: None)
    phone.do(lambda d, me: watchlist.update(d, me, 1, {"note": "μια σκέψη"}))  # the same words, locked again
    assert phone.app.st["entries"] == []


def test_wrong_pairing_codes(tmp_path: Path, hub: FakeGitHub) -> None:
    phone = Handset(tmp_path, hub)
    for text in ("", "https://example.com", "{}", '{"goldseeker":1,"repo":"a/b","token":"x","key":"y"}'):
        with pytest.raises(phone_app.PairError):
            phone.pair(text)
    assert not phone.app.paired
    with phone.side.here():
        phone.app.trial()
        assert phone.app.ready and not phone.app.after(phone.app.before())


# ---------------------------------------------------------------- on, off, and the screens


def _api(c: TestClient, make: phone_link.Factory) -> None:
    c.app.dependency_overrides[get_repo] = lambda: make  # type: ignore[attr-defined]


def test_on_needs_password_2fa_and_a_private_repository(owner_client: TestClient, db: Session, hub: FakeGitHub, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    c = owner_client
    _api(c, make)
    body = {"password": OWNER["password"], "code": "000000", "token": TOKEN}
    assert c.post("/api/phone/on", json=body).status_code == 400  # no 2FA yet
    totp = enable_totp(c, monkeypatch)
    assert c.post("/api/phone/on", json=body).status_code == 400
    assert c.get("/api/phone").json()["on"] is False and hub.refs.keys() == {"main"}
    hub.private = False
    r = c.post("/api/phone/on", json={**body, "code": totp.now()})
    assert r.status_code == 409 and "δεν είναι ιδιωτικό" in r.json()["detail"] and hub.refs.keys() == {"main"}
    hub.private = True
    _forget_codes(db)
    r = c.post("/api/phone/on", json={**body, "code": totp.now()})
    assert r.status_code == 200, r.text
    assert "<svg" in r.json()["qr_svg"] and "<svg" in r.json()["page_qr"] and r.json()["on"] is True and "pc" in hub.refs
    shown = c.get("/api/phone").text
    key = (phone_link._secret(db) or {})["key"]
    assert TOKEN not in shown and key not in shown and "qr_svg" not in shown
    _forget_codes(db)
    r = c.post("/api/phone/on", json={"password": OWNER["password"], "code": totp.now()})  # another device
    assert r.status_code == 200 and (phone_link._secret(db) or {})["key"] == key


def _forget_codes(db: Session) -> None:
    from sqlalchemy import delete

    from app.api.deps import secret_rate_limit

    secret_rate_limit.reset()
    db.execute(delete(AppSetting).where(AppSetting.key.like("auth.totp_step:%")))
    db.commit()


def test_off_erases_the_phone_and_the_copy(db: Session, pair: tuple[User, Handset], hub: FakeGitHub, make: phone_link.Factory) -> None:
    u, phone = pair
    phone.push()
    phone_link.sync(db, make)
    assert phone_link.turn_off(db, u, make) is True
    assert phone_link.view(db)["on"] is False and set(hub.refs) == {"main", "pc"}
    assert phone.pull() == "over"
    assert not phone.app.paired
    with phone.side.here(), session_factory()() as d:
        assert not d.scalars(select(User)).all() and not d.scalars(select(PortfolioTransaction)).all()
    assert phone_link.tick(db, factory=make) is not None  # skipped, never an error


def test_a_branch_that_is_already_gone_is_no_error(hub: FakeGitHub, make: phone_link.Factory) -> None:
    make(TOKEN).drop("phone-0123456789abcdef")
    assert hub.seen[-1][0] == "DELETE"


def test_off_works_without_internet(db: Session, pair: tuple[User, Handset], hub: FakeGitHub, make: phone_link.Factory) -> None:
    hub.down = True
    assert phone_link.turn_off(db, pair[0], make) is False and not phone_link.linked(db)


def test_a_silent_github_is_said_and_tried_again(db: Session, pair: tuple[User, Handset], hub: FakeGitHub, make: phone_link.Factory) -> None:
    hub.down = True
    phone_link.wrote()
    with pytest.raises(DataRepoError):
        phone_link.sync(db, make)
    assert "ξαναδοκιμάσω" in phone_link.view(db)["error"]
    hub.down = False
    n = len(hub.seen)
    phone_link.sync(db, make)
    assert phone_link.view(db)["error"] is None and any(p.endswith("/git/blobs") for _, p in hub.seen[n:])
    hub.token = "other"  # deleted on GitHub
    with pytest.raises(DataRepoError, match="δεν ισχύει"):
        phone_link.sync(db, make)


def test_a_restore_keeps_todays_link(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    u, _ = pair
    run = backups.create(db)
    old = backups.file_path(db, run.file_name or "").read_bytes()
    phone_link.turn_off(db, u, make)
    backups.restore(db, old)
    assert not phone_link.linked(db)
    phone_link.turn_on(db, u, TOKEN, make)
    key = phone_link._secret(db)
    backups.restore(db, old)
    db.expire_all()
    assert phone_link._secret(db) == key and phone_link.view(db)["on"]


def test_the_owner_is_told_once(db: Session, pair: tuple[User, Handset], make: phone_link.Factory) -> None:
    _, phone = pair
    phone.do(lambda d, me: d.add(Reminder(user_id=me.id, due_at=utcnow(), data={"text": "να δω το SOL"})))
    phone.push()
    phone_link.tick(db, factory=make)
    phone_link.tick(db, factory=make)
    told = [n for n in db.scalars(select(Notification)) if n.link == "/devices#phone"]
    assert len(told) == 1 and "SOL" not in told[0].title + told[0].body
    assert phone_link.view(db)["waiting"][0]["entries"][0]["lines"] == ["Υπενθύμιση: να δω το SOL"]


def test_the_phone_opens_without_a_password_and_only_there(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import main
    from app.api import deps

    _user(db)
    assert client.get("/api/portfolio").status_code == 401
    for m in (main, deps, automation):
        monkeypatch.setattr(m, "on_phone", lambda: True)
    assert client.get("/api/portfolio").status_code == 200
    for method, path in (("POST", "/api/auth/password"), ("POST", "/api/system/backups/restore"), ("PUT", "/api/agent/claude-key"), ("POST", "/api/spend/budgets"),
                         ("POST", "/api/privacy/delete-financial-data"), ("POST", "/api/phone/on"), ("POST", "/api/revolut-x/key"), ("PUT", "/api/desktop"), ("POST", "/api/updates/install")):
        r = client.request(method, path, json={})
        assert (r.status_code, r.json()["detail"]) == (403, phone_app.ON_COMPUTER), path
    assert client.post("/api/watchlist", json={"coingecko_id": "nothing"}).status_code == 404
