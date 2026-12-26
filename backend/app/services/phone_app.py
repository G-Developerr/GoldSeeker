# ruff: noqa: E501
"""GoldSeeker by itself on the owner's phone (phone/): everything here runs only there.

The data is a whole copy of the computer's, plus what the owner did on the phone since. Each action of the owner is
written down as an entry (services/phone_data.py) and sent, locked, to the owner's private repository, where the
computer finds it. When a newer copy arrives the phone takes it and lays its waiting entries on top, so nothing the
owner wrote disappears before the computer has answered.

What the app does by itself on the phone (scans, notifications) is not sent: the computer does its own.

The repository itself is read and written by phone/worker.js, which knows nothing about what is in the files.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.core.db import Base, configure_engine, get_engine, session_factory, sqlite_url, utcnow
from app.models import MarketPicture, ResearchCycle, User
from app.providers.base import in_a_hurry
from app.services import (
    automation,
    backups,
    guard,
    jobs,
    landscape,
    paper,
    phone_data,
    phone_link,
    phone_numbers,
    phone_units,
    phone_words,
    proofs,
    race,
    reminders,
    research,
)
from app.services.venues import seed_venues

log = logging.getLogger("goldseeker.phone_app")

STATE = "phone.json"
DB = "goldseeker.db"
NEXT = "next.db"
REPO_RE = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
ON_COMPUTER = "Αυτό γίνεται μόνο στον υπολογιστή."
STRANGE = "Το αντίγραφο δεν ανοίγει με αυτό το κλειδί. Κάνε ξανά τη σύνδεση από τον υπολογιστή."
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
    return hashlib.sha256(repr([(t.name, [(c.name, str(c.type), c.nullable) for c in t.columns]) for t in Base.metadata.sorted_tables]).encode()).hexdigest()[:16]


def _remove(path: Path) -> None:
    for tail in ("", "-wal", "-shm", "-journal"):
        Path(f"{path}{tail}").unlink(missing_ok=True)


def _carry_over(old: Path, new: Path) -> None:
    """The same rows in this version's layout. The computer keeps the originals, so no history of changes is needed."""
    from sqlalchemy import MetaData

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
                rows = [{**r, **{n: phone_data.locked(c, phone_data.default(c)) for n, c in rest.items()}} for r in src.execute(select(raw)).mappings()]
                if rows:
                    dst.execute(insert(whole), rows)
    finally:
        a.dispose()
        b.dispose()


def _whole(file: Path) -> bool:
    """With the owner in it: an empty file is a good database too."""
    if not file.is_file():
        return False
    try:
        with contextlib.closing(sqlite3.connect(file)) as con:
            return con.execute("SELECT count(*) FROM users").fetchone()[0] > 0 and con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        return False


