# ruff: noqa: E501
"""GoldSeeker by itself on the owner's phone (phone/): everything here runs only there.

The data is a whole copy of the computer's, plus what the owner did on the phone since. Each action of the owner is
written down as an entry (services/phone_data.py) and sent, locked, to the owner's private repository, where the
computer finds it. When a newer copy arrives the phone takes it and lays its waiting entries on top, so nothing the
owner wrote disappears before the computer has answered.

What the app does by itself on the phone (scans, notifications) is not sent: the computer does its own.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import Base, configure_engine, get_engine, session_factory, sqlite_url, utcnow
from app.models import Notification, User
from app.services import automation, backups, guard, jobs, live_prices, paper, phone_data, reminders, research
from app.services.venues import seed_venues

log = logging.getLogger("goldseeker.phone_app")

STATE = "phone.json"
DB = "goldseeker.db"
NEXT = "next.db"
REPO_RE = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
ON_COMPUTER = "Αυτό γίνεται μόνο στον υπολογιστή."
# What the owner can do on the phone. Everything else that changes something stays on the computer: the account and
# its safety, keys of other services, backups, updates, Rule #1.
ALLOWED = re.compile(
    r"^/api/(portfolio/(transactions|fund|import)|watchlist|opportunities/scenarios|check|risk/weights|intelligence|notifications/(\d+/read|read-all|settings)$"
    r"|reminders|learning/(paper|benchmark)|journal|waits|plan|tax/documents|finance|venues|research|market/landscape|wallets|news|agent/(chat|messages)|today/visit"
    r"|improvements(/page-error|/send|/\d+(/send)?)?$)")


def allowed(method: str, path: str) -> bool:
    return method in ("GET", "HEAD", "OPTIONS") or ALLOWED.match(path) is not None


class PairError(Exception):
    """Greek, safe to show."""


# ------------------------------------------------------------------ the files


def _layout() -> str:
    import hashlib

    return hashlib.sha256(repr([(t.name, [(c.name, str(c.type), c.nullable) for c in t.columns]) for t in Base.metadata.sorted_tables]).encode()).hexdigest()[:16]


def _remove(path: Path) -> None:
    for tail in ("", "-wal", "-shm", "-journal"):
        Path(f"{path}{tail}").unlink(missing_ok=True)


def _default(c: Any) -> Any:
    """What a column gets that the older layout did not have."""
    if c.default is not None:
        return c.default.arg(None) if callable(c.default.arg) else c.default.arg
    if c.nullable:
        return None
    return {"int": 0, "float": 0.0, "bool": False, "dict": {}, "list": []}.get(getattr(c.type, "python_type", str).__name__, "")


def _carry_over(old: Path, new: Path) -> None:
    """The same rows in this version's layout. The computer keeps the originals, so no history of changes is needed."""
    from sqlalchemy import MetaData, create_engine, insert

    with sqlite3.connect(old) as con:
        have = {t: {r[1] for r in con.execute(f'PRAGMA table_info("{t}")')} for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    a, b = create_engine(sqlite_url(old)), create_engine(sqlite_url(new))
    try:
        Base.metadata.create_all(b)
        with a.connect() as src, b.begin() as dst:
            for t in Base.metadata.sorted_tables:
                cols = [c for c in t.columns if c.name in have.get(t.name, ())]
                if not cols:
                    continue
                raw, whole = backups._raw_table(t, MetaData(), [c.name for c in cols]), backups._raw_table(t, MetaData())
                rest = {c.name: c for c in t.columns if c not in cols}
                rows = [{**r, **{n: _default(c) for n, c in rest.items()}} for r in src.execute(select(raw)).mappings()]
                if rows:
                    dst.execute(insert(whole), rows)
    finally:
        a.dispose()
        b.dispose()


class Phone:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / STATE
        self.st: dict[str, Any] = json.loads(file.read_text("utf-8")) if file.is_file() else {}

    # ---- what is kept

    def save(self) -> None:
        tmp = self.folder / f"{STATE}.tmp"
        tmp.write_text(json.dumps(self.st, ensure_ascii=False), "utf-8")
        tmp.replace(self.folder / STATE)

    @property
    def db_file(self) -> Path:
        return self.folder / DB

    def open(self) -> None:
        """At the start: the data as it was left, in this version's layout."""
        if not self.db_file.is_file():
            self._engine()
            Base.metadata.create_all(get_engine())
        elif self.st.get("layout") != _layout():
            _remove(self.folder / NEXT)
            _carry_over(self.db_file, self.folder / NEXT)
            self._swap()
        else:
            self._engine()
        self.st["layout"] = _layout()
        self.save()

    def _engine(self) -> None:
        configure_engine(sqlite_url(self.db_file))

    def _swap(self) -> None:
        get_engine().dispose()
        _remove(self.db_file)
        (self.folder / NEXT).replace(self.db_file)
        self._engine()
        live_prices.reset()
        guard.reset()

    # ---- pairing

    def pair(self, text: str, name: str = "iPhone") -> None:
        """From the QR code on the computer's screen."""
        import base64

        try:
            d = json.loads(text)
            ok = d["goldseeker"] == 1 and REPO_RE.match(d["repo"]) and re.fullmatch(r"github_pat_[A-Za-z0-9_]{20,250}", d["token"]) and len(base64.urlsafe_b64decode(d["key"])) == 32
        except (KeyError, TypeError, ValueError):
            ok = False
        if not ok:
            raise PairError("Αυτός δεν είναι ο κωδικός σύνδεσης του GoldSeeker. Είναι στον υπολογιστή, στη σελίδα «Κινητό & τάμπλετ».")
        self.st = {"device": os.urandom(8).hex(), "name": name[:40], "repo": d["repo"], "token": d["token"], "key": d["key"], "base": None, "n": 0,
                   "entries": [], "ids": {}, "results": [], "layout": _layout(), "trial": False}
        self.save()

    def trial(self) -> None:
        """An empty app, to see that the phone runs it. Nothing leaves it."""
        self.st = {"trial": True, "layout": _layout(), "entries": [], "ids": {}, "n": 0, "results": []}
        with session_factory()() as db:
            seed_venues(db)
            if db.scalar(select(func.count()).select_from(User)) == 0:
                db.add(User(username="iphone", password_hash=phone_data.NO_PASSWORD))
                db.commit()
        self.save()

    def wipe(self) -> None:
        self.st = {"layout": _layout()}
        get_engine().dispose()
        for name in (DB, NEXT):
            _remove(self.folder / name)
        self._engine()
        Base.metadata.create_all(get_engine())
        self.save()

    @property
    def paired(self) -> bool:
        return bool(self.st.get("key"))

    @property
    def ready(self) -> bool:
        return bool(self.st.get("trial") or self.st.get("base"))

    def _key(self) -> bytes:
        import base64

        return base64.urlsafe_b64decode(self.st["key"])

    # ---- a newer copy

    def adopt(self, blob: bytes) -> str:
        """taken | same | over (the link was closed on the computer and everything here is erased)"""
        data = phone_data.unlock(self._key(), "pc", blob)
        if data.get("over"):
            self.wipe()
            return "over"
        base = self.st.get("base")  # one from the future was made with a wrong clock: it must not block the next ones
        if base and data["made_at"] <= base <= (utcnow() + timedelta(minutes=10)).isoformat():
            return "same"
        _remove(self.folder / NEXT)
        from sqlalchemy import create_engine

        engine = create_engine(sqlite_url(self.folder / NEXT))
        try:
            Base.metadata.create_all(engine)
            with engine.begin() as conn:
                phone_data.unpack(conn, data)
        finally:
            engine.dispose()
        me = (data.get("devices") or {}).get(self.st["device"]) or {"handled": 0, "ids": {}, "results": []}
        self._swap()
        self.st.update(base=data["made_at"], pc_version=data.get("app_version"), results=me["results"],
                       entries=[e for e in self.st["entries"] if e["n"] > me["handled"]])
        self._lay(self.st["entries"], dict(me["ids"]))
        return "taken"

    def take_scan(self, file: Path, upto: int, base: str | None) -> bool:
        """The data as the second engine left it after a scan, with what the owner did here in the meantime. False when
        it brought nothing, or a newer copy came from the computer while it ran: that one stays."""
        if base != self.st.get("base") or not file.is_file():
            file.unlink(missing_ok=True)
            with session_factory()() as db:
                research.release_interrupted(db)
            return False
        with sqlite3.connect(file) as con:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return False
        known = {token: i for ids in self.st["ids"].values() for i, token in ids.items()}
        file.replace(self.folder / NEXT)
        self._swap()
        self._lay([e for e in self.st["entries"] if e["n"] > upto], known, keep=True)
        return True

    def _lay(self, entries: list[dict[str, Any]], known: dict[str, int], keep: bool = False) -> None:
        """The waiting entries on top of the new data."""
        with session_factory()() as db:
            user = db.scalars(select(User)).first()
            assert user is not None
            for e in entries:
                try:
                    phone_data.put_in(db, user, e, known)
                    db.commit()
                except phone_data.DoesNotFit as x:
                    db.rollback()  # it still waits: the computer says why it was left out
                    log.info("Entry %s does not fit here: %s", e["n"], type(x).__name__)
            top = db.scalar(select(func.max(Notification.id))) or 0
        born = phone_data.names_of(self.st["entries"])
        table = {c["id"]: c["t"] for e in self.st["entries"] for c in e["changes"] if isinstance(c["id"], str)}
        ids: dict[str, dict[int, str]] = {}
        for token, i in known.items():
            if token in born:
                ids.setdefault(table[token], {})[i] = token
        self.st["ids"] = ids
        if not keep:
            self.st["top"] = top
        self.save()

    # ---- what the owner does here

    def before(self) -> phone_data.State:
        with get_engine().connect() as conn:
            return phone_data.state(conn)

    def after(self, before: phone_data.State) -> bool:
        """Write down what an action changed. True when there is something to send."""
        if not self.ready:
            return False
        n = self.st["n"] + 1
        ids = {t: {int(i): token for i, token in x.items()} for t, x in self.st["ids"].items()}
        with get_engine().connect() as conn:
            found = phone_data.changes(conn, before, phone_data.state(conn), ids, n, self.st.get("top") or 0)
        if not found:
            return False
        self.st.update(n=n, ids=ids)
        self.st["entries"].append({"n": n, "at": utcnow().isoformat(), "changes": found})
        if self.st.get("trial"):
            self.st["entries"] = self.st["entries"][-100:]  # only for a scan that may be under way: nobody waits for them
        self.save()
        return self.paired

    def outgoing(self) -> bytes:
        from app.api.system import APP_VERSION

        return phone_data.lock(self._key(), f"phone-{self.st['device']}", {
            "format": phone_data.FORMAT, "device": self.st["device"], "name": self.st["name"], "app_version": APP_VERSION, "at": utcnow().isoformat(),
            "base": self.st.get("base"), "entries": self.st["entries"]})

    def view(self) -> dict[str, Any]:
        entries = [] if self.st.get("trial") else self.st.get("entries") or []
        waiting = [{"at": e["at"], "lines": lines} for e in entries if (lines := phone_data.lines(e))]
        return {"paired": self.paired, "ready": self.ready, "trial": bool(self.st.get("trial")), "base": self.st.get("base"), "pc_version": self.st.get("pc_version"),
                "n": self.st.get("n") or 0, "repo": self.st.get("repo"), "token": self.st.get("token"), "device": self.st.get("device"),
                "waiting": waiting, "results": [r for r in self.st.get("results") or [] if r["lines"]][-12:]}


# ------------------------------------------------------------------ what runs by itself


def small_tick(now: datetime | None = None) -> None:
    """Every minute while the app is open: prices, the owner's stops, reminders. The computer keeps the paper account."""
    with session_factory()() as db:
        if db.scalar(select(func.count()).select_from(User)) == 0:
            return
        jobs.run(db, "guard", automation.run_guard, now, paper.default_prices, automation.channels.default_factory, sensitive=True)
        jobs.run(db, "reminders", reminders.run, now, automation.channels.default_factory, sensitive=True)
        jobs.run(db, "prices", automation.run_prices, now, paper.default_prices, automation.channels.default_factory, sensitive=True)


SCAN_MARGIN = timedelta(minutes=15)  # with the computer on, its own scan arrives first


def scan_due(now: datetime | None = None) -> bool:
    from app.services import scheduler

    now = now or utcnow()
    with session_factory()() as db:
        return research.running(db) is None and scheduler.next_run_at(db) + SCAN_MARGIN <= now


def scan(cycle_id: int | None = None, now: datetime | None = None, runner: Callable[[int], None] | None = None) -> None:
    """One round of research and what follows it, in the second engine. A number: the owner asked for it and it is
    already written down as running."""
    from app.services import scheduler

    if cycle_id is None:
        with session_factory()() as db:
            cycle_id = research.start_cycle(db, "scheduled").id
    (runner or scheduler.run_started_cycle)(cycle_id)
    with session_factory()() as db:
        f = automation.channels.default_factory
        jobs.run(db, "outcomes", automation.run_outcomes, now)
        jobs.run(db, "daily_report", automation.ensure_daily_report, now, f)
        jobs.run(db, "truth", automation.truth.refresh, automation.outcomes.default_source, now)
        jobs.run(db, "landscape", automation.run_landscape)
        jobs.run(db, "race", automation.run_race, now)


def owner_of(db: Session) -> User | None:
    """The phone has no sign-in: the pairing is the key, and the phone's own lock guards it."""
    return db.scalars(select(User).order_by(User.id)).first()
