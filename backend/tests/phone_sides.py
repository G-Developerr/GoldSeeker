# ruff: noqa: E501
"""The two devices of the link for tests: the computer (the database of the test) and a phone with its own, between them a
GitHub that lives in memory."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable, Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.system import APP_VERSION
from app.core import crypto
from app.core import db as core_db
from app.core.crypto import Cipher, generate_key
from app.core.db import session_factory, utcnow
from app.models import (
    Notification,
    PortfolioTransaction,
    ProviderSecret,
    ResearchCycle,
    User,
    UserSession,
    Venue,
    WatchlistItem,
)
from app.providers.data_repo import DataRepo, NotThere, as_text
from app.services import phone_app, phone_data, phone_link, portfolio, proofs
from app.services.app_settings import set_setting
from tests.fake_github import REPO, TOKEN, FakeGitHub

COINS = {"BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana"}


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
    """The real program of the phone, and phone/worker.js in a few lines: what it does with the repository."""

    def __init__(self, folder: Path, hub: FakeGitHub) -> None:
        self.side, self.hub, self.folder = Side(), hub, folder
        self.kept: dict[str, bytes] = {}  # files of the copy that stay on the device
        self.came = 0  # how many of them came down
        with self.side.here():
            self.app = phone_app.Phone(folder)
            self.app.open()

    @property
    def device(self) -> str:
        return self.app.st["device"]

    @property
    def api(self) -> DataRepo:
        return DataRepo(REPO, self.app.st["token"], self.hub.transport())

    def pair(self, qr: str) -> None:
        with self.side.here():
            self.app.pair(qr)

    def pull(self) -> str:
        api = self.api
        heads = api.heads()
        with self.side.here():
            over = self.app.view()["over"]
            try:
                d = self.app.look((api.read(heads["pc"]) if "pc" in heads else None) or b"")
            except phone_data.WrongKey:
                if over not in heads:
                    raise
                d = self.app.look(api.read(heads[over]) or b"", over)
            if "need" not in d:
                return next(iter(d))
            self.kept = {sha: b for sha, b in self.kept.items() if sha in d["keep"]}
            assert self.app.adopt({sha: self._file(sha) for sha in d["need"]})
            return "taken"

    def _file(self, sha: str) -> bytes:
        if sha not in self.kept:
            self.kept[sha] = self.api.file(sha) or b""
            self.came += 1
        return self.kept[sha]

    def push(self) -> None:
        api, branch, given, again = self.api, f"phone-{self.device}", None, False
        while True:
            with self.side.here():
                out = self.app.out(given, again)
            if "texts" in out:
                given, again = dict(zip(out["texts"], api.keep(list(out["texts"].values())), strict=True)), False
                continue
            try:
                commit = api.put(out["main"], out["files"])
                break
            except NotThere:
                assert not again
                given, again = None, True
        api.show(branch, commit, branch in api.heads())

    def push_as_it_is(self) -> None:
        """A file that the phone's own program would not make."""
        st, branch, now = self.app.st, f"phone-{self.device}", utcnow().isoformat()
        blob = phone_data.lock(self.app._key(), branch, {"format": phone_data.FORMAT, "device": self.device, "name": "iPhone", "app_version": APP_VERSION, "at": now,
                                                         "base": st["base"], "files": {}, "entries": st["entries"]})
        self.api.show(branch, self.api.put(as_text(blob)), branch in self.api.heads())

    def paper(self, doc_id: int) -> bytes:
        """A paper is opened on the phone."""
        with self.side.here(), session_factory()() as db:
            me = db.scalars(select(User)).one()
            try:
                return proofs.read(db, me, doc_id)[2]
            except proofs.NotHere as e:
                self.app.bring({sha: self._file(sha) for sha in self.app.blobs_of(e.missing)})
                return proofs.read(db, me, doc_id)[2]

    def do(self, act: Callable[[Session, User], Any]) -> Any:
        """An action of the owner on the phone, written down like phone/boot.py does it."""
        with self.side.here(), session_factory()() as db:
            before = self.app.before()
            out = act(db, db.scalars(select(User)).one())
            db.commit()
            self.app.after(before)
            return out

    def see(self, look: Callable[[Session, User], Any]) -> Any:
        with self.side.here(), session_factory()() as db:
            return look(db, db.scalars(select(User)).one())

    def closed_and_opened(self) -> None:
        with self.side.here():
            core_db.get_engine().dispose()
            self.app = phone_app.Phone(self.folder)
            self.app.open()