class Phone:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / STATE
        self.st: dict[str, Any] = json.loads(file.read_text("utf-8")) if file.is_file() else {}
        self.numbers = phone_numbers.Numbers(self.st.pop("numbers", None))
        self.saves = 0  # phone/boot.py: whether the browser has kept the latest one
        self._new: dict[str, Any] | None = None  # a copy that was opened, until its pieces are here

    # ---- what is kept

    def save(self) -> None:
        tmp = self.folder / f"{STATE}.tmp"
        tmp.write_text(json.dumps({**self.st, "numbers": self.numbers.kept()}, ensure_ascii=False), "utf-8")
        tmp.replace(self.folder / STATE)
        self.saves += 1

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
        self.numbers.watch(session_factory())

    def _swap(self) -> None:
        get_engine().dispose()
        _remove(self.db_file)
        (self.folder / NEXT).replace(self.db_file)
        self._engine()  # the last prices stay: they are of the market, not of this copy
        guard.reset()

    # ---- pairing

    def pair(self, text: str, name: str = "iPhone") -> None:
        """From the QR code on the computer's screen. The code of the same link again: only the key of GitHub may be new. Of another
        link: what waits here stays, and waits for the computer that gave this code."""
        try:
            d = json.loads(text)
            ok = d["goldseeker"] == 1 and REPO_RE.match(d["repo"]) and re.fullmatch(r"github_pat_[A-Za-z0-9_]{20,250}", d["token"]) and len(base64.urlsafe_b64decode(d["key"])) == 32
        except (KeyError, TypeError, ValueError):
            ok = False
        if not ok:
            raise PairError("Αυτός δεν είναι ο κωδικός σύνδεσης του GoldSeeker. Είναι στον υπολογιστή, στη σελίδα «Κινητό & τάμπλετ».")
        link = {"repo": d["repo"], "token": d["token"], "key": d["key"]}
        self._new = None  # opened with the old one
        if self.st.get("key") == d["key"]:
            self.st.update(link)
        else:
            kept = {k: self.st[k] for k in ("device", "n", "entries")} if self.paired else {"device": os.urandom(8).hex(), "n": 0, "entries": []}
            self.st = {**link, **kept, "name": name[:40], "base": self.st.get("base") if self.paired else None, "new": True, "held": {}, "files": {}, "same": {}, "results": [],
                       "layout": _layout(), "trial": False}
        self.save()

    def trial(self) -> None:
        """An empty app, to see that the phone runs it. Nothing leaves it."""
        self._new = None
        self.st = {"trial": True, "layout": _layout(), "entries": [], "same": {}, "n": 0, "results": []}
        with session_factory()() as db:
            seed_venues(db)
            if db.scalar(select(func.count()).select_from(User)) == 0:
                db.add(User(username="iphone", password_hash=phone_data.NO_PASSWORD))
                db.commit()
        self.save()

    def wipe(self) -> None:
        self._new = None
        self.st = {"layout": _layout()}
        self.numbers = phone_numbers.Numbers({"free": self.numbers.free})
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
        return base64.urlsafe_b64decode(self.st["key"])

    # ---- a newer copy

    def look(self, blob: bytes, branch: str = phone_link.PC) -> dict[str, Any]:
        """The computer's file, before anything changes here. over: the link was closed there, and everything here is erased.
        same: it is already in. Otherwise which files `adopt` needs, and which ones are worth keeping on the device."""
        data = phone_data.unlock(self._key(), branch, blob)
        if data.get("over"):
            self.wipe()
            return {"over": True}
        if data.get("format") != phone_data.FORMAT:
            raise phone_data.DoesNotFit("Ο υπολογιστής έχει νεότερη έκδοση του GoldSeeker. Κλείσε και άνοιξε ξανά την εφαρμογή εδώ, για να έρθει και στο κινητό.")
        base = self.st.get("base")
        # A little older: GitHub may still be giving the one before. A lot older: the clock there was set back, and this is its newest.
        if base and not self.st.get("new") and timedelta(0) <= datetime.fromisoformat(base) - datetime.fromisoformat(data["made_at"]) <= timedelta(minutes=10):
            return {"same": True}
        self._new = data
        return {"need": [data["files"][p] for block in data["tables"].values() for p in block.get("pieces") or []], "keep": list(data["files"].values())}

    def adopt(self, got: dict[str, bytes]) -> bool:
        """The copy that `look` opened takes the place of what is here. `got`: the number of each file in the repository -> its bytes.
        False: while they were on their way the owner read another code, or erased everything here."""
        data, self._new = self._new, None
        if data is None:
            return False
        key, files = self._key(), data["files"]

        def piece(name: str) -> list[Any]:
            return phone_data.unlock_piece(key, name, got[files[name]])

        _remove(self.folder / NEXT)
        with get_engine().connect() as conn:
            self.numbers.remember(conn, self.st["same"])
            own = self._own_messages(conn)
        engine = create_engine(sqlite_url(self.folder / NEXT))
        try:
            Base.metadata.create_all(engine)
            with engine.begin() as conn:
                tables, here = self.numbers.fit(data["tables"], piece)
                phone_data.unpack(conn, {**data, "tables": tables}, piece)
                _keep_messages(conn, own, here)
                if moved := {str(i): n for i, n in here.get("reminders", {}).items() if i != n}:  # its messages carry the computer's number
                    conn.execute(insert(phone_data._table("app_settings")).values(key=reminders.NUMBERS, value=moved))
        finally:
            engine.dispose()
        me = data["devices"].get(self.st["device"]) or {"handled": 0, "gone": [], "answered": [], "results": []}
        self._swap()
        self.numbers.came()
        entries = [e for e in self.st["entries"] if [e["n"], e["at"]] not in me["answered"]]
        n = max(self.st["n"], me["handled"], *me["gone"])
        if any(e["n"] <= me["handled"] or e["n"] in me["gone"] for e in entries):  # this phone went back in time: these numbers are used
            for e in entries:
                n += 1
                e["n"] = n
        self.st.update(base=data["made_at"], pc_version=data.get("app_version"), results=me["results"], entries=entries, n=n, new=False, same={},
                       files={name: sha for name, sha in files.items() if name.startswith("paper-")}, top=max(here.get("notifications", {}).values(), default=0))
        self._lay(entries, [])
        self.save()
        return True

    def _own_messages(self, conn: Connection) -> list[dict[str, Any]]:
        """What this phone told by itself in the last days, as it is stored: a stop, a reminder, a price. They stay with a newer copy, so that
        nothing is told twice and nothing goes away unread. What a scan here told goes: the computer tells of its own scans."""
        t = phone_data._raw("notifications")
        return [dict(r) for r in conn.execute(select(t).where(t.c.id.in_(self.numbers.told)).order_by(t.c.id)).mappings()
                if r["created_at"] > utcnow() - KEEP_MESSAGES]

    def take_scan(self, file: Path, upto: int, base: str | None) -> str:
        """The data as the second engine left it after a scan, with what the owner did here in the meantime. taken | newer (a copy
        came from the computer while it ran: that one stays) | failed"""
        newer, whole = base != self.st.get("base"), _whole(file)
        self.st["lost_scan"] = None if whole else utcnow().isoformat()
        self.save()
        if newer or not whole:
            _remove(file)
            with session_factory()() as db:
                research.release_interrupted(db)
            return "newer" if newer else "failed"
        later = [e for e in self.st["entries"] if e["n"] > upto]
        with get_engine().connect() as conn:
            self.numbers.remember(conn, self.st["same"], {c["t"] for e in later for c in e["changes"] if c["old"] is None} & set(phone_numbers.NUMBERED))
            own = self._own_messages(conn)
        file.replace(self.folder / NEXT)
        self._swap()
        with get_engine().begin() as conn:
            _keep_messages(conn, own, {})
        self._lay(later, [e for e in self.st["entries"] if e["n"] <= upto])
        self.save()
        with session_factory()() as db:
            status = db.scalar(select(ResearchCycle.status).order_by(ResearchCycle.id.desc()).limit(1))
            return "failed" if status == "failed" else "taken"

    def scan_due(self, now: datetime | None = None) -> bool:
        """Whether one starts by itself. After one that never came back (the phone closed it, no memory, too slow) the next waits as long as
        after one that did: else they would follow each other until the battery ends. The owner's button does not ask here."""
        from app.services import scheduler

        now, lost = now or utcnow(), self.st.get("lost_scan")
        if not self.ready or (lost and abs(now - datetime.fromisoformat(lost)) < AFTER_LOST):
            return False
        with session_factory()() as db:
            return research.running(db) is None and scheduler.next_run_at(db) + SCAN_MARGIN <= now

    def _lay(self, entries: list[dict[str, Any]], there: list[dict[str, Any]]) -> None:
        """The waiting entries on top of the new data, which has those of `there` already."""
        same = self.st["same"]
        born = phone_data.written(there, same)
        with session_factory()() as db:
            self.numbers.measure(db.connection())
            user = owner_of(db)
            assert user is not None
            for unit in phone_units.units(entries):
                [e], fits = phone_data.complete([phone_units.compose(unit)]), False
                try:
                    with phone_data.lock_for(e):
                        phone_data.put_in(db, user, e, same, born, number=self.numbers.again)
                        db.commit()
                    fits = True
                except phone_data.DoesNotFit as x:
                    db.rollback()  # it still waits: the computer says why it was left out
                    log.info("Entry %s does not fit here: %s", e["n"], type(x).__name__)
                except Exception:  # noqa: BLE001 - the new copy is in all the same
                    db.rollback()
                    log.exception("Entry %s could not be laid", e["n"])
                for one in unit:
                    one["fits"] = fits
                born |= phone_data.written(unit, same)

    # ---- papers: their contents come when one is opened

    def blobs_of(self, prints: Iterable[str]) -> list[str]:
        return [sha for p in prints if (sha := self.st["files"].get(f"paper-{p}"))]

    def bring(self, got: dict[str, bytes]) -> None:
        names = {sha: name for name, sha in self.st["files"].items()}
        for sha, blob in got.items():
            raw = phone_data.unseal(self._key(), names[sha], blob)
            proofs.brought[hashlib.sha256(raw).hexdigest()] = raw

    # ---- what the owner does here

    def before(self) -> phone_data.State:
        with get_engine().connect() as conn:
            return phone_data.state(conn)

    def after(self, before: phone_data.State) -> bool:
        """Write down what an action changed. True when there is something to send."""
        if not self.ready:
            return False
        with get_engine().connect() as conn:
            found = phone_data.changes(conn, before, phone_data.state(conn), self.st.get("top") or 0)
        if not found:
            return False
        e = {"n": self.st["n"] + 1, "at": utcnow().isoformat(), "base": self.st.get("base"), "changes": found}
        with session_factory()() as db:
            user = owner_of(db)
            assert user is not None
            e["lines"] = phone_words.lines(e, phone_words.Known(db, user))
        self.st["n"] = e["n"]
        self.st["entries"].append(e)
        if self.st.get("trial"):
            self.st["entries"] = self.st["entries"][-100:]  # only for a scan that may be under way: nobody waits for them
        self.save()
        return self.paired

    def out(self, given: dict[str, str] | None = None, again: bool = False) -> dict[str, Any]:
        """What goes to the repository. First the papers that it does not have yet, each a file of its own (`texts`), so that they travel
        once and not with every change. `given`: the numbers that it gave them. When none is missing: the main file.
        `again`: it does not find what it had."""
        from app.api.system import APP_VERSION

        key, papers, entries = self._key(), {}, []
        for e in self.st["entries"]:
            changes = []
            for c in e["changes"]:
                if c["t"] == "proof_documents" and c["old"] is None and c["new"]["content"]:
                    papers[f"paper-{c['new']['data']['sha256']}"] = c["new"]["content"]
                    c = {**c, "new": {**c["new"], "content": ""}}
                changes.append(c)
            entries.append({"n": e["n"], "at": e["at"], "base": e["base"], "changes": changes})
        held = {name: sha for name, sha in {**({} if again else self.st["held"]), **(given or {})}.items() if name in papers}
        if held != self.st["held"]:
            self.st["held"] = held
            self.save()
        if texts := {name: _text(phone_data.seal(key, name, base64.b64decode(content))) for name, content in papers.items() if name not in held}:
            return {"texts": texts}
        main = phone_data.lock(key, f"phone-{self.st['device']}", {
            "format": phone_data.FORMAT, "device": self.st["device"], "name": self.st["name"], "app_version": APP_VERSION, "at": utcnow().isoformat(),
            "base": self.st.get("base"), "files": held, "entries": entries})
        return {"main": _text(main), "files": sorted(set(held.values())), "mark": f"{self.st['n']}:{self.st.get('base')}:{len(entries)}"}

    def view(self) -> dict[str, Any]:
        entries = [] if self.st.get("trial") else self.st.get("entries") or []
        return {"paired": self.paired, "ready": self.ready, "trial": bool(self.st.get("trial")), "base": self.st.get("base"), "pc_version": self.st.get("pc_version"),
                "n": self.st.get("n") or 0, "repo": self.st.get("repo"), "token": self.st.get("token"), "device": self.st.get("device"),
                "over": phone_link.over_branch(self._key()) if self.paired else None,
                "waiting": [{"at": e["at"], "lines": e["lines"], "fits": e.get("fits", True)} for e in entries if e["lines"]], "results": [r for r in self.st.get("results") or [] if r["lines"]][-12:]}


def _text(blob: bytes) -> str:
    return base64.b64encode(blob).decode()


SCAN_MARGIN = timedelta(minutes=15)  # with the computer on, its own scan arrives first
AFTER_LOST = timedelta(hours=3)
KEEP_MESSAGES = timedelta(days=7)
ABOUT = re.compile(r"^(reminder|wait):(\d+)(.*)$", re.DOTALL)  # messages that carry the number of what they are about
TABLE_OF = {"reminder": "reminders", "wait": "waits"}


def _keep_messages(conn: Connection, own: list[dict[str, Any]], here: dict[str, dict[int, int]]) -> None:
    """`own` in the other database too. What it has already is the same message: read here, read there. `here`: see
    phone_numbers.fit."""
    t = phone_data._raw("notifications")
    owner = conn.execute(select(func.min(phone_data._table("users").c.id))).scalar()
    there = {}
    for i, k in conn.execute(select(t.c.id, t.c.dedup_key)):
        m = ABOUT.match(k)
        there[f"{m[1]}:{here.get(TABLE_OF[m[1]], {}).get(int(m[2]), m[2])}{m[3]}" if m else k] = i
    new = [{**r, "user_id": owner} for r in own if r["dedup_key"] not in there]
    if new:
        conn.execute(insert(t), new)
    for r in own:
        if r["read_at"] is not None and (i := there.get(r["dedup_key"])):
            conn.execute(t.update().where(t.c.id == i, t.c.read_at.is_(None)).values(read_at=r["read_at"]))