def new_user(db: Session) -> User:
    u = User(username="owner", password_hash="secret-hash", totp_secret="TOTPKEY", totp_enabled=True)
    db.add(u)
    db.commit()
    return u


def scan(db: Session, days_ago: float = 0) -> ResearchCycle:
    at = utcnow() - timedelta(days=days_ago)
    c = ResearchCycle(status="completed", started_at=at, finished_at=at, heartbeat_at=at, engine_version="t")
    db.add(c)
    db.commit()
    return c


def venue(db: Session) -> None:
    db.add(Venue(key="crypto_com", name="Crypto.com", fee_model="maker_taker", maker_fee_pct=Decimal("0.25"), taker_fee_pct=Decimal("0.5"), is_active=True, enabled=True))
    db.commit()


def buy(db: Session, u: User, sym: str = "BTC", qty: str = "0.01", price: str = "50000", days: float = 2, kind: str = "buy", **more: Any) -> PortfolioTransaction:
    return portfolio.add_transaction(db, u, kind=kind, symbol=sym, quantity=Decimal(qty), price_eur=Decimal(price), fee_eur=Decimal("1"),
                                     executed_at=utcnow() - timedelta(days=days), coingecko_id=COINS[sym], **more)


def sell(db: Session, u: User, sym: str, qty: str, price: str, days: float = 0) -> PortfolioTransaction:
    return buy(db, u, sym, qty, price, days, "sell")


def qr(db: Session) -> str:
    s = phone_link._secret(db)
    assert s
    return phone_link.pairing(s)


def linked(db: Session, u: User, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> Handset:
    """The link is opened, and a phone takes its first copy."""
    set_setting(db, "backups", {"dir": str(tmp_path / "copies")})
    db.commit()
    phone_link.turn_on(db, u, TOKEN, make)
    phone = Handset(tmp_path / "phone", hub)
    phone.pair(qr(db))
    assert phone.pull() == "taken"
    return phone


def set_up(db: Session, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> tuple[User, Handset]:
    u = new_user(db)
    venue(db)
    scan(db)
    buy(db, u)
    db.add(WatchlistItem(user_id=u.id, coingecko_id="solana", symbol="SOL", name="Solana", note="μια σκέψη"))
    db.add(Notification(user_id=u.id, kind="system", dedup_key="a", title="τίτλος", body="κείμενο"))
    db.add(UserSession(user_id=u.id, token_hash="h", expires_at=utcnow()))
    db.add(ProviderSecret(provider_key="anthropic", secret="sk-very-secret"))
    set_setting(db, "agent.name", "Τζίνι")
    return u, linked(db, u, hub, make, tmp_path)


@pytest.fixture
def pair(db: Session, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> tuple[User, Handset]:
    """A computer with some data and a phone that just took its copy."""
    return set_up(db, hub, make, tmp_path)


@pytest.fixture
def pc(hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> Iterator[tuple[Session, User, Handset]]:
    """The same with a database in a file, like the desktop app: every thread has a connection of its own."""
    if core_db.get_engine().dialect.name == "sqlite":
        core_db.configure_engine(core_db.sqlite_url(tmp_path / "pc.db"))
        core_db.Base.metadata.create_all(core_db.get_engine())
    with session_factory()() as db:
        yield (db, *set_up(db, hub, make, tmp_path))


def sizes(db: Session) -> list[str]:
    """The trades of this side, in a few letters."""
    db.expire_all()
    return sorted(f"{t.kind}:{t.symbol}:{t.quantity.normalize():f}" for t in portfolio.transactions(db, db.scalars(select(User)).one()))


def asked(db: Session, u: User) -> list[str]:
    """Every line that the owner is asked about."""
    db.expire_all()
    return [line for w in phone_link.view(db, u)["waiting"] for e in w["entries"] for line in e["lines"]]


def answer(db: Session, u: User, yes: bool = True, also: Iterable[int] = ()) -> dict[str, Any]:
    """What the page sends when the button is pressed."""
    db.expire_all()
    w = phone_link.view(db, u)["waiting"][0]
    return phone_link.answer(db, u, w["device"], w["upto"], yes, w["seal"], also)


def goes_to_the_computer(db: Session, phone: Handset, make: phone_link.Factory) -> int:
    phone.push()
    return phone_link.sync(db, make)