# ------------------------------------------------------------------ what runs by itself


def small_tick(job: str, now: datetime | None = None) -> None:
    """Every minute while the app is open: the owner's stops, reminders, prices. The computer keeps the paper account. One job
    in each call, and none of them waits long for a source: the pages answer in between."""
    with in_a_hurry(glance=True), session_factory()() as db:
        if db.scalar(select(func.count()).select_from(User)) == 0:
            return
        if job == "guard":
            jobs.run(db, "guard", automation.run_guard, now, paper.default_prices, automation.channels.default_factory, sensitive=True)
        elif job == "reminders":
            jobs.run(db, "reminders", reminders.run, now, automation.channels.default_factory, sensitive=True)
        else:
            jobs.run(db, "prices", automation.run_prices, now, paper.default_prices, automation.channels.default_factory, sensitive=True)


def scan(cycle_id: int | None = None, now: datetime | None = None, runner: Callable[[int], None] | None = None) -> None:
    """One round of research and the report, in the second engine. A number: the owner asked for it and it is already written
    down as running."""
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


def pictures(force: bool = False, now: datetime | None = None) -> str:
    """The networks, the sectors and the race of the rules: minutes of waiting for sources that ask for slowness. In the second
    engine too, but after the scan has been handed over. Returns the readings for `take_pictures`."""
    with session_factory()() as db:
        if force or landscape.due(db, now):
            jobs.run(db, "landscape", landscape.refresh, landscape.default_sources, force)
        jobs.run(db, "race", race.refresh, automation.outcomes.default_source, now)
        t = phone_data._table("market_pictures")
        rows = db.execute(select(t).where(t.c.key.in_([*landscape.PICTURES, race.KEY]))).mappings()
        return json.dumps([{c.name: phone_data._plain(c, r[c.name]) for c in t.columns} for r in rows])


def take_pictures(text: str) -> None:
    """In the first engine. A reading that came meanwhile from the computer stays when it is newer."""
    t = phone_data._table("market_pictures")
    with session_factory()() as db:
        for given in json.loads(text):
            r = {c.name: phone_data._value(c, given[c.name]) for c in t.columns}
            had = db.get(MarketPicture, r["key"])
            if had is None or had.attempted_at < r["attempted_at"]:
                db.merge(MarketPicture(**r))
        db.commit()


def owner_of(db: Session) -> User | None:
    """The phone has no sign-in: the pairing is the key, and the phone's own lock guards it."""
    return db.scalars(select(User).order_by(User.id)).first()
