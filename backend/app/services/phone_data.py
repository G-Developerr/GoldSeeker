# ruff: noqa: E501
"""What travels between the computer and the GoldSeeker of the owner's phone, and how the two fit together.

The computer is the main one. It gives the phone a whole copy (`pack`) and never takes a copy back. What the owner
does on the phone is written down as small entries, one for each action: which rows it added, changed or removed,
with what was there before (`changes`). The computer adds an entry only after the owner's yes, and only where it
still fits (`put_in`): a row that changed on the computer in the meantime keeps what the computer has, and a sale
of something that is no longer held is refused. The phone uses the same `put_in` to lay its own waiting entries
on top of a newer copy.

Never in the copy: the password, the 2FA key, sign-ins, saved keys of other services, the computer's own folders.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import logging
import math
import os
import zlib
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import chain
from typing import Any

from sqlalchemy import JSON, Boolean, Integer, Table, func, insert, null, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.core.crypto import get_cipher
from app.core.db import Base, EncryptedJSON, EncryptedText, utcnow
from app.core.locks import money_lock, paper_lock
from app.models import FundApproval, PaperAccount, PortfolioTransaction, User
from app.services import backups

log = logging.getLogger("goldseeker.phone_data")

FORMAT = 1
SLACK = timedelta(minutes=5)  # between the two clocks
NO_PASSWORD = "!"  # noqa: S105 - matches no password: the phone never asks for one
LEFT_OUT = {"user_sessions", "provider_secrets", "audit_log", "backup_runs", "job_status", "job_failures", "assessment_archives"}
# Settings that belong to one installation. Everything else in `app_settings` is the owner's choices and marks.
SETTINGS_OUT = ("app_updates", "backups", "notify_", "revolut_x", "auth.", "account", "improvements", "phone_", "agent.brain", "agent.ollama")

FULL_SCANS = 8  # a day of scans with every coin; the lists of older ones stay on the computer
SCANS, REPORTS, NEWS, MESSAGES, BACKTESTS = 400, 90, 300, 200, 10
OWN_COIN_SCANS = 40
PIECE = 64_000  # a big table travels in pieces of about this size, before they are packed


class DoesNotFit(Exception):
    """An entry that cannot be added any more. Greek, shown to the owner."""


@dataclass(frozen=True)
class Kind:
    who: tuple[str, ...]  # columns that never change and tell which row it is, on every device, whatever its number
    refs: dict[str, str] = field(default_factory=dict)  # column -> the table it points to
    lists: dict[str, tuple[str, str]] = field(default_factory=dict)  # column -> (key inside it, table): a list of rows
    whole: bool = False  # changed only while all of it is as the owner saw it on the phone; never put together from two sides
    quiet: bool = False  # not worth a question of its own
    only_changes: bool = False  # rows appear on each device by themselves; only what the owner does to them travels


# Every table the owner's own actions write to, parents first.
KINDS: dict[str, Kind] = {
    "app_settings": Kind(("key",)),
    "venues": Kind(("key",)),
    "venue_listings": Kind(("venue_key", "symbol")),
    "financial_profile_versions": Kind(("version",), whole=True),
    "monthly_actuals": Kind(("month",)),
    "monthly_plans": Kind((), whole=True),  # one for each owner
    "watchlist_items": Kind(("coingecko_id",)),
    "wallets": Kind(("network", "created_at")),
    "waits": Kind(("coingecko_id", "started_at"), whole=True),
    "reminders": Kind(("created_at",)),
    "fund_approvals": Kind(("symbol", "created_at"), whole=True),
    "portfolio_transactions": Kind(("created_at", "executed_at", "kind", "symbol", "data"), whole=True),
    "proof_documents": Kind(("created_at", "size"), lists={"data": ("tx_ids", "portfolio_transactions")}),
    "paper_accounts": Kind(("created_at",)),
    "paper_trades": Kind(("executed_at", "kind", "symbol", "data"), refs={"account_id": "paper_accounts", "signal_id": "signal_ledger"}, whole=True),
    "decision_entries": Kind(("created_at", "source"), refs={"tx_id": "portfolio_transactions", "paper_trade_id": "paper_trades"}),
    "improvement_requests": Kind(("uid",), whole=True),
    "agent_messages": Kind(("created_at", "role"), quiet=True),
    "notifications": Kind(("created_at", "dedup_key"), quiet=True, only_changes=True),
}
OTHERS = {"signal_ledger": ("coingecko_id", "created_at")}  # rows of the research that the owner's rows point to
QUIET_SETTINGS = ("visit:", "digest.")
MINE_SETTINGS = ("agent.name", "daily_report_hour", "weekly_review_hour", "scoring.weights", "venue_mode", "notifications:", *QUIET_SETTINGS)
WHOLE_SETTINGS = ("scoring.weights",)  # five numbers that make a hundred
# Times and counts that the app itself moves on: a difference there is not a disagreement.
MOVING = {"checked_at", "updated_at", "last_at", "next_check_at", "told_at", "told_month", "deliveries", "delivery_error", "count", "sent_at", "issue_number", "fixed_in"}
MARKS = {"read_at", "done_at"}  # the same mark, made on both sides
# The same inside a locked column: what the app measured or was told, never what the owner wrote.
BY_ITSELF = {
    "wallets": {"raw", "coins", "unknown", "unlisted", "checked_at", "tried_at", "error", "changed_at"},
    "waits": {"failing", "change_pct"},
    "decision_entries": {"results", "system"},
    "paper_accounts": {"last"},
    "improvement_requests": {"tried", "tried_at", "lost", "reply", "reply_id", "reply_at"},
}
BIG = {("proof_documents", "content")}  # never changes: its length is enough to compare


def _table(name: str) -> Table:
    return Base.metadata.tables[name]


def _pk(name: str) -> str:
    return next(iter(_table(name).primary_key.columns)).name


def _owned(name: str) -> bool:
    return "user_id" in _table(name).columns


# ------------------------------------------------------------------ values


def _plain(col: Any, v: Any) -> Any:
    """A stored value as plain JSON: opened, when it is encrypted here. The whole file is locked with another key."""
    if v is None:
        return None
    if isinstance(col.type, EncryptedJSON):
        return get_cipher().decrypt_json(v)
    if isinstance(col.type, EncryptedText):
        return get_cipher().decrypt(v)
    return backups._enc(v, backups._kind(col))


def _value(col: Any, v: Any) -> Any:
    """The other way: what is given to SQLAlchemy, which locks it with this installation's key."""
    return v if isinstance(col.type, EncryptedJSON | EncryptedText) else backups._dec(v, backups._kind(col))


def _raw(name: str) -> Table:
    from sqlalchemy import MetaData

    return backups._raw_table(_table(name), MetaData())


def _setting_travels(key: str) -> bool:
    return not key.startswith(SETTINGS_OUT)


# ------------------------------------------------------------------ the whole copy


def _wanted(conn: Connection, t: dict[str, Table]) -> dict[str, Any]:
    """Which rows of the big tables the phone needs: table -> condition, on the raw tables of the caller."""
    cyc, a, sig, rep = t["research_cycles"], t["asset_assessments"], t["signal_ledger"], t["daily_reports"]

    def newest(name: str, most: int) -> Any:
        x = t[name]
        return x.c.id.in_(select(x.c.id).order_by(x.c.id.desc()).limit(most).scalar_subquery())

    scans = list(conn.execute(select(cyc.c.id).where(cyc.c.status.in_(("completed", "partial"))).order_by(cyc.c.id.desc()).limit(SCANS)).scalars())
    reports = list(conn.execute(select(rep.c.id).order_by(rep.c.id.desc()).limit(REPORTS)).scalars())
    linked = conn.execute(select(rep.c.cycle_id).where(rep.c.id.in_(reports))).scalars()
    kept = {*scans, *conn.execute(select(sig.c.cycle_id)).scalars(), *(c for c in linked if c is not None)}
    mine = {c for name in ("portfolio_transactions", "watchlist_items", "paper_trades") for c in conn.execute(select(t[name].c.coingecko_id).distinct()).scalars() if c}
    return {
        "research_cycles": cyc.c.id.in_(kept),
        "asset_assessments": a.c.cycle_id.in_(scans[:FULL_SCANS]) | (a.c.coingecko_id.in_(mine) & a.c.cycle_id.in_(scans[:OWN_COIN_SCANS])),
        "daily_reports": rep.c.id.in_(reports),
        "news_items": newest("news_items", NEWS),
        "notifications": newest("notifications", MESSAGES),
        "agent_messages": newest("agent_messages", MESSAGES),
        "backtest_runs": newest("backtest_runs", BACKTESTS) & (t["backtest_runs"].c.status != "running"),
        "supply_snapshots": t["supply_snapshots"].c.day >= (utcnow() - timedelta(days=40)).date(),
        "weekly_reviews": newest("weekly_reviews", 60),
    }


def _slim(name: str, row: dict[str, Any]) -> dict[str, Any]:
    if name == "users":
        return {**row, "password_hash": NO_PASSWORD, "totp_secret": None, "totp_enabled": False, "failed_logins": 0, "locked_until": None}
    return row


def pack(db: Session) -> dict[str, Any]:
    """The copy for the phone, as plain data. One moment for all tables, like a backup. Papers come without their contents:
    the phone brings each one when it is opened (`paper`)."""
    from app.api.system import APP_VERSION

    db.rollback()
    opts = {"isolation_level": "REPEATABLE READ"} if db.get_bind().dialect.name == "postgresql" else {}
    conn = db.connection(execution_options=opts)
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:  # type: ignore[union-attr]
        conn.exec_driver_sql("BEGIN")
    try:
        raws = {name: _raw(name) for name in Base.metadata.tables}
        wanted, out, ids = _wanted(conn, raws), {}, {}
        for t in Base.metadata.sorted_tables:
            if t.name in LEFT_OUT:
                continue
            raw, cols, pk = raws[t.name], list(t.columns), _pk(t.name)
            q = select(*[null().label(c.name) if (t.name, c.name) in BIG else raw.c[c.name] for c in cols]).order_by(raw.c[pk])
            if t.name in wanted:
                q = q.where(wanted[t.name])
            points = {c.name: next(iter(c.foreign_keys)).column.table.name for c in cols if c.foreign_keys}
            rows = []
            for r in conn.execute(q):
                row = {c.name: "" if (t.name, c.name) in BIG else _plain(c, v) for c, v in zip(cols, r, strict=True)}
                if t.name == "app_settings" and not _setting_travels(row["key"]):
                    continue
                gone = [c for c, to in points.items() if row[c] is not None and row[c] not in ids.get(to, ())]
                if any(not t.columns[c].nullable for c in gone):
                    continue  # its parent stayed on the computer
                rows.append(_slim(t.name, {**row, **dict.fromkeys(gone)}))
            ids[t.name] = {row[pk] for row in rows}
            out[t.name] = {"columns": [c.name for c in cols], "rows": [[row[c.name] for c in cols] for row in rows]}
        return {"format": FORMAT, "app_version": APP_VERSION, "made_at": utcnow().isoformat(), "alembic": backups._alembic_rev(conn), "tables": out}
    finally:
        db.rollback()


def papers(data: dict[str, Any]) -> dict[str, int]:
    """The papers of a copy: the print of each file -> its row on the computer."""
    block = data["tables"]["proof_documents"]
    at = {c: i for i, c in enumerate(block["columns"])}
    return {r[at["data"]]["sha256"]: r[at["id"]] for r in block["rows"]}


def paper(db: Session, i: int) -> bytes | None:
    raw = _raw("proof_documents")
    v = db.connection().execute(select(raw.c.content).where(raw.c.id == i)).scalar()
    return base64.b64decode(get_cipher().decrypt(v)) if v else None


def _dump(v: Any) -> str:
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def split(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, bytes]]:
    """(the copy without the rows of its big tables, the pieces with those rows). A piece holds the rows of a fixed range of
    numbers, so old scans and reports make the same piece every time: it goes up once and comes down once."""
    tables, pieces = {}, {}
    for name, block in data["tables"].items():
        texts, at = [_dump(r) for r in block["rows"]], block["columns"].index(_pk(name))
        size = sum(map(len, texts))
        if size <= PIECE:
            tables[name] = block
            continue
        step = 2 ** max(0, round(math.log2(PIECE * len(texts) / size)))
        ranges: dict[int, list[str]] = {}
        for r, text in zip(block["rows"], texts, strict=True):
            ranges.setdefault(r[at] // step if isinstance(r[at], int) else 0, []).append(text)
        made = [f"[{','.join(x)}]".encode() for x in ranges.values()]
        names = [hashlib.sha256(m).hexdigest()[:32] for m in made]
        pieces.update(zip(names, made, strict=True))
        tables[name] = {"columns": block["columns"], "rows": [], "pieces": names}
    return {**data, "tables": tables}, pieces


def default(c: Any) -> Any:
    """What a column gets when the version that wrote the rows did not have it."""
    if c.default is not None:
        return c.default.arg(None) if callable(c.default.arg) else c.default.arg
    if c.nullable:
        return None
    if isinstance(c.type, EncryptedJSON | JSON):
        return {}
    now = utcnow()
    empty = {"datetime": now, "date": now.date(), "float": 0.0, "decimal": Decimal(0), "bytes": b""}
    return empty.get(backups._kind(c), False if isinstance(c.type, Boolean) else 0 if isinstance(c.type, Integer) else "")


def may_miss(name: str, c: Any) -> bool:
    """A column that a row of an earlier version does not have: this one knows what to put there."""
    return c.name not in _who_cols(name) and (c.nullable or c.default is not None)


def complete(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries that waited while the app was updated: what this version keeps and theirs did not, as an update gives it to the rows that
    are here already. The same each time, because the owner says yes to what was shown (phone_link._seal)."""

    def given(e: dict[str, Any], x: Any) -> Any:
        if backups._kind(x) == "datetime":
            return None if x.nullable else e["at"]
        return backups._enc(default(x), backups._kind(x))

    def whole(e: dict[str, Any], c: Any) -> Any:
        if not (isinstance(c, dict) and isinstance(c.get("t"), str) and c["t"] in KINDS and c.get("old") is None and isinstance(c.get("new"), dict)):
            return c
        rest = {x.name: given(e, x) for x in _table(c["t"]).columns if x.name not in c["new"] and may_miss(c["t"], x)}
        return {**c, "new": {**c["new"], **rest}} if rest else c

    return [{**e, "changes": [whole(e, c) for c in e["changes"]]} for e in entries]


def locked(c: Any, v: Any) -> Any:
    """A value for a table that is written as it is stored (`_raw`)."""
    if v is None or not isinstance(c.type, EncryptedJSON | EncryptedText):
        return v
    return get_cipher().encrypt_json(v) if isinstance(c.type, EncryptedJSON) else get_cipher().encrypt(v)


def unpack(conn: Connection, data: dict[str, Any], piece: Callable[[str], list[Any]] | None = None) -> int:
    """Into an empty database of the same layout. Columns that one side does not know are left alone."""
    if data.get("format") != FORMAT:
        raise DoesNotFit("Το αντίγραφο είναι από νεότερη έκδοση του GoldSeeker. Ενημέρωσε πρώτα το κινητό.")
    total = 0
    for t in Base.metadata.sorted_tables:
        block = data["tables"].get(t.name)
        if not block:
            continue
        cols = [(i, t.columns[c]) for i, c in enumerate(block["columns"]) if c in t.columns]
        rest = {c.name: default(c) for c in t.columns if c.name not in block["columns"]}
        lists = [block["rows"]] if piece is None else chain([block["rows"]], map(piece, block.get("pieces") or []))
        for given in lists:
            for i in range(0, len(given), 200):
                conn.execute(insert(t), [{**rest, **{c.name: _value(c, r[i]) for i, c in cols}} for r in given[i:i + 200]])
            total += len(given)
    return total


# ------------------------------------------------------------------ what one action changed


State = dict[str, dict[Any, dict[str, Any]]]


def state(conn: Connection) -> State:
    """The owner's rows as they are stored, to compare before and after an action."""
    out: State = {}
    for name in KINDS:
        raw, pk = _raw(name), _pk(name)
        cols = [func.length(c).label(c.name) if (name, c.name) in BIG else c for c in raw.columns]
        out[name] = {r[pk]: dict(r) for r in conn.execute(select(*cols)).mappings()}
    return out


def _digest(v: Any) -> str:
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()[:24]


def prints(conn: Connection, seen: dict[str, tuple[str, str]]) -> dict[str, str]:
    """A print of the owner's own rows, {"asked": …, "quiet": …}: a copy goes to the phone when one of them changes. What the
    app keeps by itself (when it looked, what it measured) does not count. `seen` spares the opening of what did not change."""
    out: dict[str, Any] = {"asked": {}, "quiet": {}}
    for name, kind in KINDS.items():
        raw, t, pk = _raw(name), _table(name), _pk(name)
        cols = [c.name for c in t.columns if c.name not in MOVING and (name, c.name) not in BIG]
        q = select(*[raw.c[c] for c in cols]).order_by(raw.c[pk])
        if name == "venue_listings":
            q = q.where(raw.c.source != "api")  # each device reads the platform's own list
        rows = [dict(r) for r in conn.execute(q).mappings()]
        if name == "app_settings":
            rows = [r for r in rows if r["key"].startswith(MINE_SETTINGS)]
        for quiet in (False, True):
            some = [r for r in rows if (r["key"].startswith(QUIET_SETTINGS) if name == "app_settings" else kind.quiet) is quiet]
            stored, k = hashlib.sha256(repr([tuple(r.values()) for r in some]).encode()).hexdigest(), f"{name}:{quiet}"
            if seen.get(k, ("",))[0] != stored:
                plain = [{c: _still(_plain(t.columns[c], v), BY_ITSELF.get(name, set())) for c, v in r.items()} for r in some]
                seen[k] = (stored, _digest(plain))
            out["quiet" if quiet else "asked"][name] = seen[k][1]
    return {k: _digest(v) for k, v in out.items()}


def _still(v: Any, moving: set[str]) -> Any:
    return {k: _still(x, moving) for k, x in v.items() if k not in moving} if moving and isinstance(v, dict) else v


def _locked(name: str, c: str) -> bool:
    return isinstance(_table(name).columns[c].type, EncryptedJSON | EncryptedText)


def _who_cols(name: str) -> tuple[str, ...]:
    return KINDS[name].who if name in KINDS else OTHERS[name]


def who(name: str, row: dict[str, Any]) -> list[Any]:
    """Which row it is, in words that both devices share. Its number would not do: the next row that is born takes the
    number of the one that was deleted last. `row` is plain."""
    return [_digest(row[c]) if _locked(name, c) else row[c] for c in _who_cols(name)]


def _who_raw(name: str, row: dict[str, Any]) -> list[Any]:
    return who(name, {c: _plain(_table(name).columns[c], row[c]) for c in _who_cols(name)})


def key(name: str, w: list[Any]) -> str:
    return json.dumps([name, *w], ensure_ascii=False)


def short(k: str) -> str:
    return hashlib.sha256(k.encode()).hexdigest()[:16]


def _by_who(name: str, rows: Iterable[dict[str, Any]]) -> dict[tuple[str, int], dict[str, Any]]:
    """Two purchases of the same second can be the same in everything: then they are told apart by their order."""
    out: dict[tuple[str, int], dict[str, Any]] = {}
    for r in rows:
        k, n = key(name, _who_raw(name, r)), 0
        while (k, n) in out:
            n += 1
        out[k, n] = r
    return out


def _loose(name: str) -> set[str]:
    return MOVING | MARKS | BY_ITSELF.get(name, set())


def _agree(a: Any, b: Any, loose: set[str]) -> bool:
    """The same, apart from what the app itself keeps up to date."""
    if isinstance(a, dict) and isinstance(b, dict):
        return all(_agree(a.get(k), b.get(k), loose) for k in a.keys() | b.keys() if k not in loose)
    return a == b


def changes(conn: Connection, before: State, after: State, top: int = 0) -> list[dict[str, Any]]:
    """What turned `before` into `after`. Each row travels under what it is (`who`), never under its number. `top` is the
    last message that came with the copy: later ones were written by the phone itself, and the computer does not know them."""
    out: list[dict[str, Any]] = []
    for name, kind in KINDS.items():
        a, b = before[name], after[name]
        moved = [i for i in {**a, **b} if a.get(i) != b.get(i)]
        if name == "app_settings":
            moved = [i for i in moved if str(i).startswith(MINE_SETTINGS)]
        if kind.only_changes:
            moved = [i for i in moved if i in a and i in b and i <= top]
        if not moved:
            continue
        old, new = _by_who(name, (a[i] for i in moved if i in a)), _by_who(name, (b[i] for i in moved if i in b))
        for k in {**old, **new}:
            if c := _change_of(conn, name, old.get(k), new.get(k), before, after):
                out.append(c)
    return out


def _change_of(conn: Connection, name: str, old: dict[str, Any] | None, new: dict[str, Any] | None, before: State, after: State) -> dict[str, Any] | None:
    row = new or old
    assert row is not None
    if name == "venue_listings" and row["source"] == "api":
        return None  # each device reads the platform's own list
    cols = [c.name for c in _table(name).columns if c.name != _pk(name) or name == "app_settings"]
    cols = [c for c in cols if c != "key" or name != "app_settings"]
    was = {c: _out(conn, name, c, old, before) for c in cols} if old else None
    now = {c: _out(conn, name, c, new, after) for c in cols} if new else None
    done: dict[str, Any] = {"t": name, "id": _who_raw(name, row), "old": was, "new": now}
    if was is None or now is None:
        return done
    touched = {c for c in cols if was[c] != now[c]}
    if not any(c in MARKS or (c not in MOVING and not _agree(was[c], now[c], _loose(name))) for c in touched):
        return None  # only what the app keeps by itself, or locked again with the same words
    if name == "decision_entries" and touched & _MOVED:
        touched.add("data")  # what was measured belongs to the old day or coin, also when it says the same here
    done.update(old={c: was[c] for c in cols if c in touched}, new={c: now[c] for c in cols if c in touched})
    if not KINDS[name].quiet:  # the rest of the row: for `whole`, and to say what it was when it is gone on the computer
        done["seen"] = {c: was[c] for c in cols if c not in touched and c != "user_id" and c not in MOVING and (name, c) not in BIG}
    return done


_MOVED = {"decided_at", "coingecko_id", "pair"}


def _out(conn: Connection, name: str, c: str, row: dict[str, Any], st: State) -> Any:
    kind, col = KINDS[name], _table(name).columns[c]
    if c == "user_id":
        return None  # one owner: each side knows its own
    v = row[c]
    if (name, c) in BIG:
        raw = _raw(name)
        v = conn.execute(select(raw.c[c]).where(raw.c[_pk(name)] == row[_pk(name)])).scalar()
        return _plain(col, v) if v is not None else ""  # already deleted: the text is not needed for that
    v = _plain(col, v)
    if c in kind.refs and v is not None:
        return _who_of(conn, kind.refs[c], v, st)
    if c in kind.lists and v is not None:
        k, to = kind.lists[c]
        return {**v, k: [w for i in v.get(k) or [] if (w := _who_of(conn, to, i, st)) is not None]}
    return v


def _who_of(conn: Connection, name: str, i: int, st: State) -> list[Any] | None:
    if name in KINDS:
        return _who_raw(name, st[name][i]) if i in st[name] else None
    raw = _raw(name)
    r = conn.execute(select(*[raw.c[c] for c in OTHERS[name]]).where(raw.c.id == i)).mappings().first()
    return _who_raw(name, dict(r)) if r else None


def is_quiet(change: dict[str, Any]) -> bool:
    """Not worth a question of its own. A conversation that is cleared is: the computer's own messages go."""
    if change["t"] == "app_settings":
        return str(change["id"][0]).startswith(QUIET_SETTINGS)
    return KINDS[change["t"]].quiet and change["new"] is not None


# ------------------------------------------------------------------ trades that are here already


@dataclass
class Trade:
    who: str
    kind: str
    symbol: str
    at: datetime
    quantity: Decimal
    price: Decimal
    ref: str | None
    born: datetime
    row: dict[str, Any]


def trade_of(row: dict[str, Any]) -> Trade:
    d = row["data"]
    return Trade(key("portfolio_transactions", who("portfolio_transactions", row)), row["kind"], row["symbol"], datetime.fromisoformat(row["executed_at"]),
                 Decimal(str(d["quantity"])), Decimal(str(d["price_eur"])), d.get("ref"), datetime.fromisoformat(row["created_at"]), row)


def trades_here(db: Session, user: User) -> list[Trade]:
    raw = _raw("portfolio_transactions")
    rows = db.connection().execute(select(raw).where(raw.c.user_id == user.id).order_by(raw.c.executed_at, raw.c.id)).mappings()
    return [trade_of({c.name: _plain(c, r[c.name]) for c in _table("portfolio_transactions").columns}) for r in rows]


def added_trades(entry: dict[str, Any]) -> dict[int, Trade]:
    """Place in the entry -> the trade that it adds."""
    return {n: trade_of(c["new"]) for n, c in enumerate(entry["changes"]) if c["t"] == "portfolio_transactions" and c["old"] is None}


def written(entries: Iterable[dict[str, Any]], same: Same) -> set[str]:
    """The trades (`short`) that these entries added, under what they were there and what they are here."""
    mine = [t.who for e in entries for t in added_trades(e).values()]
    return {short(k) for k in mine} | {short(key(REAL, same[k])) for k in mine if k in same}


SAME_DAY = timedelta(hours=12)
Since = Callable[[Trade], datetime]


def twins(entry: dict[str, Any], here: list[Trade], born: set[str], since: Since | None = None) -> dict[int, tuple[Trade, bool]]:
    """Trades of an entry that this computer seems to have already: place in the entry -> (the one here, whether it is
    surely the same). The rule is the one of the import of files (services/revolut_import.py). `born` are the trades (`short`) that
    this phone wrote itself: the owner knew them when the next one was written. So with a trade that was in the
    phone's copy: only the very same minute and quantity is asked about then. `since`: from when a trade is here, which may be
    long after it was written (another phone, a backup that was brought back)."""
    from app.services.portfolio import QTY_EPS
    from app.services.revolut_import import _run

    new, out, used = added_trades(entry), {}, set()
    if not new:
        return {}
    bases = {n: entry["changes"][n].get("base", entry.get("base")) for n in new}
    known = {n: datetime.fromisoformat(b) if b else None for n, b in bases.items()}
    left = [t for t in here if short(t.who) not in born]

    def by_coin(some: Iterable[tuple[Any, Trade]]) -> dict[tuple[str, str], tuple[list[datetime], list[tuple[Any, Trade]]]]:
        groups: dict[tuple[str, str], list[tuple[Any, Trade]]] = {}
        for i, t in sorted(some, key=lambda p: p[1].at):
            groups.setdefault((t.symbol, t.kind), []).append((i, t))
        return {k: ([t.at for _, t in v], v) for k, v in groups.items()}

    theirs, ours = by_coin(new.items()), by_coin(enumerate(left))

    def near(x: Trade, groups: dict[tuple[str, str], tuple[list[datetime], list[tuple[Any, Trade]]]]) -> list[tuple[Any, Trade]]:
        """The same coin, half a day before or after, and not both with a number of the platform: those are told apart by it."""
        times, some = groups.get((x.symbol, x.kind), ([], []))
        return [(i, t) for i, t in some[bisect_left(times, x.at - SAME_DAY):bisect_right(times, x.at + SAME_DAY)] if not (t.ref and x.ref)]

    def unseen(t: Trade, n: int) -> bool:
        base = known[n]
        return base is None or (since(t) if since else t.born) > base

    refs = {t.ref: i for i, t in reversed(list(enumerate(left))) if t.ref}
    for n, x in new.items():
        if x.ref and (i := refs.pop(x.ref, None)) is not None:
            out[n] = (left[i], True)
            used.add(i)
    for exact in (True, False):
        for n, x in new.items():
            if n in out:
                continue
            for i, t in near(x, ours):
                apart, diff = abs(t.at - x.at), abs(t.quantity - x.quantity)
                if i not in used and ((exact and apart < timedelta(minutes=1) and diff <= QTY_EPS) or (not exact and diff <= x.quantity / 100 and unseen(t, n))):
                    out[n] = (t, False)
                    used.add(i)
                    break
    # One purchase written here as its parts, or its parts written there one by one.
    for n, x in new.items():
        if n not in out:
            parts = [(i, t) for i, t in near(x, ours) if i not in used and unseen(t, n)]
            if hit := _run([t.quantity for _, t in parts], x.quantity):
                out[n] = (parts[hit[0]][1], False)
                used |= {i for i, _ in parts[slice(*hit)]}
    for i, t in enumerate(left):
        if i not in used:
            mine = [(n, x) for n, x in near(t, theirs) if n not in out and unseen(t, n)]
            if hit := _run([x.quantity for _, x in mine], t.quantity):
                out.update({n: (t, False) for n, _ in mine[slice(*hit)]})
    return out


# ------------------------------------------------------------------ adding an entry


REAL = "portfolio_transactions"
HERE = "Υπάρχει ήδη στον υπολογιστή, γι' αυτό δεν μπήκε δεύτερη φορά."
CHANGED = "Άλλαξε και στον υπολογιστή στο μεταξύ. Κρατήθηκε αυτό που έχει ο υπολογιστής."
NOT_HERE = "Αφορά κάτι που δεν υπάρχει στον υπολογιστή: σβήστηκε εδώ ή δεν μπήκε ποτέ."
UNREADABLE = "Δεν διαβάζεται από αυτή την έκδοση."
_MISSING = object()
_GONE = object()  # an old connection to a row that is not here any more


def merge(old: Any, new: Any, now: Any, name: str = "", loose: set[str] = MOVING, take: Iterable[str] = ()) -> Any:
    """What `now` becomes when old -> new is done to it. Only what the owner changed moves."""
    if name in take:
        return new
    if now == new or old == new:
        return now
    if now == old:
        return new
    if name in loose:
        # The app moved it here in the meantime. An action that starts it again («αύριο» on a reminder) starts it here too.
        return None if new is None and name in ("told_at", "told_month") else now
    if all(isinstance(x, dict) for x in (old, new, now)):
        out = {}
        for k in [*now, *(k for k in new if k not in now)]:
            v = merge(old.get(k, _MISSING), new.get(k, _MISSING), now.get(k, _MISSING), k, loose, take)
            if v is not _MISSING:
                out[k] = v
        return out
    raise DoesNotFit(CHANGED)


Same = dict[str, list[Any]]  # a trade of the phone that was here already: what it is there -> what it is here


def _all_of(db: Session, user: User, name: str, w: list[Any]) -> list[Any]:
    """The numbers of the rows on this device that are this one: more than one, when the owner wrote the same thing twice."""
    t, raw, cols = _table(name), _raw(name), _who_cols(name)
    open_, locked = [], []
    for c, v in zip(cols, w, strict=True):
        (locked if _locked(name, c) else open_).append((c, v))
    q = select(raw.c[_pk(name)], *[raw.c[c] for c, _ in locked]).where(*[raw.c[c] == _value(t.c[c], v) for c, v in open_]).order_by(raw.c[_pk(name)])
    if _owned(name):
        q = q.where(raw.c.user_id == user.id)
    return [r[0] for r in db.connection().execute(q) if all(_digest(_plain(t.c[c], v)) == said for (c, said), v in zip(locked, r[1:], strict=True))]


def _find(db: Session, user: User, name: str, w: list[Any], same: Same) -> Any:
    """The number of a row on this device, or None."""
    return next(iter(_all_of(db, user, name, same.get(key(name, w), w))), None)


def _in(db: Session, user: User, name: str, c: str, v: Any, same: Same, old: bool = False) -> Any:
    """A travelled value in this device's own numbers."""
    kind = KINDS[name]
    if c == "user_id":
        return user.id

    def number(to: str, w: list[Any]) -> Any:
        i = _find(db, user, to, w, same)
        if i is None and not old and to in KINDS:
            raise DoesNotFit(NOT_HERE)
        return _GONE if i is None and old else i  # a signal that this device does not have: without it

    if c in kind.refs and v is not None:
        return number(kind.refs[c], v)
    if c in kind.lists and v is not None:
        k, to = kind.lists[c]
        return {**v, k: sorted((number(to, w) for w in v.get(k) or []), key=lambda i: (i is _GONE, i if i is not _GONE else 0))}
    return v


def _row(db: Session, name: str, i: Any) -> dict[str, Any] | None:
    raw = _raw(name)
    r = db.connection().execute(select(raw).where(raw.c[_pk(name)] == i)).mappings().first()
    return {c.name: _plain(c, r[c.name]) for c in _table(name).columns if (name, c.name) not in BIG} if r else None


def here(db: Session, user: User, name: str, w: list[Any]) -> dict[str, Any] | None:
    """The row as this device has it."""
    i = _find(db, user, name, w, {})
    return _row(db, name, i) if i is not None else None


def _movement(user: User, new: dict[str, Any], i: int) -> Any:
    from app.services import portfolio

    r = {c: _value(_table("portfolio_transactions").c[c], v) for c, v in new.items()}
    return portfolio._tx(PortfolioTransaction(**{**r, "id": i, "user_id": user.id}))


def _tell_drawdown(db: Session, user: User, todo: list[dict[str, Any]], same: Same) -> None:
    """Purchases and sales that come from outside: the measured fall must stay as honest as when they are typed here."""
    from app.services import portfolio

    have = portfolio.transactions(db, user)
    top = max((t.id for t in have), default=0)
    born = [_movement(user, c["new"], top + n) for n, c in enumerate((c for c in todo if c["old"] is None), 1)]
    out = {_find(db, user, c["t"], c["id"], same) for c in todo if c["new"] is None}
    gone = [t for t in have if t.id in out]
    if not born and not gone:
        return
    after = [*(t for t in have if t.id not in out), *born]
    _check_portfolio(after)
    portfolio.before_change(db, user, min(t.executed_at for t in [*born, *gone]), have, after)


def _beside_its_sale(db: Session, user: User, todo: list[dict[str, Any]], same: Same) -> list[dict[str, Any]]:
    """What was bought with another coin stands at the exact moment of the sale that paid for it (portfolio._paid_with). The sale that this
    device has may be a few seconds away from the one that the phone knew: apart from it the purchase would count as new money."""
    from app.services import portfolio

    if not any(c["t"] == REAL and c["old"] is None and c["new"]["data"].get("exchanged") for c in todo):
        return todo
    gone = {_find(db, user, REAL, c["id"], same) for c in todo if c["t"] == REAL and c["new"] is None}
    have = [t for t in portfolio.transactions(db, user) if t.id not in gone]
    top = max((t.id for t in have), default=0)
    born = {n: _movement(user, c["new"], top + 1 + n) for n, c in enumerate(todo) if c["t"] == REAL and c["old"] is None}
    out = list(todo)
    for n, x in born.items():
        others = [*have, *(t for t in born.values() if t is not x)]
        if not x.exchanged or any(t.kind == "sell" and t.symbol != x.symbol and t.executed_at == x.executed_at for t in others):
            continue
        minute = x.executed_at.replace(second=0, microsecond=0)
        if not any(t.kind == "sell" and t.symbol != x.symbol and t.executed_at.replace(second=0, microsecond=0) == minute for t in others):
            raise DoesNotFit("Πληρώθηκε με την πώληση άλλου νομίσματος, που δεν υπάρχει στον υπολογιστή.")
        try:
            x.executed_at = portfolio._paid_with(others, x)
        except portfolio.PortfolioError as e:
            raise DoesNotFit(f"{e} (στον υπολογιστή).") from e
        new = {**todo[n]["new"], "executed_at": x.executed_at.isoformat()}
        same[key(REAL, todo[n]["id"])] = w = who(REAL, new)
        out[n] = {**todo[n], "new": new, "id": w, "was": todo[n]["id"]}
    return out


def _check_portfolio(txs: list[Any]) -> None:
    from app.services import portfolio

    try:
        portfolio.replay(txs)
        for symbol in {t.symbol for t in txs}:
            portfolio.check_same_coin(txs, symbol)
    except portfolio.PortfolioError as e:
        raise DoesNotFit(str(e)) from e


def _fund(db: Session, user: User, todo: list[dict[str, Any]], entry_at: str) -> None:
    """The Opportunity Fund as it stands here now, whatever the phone saw. `entry_at`: when the owner did it there. The yes may
    come after an approval of seven days has run out, and the purchase was made in time."""
    from app.core.timeutil import athens_local
    from app.services import opportunity_fund, portfolio, sizing

    for c in todo:
        if c["old"] is not None:
            continue
        at = min(datetime.fromisoformat(c.get("at", entry_at)), utcnow())
        if c["t"] == "portfolio_transactions" and c["new"]["data"].get("from_fund"):
            x = _movement(user, c["new"], 0)
            approval = next((a for a in db.scalars(select(FundApproval).where(FundApproval.user_id == user.id, FundApproval.symbol == x.symbol.upper(), FundApproval.used_at.is_(None),
                                                                              FundApproval.revoked_at.is_(None)).order_by(FundApproval.id.desc())) if a.created_at - SLACK <= at < a.expires_at), None)
            if approval is None:
                raise DoesNotFit("Η έγκριση για το Ταμείο Ευκαιριών δεν ισχύει πια στον υπολογιστή. Αν η αγορά έγινε, γράψ' την εδώ χωρίς το Ταμείο.")
            cost = portfolio.cost_up(x.cash)
            if cost > Decimal(approval.data["amount_eur"]) or cost > portfolio.fund_limit(db, user) or athens_local(x.executed_at).date() < athens_local(approval.created_at).date():
                raise DoesNotFit("Το Ταμείο Ευκαιριών του υπολογιστή δεν φτάνει για αυτή την αγορά. Αν έγινε, γράψ' την εδώ χωρίς το Ταμείο.")
        if c["t"] == "fund_approvals" and datetime.fromisoformat(c["new"]["expires_at"]) > utcnow():
            st = sizing.build_context(db, user).fund
            if st is None:
                raise DoesNotFit("Ο υπολογιστής δεν έχει εγκεκριμένο Οικονομικό Προφίλ.")
            try:
                opportunity_fund.may_approve(db, user, c["new"]["symbol"], Decimal(c["new"]["data"]["amount_eur"]), st)
            except opportunity_fund.FundError as e:
                raise DoesNotFit(f"{e} (στον υπολογιστή).") from e


def _check(db: Session, user: User, rows: set[tuple[str, Any]], kinds: set[str], added: set[str]) -> None:
    """What must hold after an entry, whatever both devices did in the meantime."""
    from app.services import cooling, paper, phone_check, portfolio, proofs, reminders, wallets, watchlist

    db.expire_all()
    for name, i in rows:
        if row := _row(db, name, i):
            phone_check.row(db, user, name, row)

    def many(name: str, most: int, why: str, **only: Any) -> None:
        raw = _raw(name)
        q = select(func.count()).select_from(raw).where(*[raw.c[c] == v if v is not None else raw.c[c].is_(None) for c, v in only.items()])
        if _owned(name):
            q = q.where(raw.c.user_id == user.id)
        if (db.connection().execute(q).scalar() or 0) > most:
            raise DoesNotFit(why)

    if "venues" in kinds:
        many("venues", 1, "Στον υπολογιστή χρησιμοποιείς πια άλλη πλατφόρμα. Κρατήθηκε εκείνη.", is_active=True)
    if "financial_profile_versions" in kinds:
        for status in ("active", "draft"):
            many("financial_profile_versions", 1, "Το Οικονομικό Προφίλ άλλαξε και στον υπολογιστή στο μεταξύ. Κρατήθηκε αυτό που έχει ο υπολογιστής.", status=status)
    if "portfolio_transactions" in kinds:
        _check_portfolio(portfolio.transactions(db, user))
    if kinds & {"paper_trades", "paper_accounts"}:
        many("paper_accounts", 1, "Ο υπολογιστής έχει ήδη άλλον εικονικό λογαριασμό ανοιχτό.", closed_at=None)
        for a in db.scalars(select(PaperAccount).where(PaperAccount.user_id == user.id)).all():
            trades = paper.trades(db, a)
            try:
                portfolio.replay([paper._tx(t) for t in trades])
            except portfolio.PortfolioError as e:
                raise DoesNotFit("Αυτή η εικονική θέση έκλεισε ήδη στον υπολογιστή.") from e
            if paper.cash(a, trades) < 0:
                raise DoesNotFit("Τα εικονικά χρήματα του υπολογιστή δεν φτάνουν πια για αυτό.")
    # As many as the app's own pages take.
    most: dict[str, tuple[int, dict[str, Any]]] = {
        "wallets": (wallets.MAX_WALLETS, {}), "waits": (cooling.MOST, {"status": "waiting"}), "reminders": (reminders.MOST, {"done_at": None}),
        "watchlist_items": (watchlist.MAX_ITEMS, {}), "proof_documents": (proofs.MOST_FILES, {}),
    }
    for name in sorted(added & most.keys()):
        n, only = most[name]
        many(name, n, f"Ο υπολογιστής έχει ήδη {n} από αυτά, και δεν χωρούν άλλα.", **only)


Number = Callable[[str, list[Any]], int | None]


def put_in(db: Session, user: User, entry: dict[str, Any], same: Same | None = None, born: set[str] | None = None, anyway: Collection[int] = (),
           since: Since | None = None, number: Number | None = None) -> str | None:
    """Add one entry. The caller commits while it still holds `lock_for(entry)`, or rolls back when this raises DoesNotFit.

    What is here already does not go in again: `same` learns which row it is, so that what the owner wrote about it on the
    phone finds it. `anyway`: the numbers of the entries whose trades the owner looked at and said that they are others.
    `born`, `since`: see `twins`. `number`: the numbers of the rows on the phone (services/phone_numbers.py). Returns what to
    tell, if anything.
    """
    same = same if same is not None else {}
    with lock_for(entry):
        try:
            todo, said = _new_here(db, user, entry, same, born or set(), anyway, since)
            _put_in(db, user, _beside_its_sale(db, user, todo, same), same, entry["at"], number)
        except IntegrityError as e:
            raise DoesNotFit("Υπάρχει ήδη κάτι ίδιο στον υπολογιστή.") from e
        except (LookupError, TypeError, ValueError, ArithmeticError, AttributeError, DataError) as e:
            log.warning("An entry of the phone cannot be read: %s", type(e).__name__)
            raise DoesNotFit(UNREADABLE) from e
    return said


def _new_here(db: Session, user: User, entry: dict[str, Any], same: Same, born: set[str], anyway: Collection[int], since: Since | None) -> tuple[list[dict[str, Any]], str | None]:
    """The entry without what this device already has."""
    todo, trades = entry["changes"], added_trades(entry)
    gone = {key(REAL, same.get(key(REAL, c["id"]), c["id"])) for c in todo if c["t"] == REAL and c["new"] is None}
    out: dict[int, list[Any]] = {}
    if trades:
        have = [t for t in trades_here(db, user) if t.who not in gone]  # what the same entry deletes is not another one of the same
        out = {n: json.loads(t.who)[1:] for n, (t, sure) in twins(entry, have, born, since).items() if sure or todo[n].get("n", entry.get("n")) not in anyway}
    there = len(out)
    out |= {n: w for n, c in enumerate(todo) if c["old"] is None and c["t"] in ONCE and (w := _already(db, user, c)) is not None}
    if not out:
        return todo, None
    same.update({key(todo[n]["t"], todo[n]["id"]): w for n, w in out.items()})
    rest = [c for n, c in enumerate(todo) if n not in out]
    if all(is_quiet(c) for c in rest) or (there and there == len(trades) and not gone):
        raise DoesNotFit(HERE)
    if there:
        return rest, f"{there} από τις {len(trades)} κινήσεις υπήρχαν ήδη στον υπολογιστή και δεν μπήκαν δεύτερη φορά."
    return rest, "Κάτι από αυτά υπήρχε ήδη στον υπολογιστή και δεν μπήκε δεύτερη φορά."


def _both_open(a: dict[str, Any], b: dict[str, Any]) -> bool:
    now = utcnow()
    return a["coingecko_id"] == b["coingecko_id"] and all(x["status"] == "waiting" and datetime.fromisoformat(x["until"]) > now for x in (a, b))


# What the app's own pages do not take twice: the same thing written on both devices is one.
ONCE: dict[str, Callable[[dict[str, Any], dict[str, Any]], bool]] = {
    "wallets": lambda a, b: a["data"]["address"] == b["data"]["address"],
    "waits": _both_open,
    "reminders": lambda a, b: a["done_at"] is b["done_at"] is None and (a["due_at"], a["repeat"], a["data"]["text"]) == (b["due_at"], b["repeat"], b["data"]["text"]),
}


def _rows(db: Session, user: User, name: str) -> list[dict[str, Any]]:
    raw = _raw(name)
    cols = [c for c in _table(name).columns if (name, c.name) not in BIG]
    q = select(*[raw.c[c.name] for c in cols]).where(raw.c.user_id == user.id).order_by(raw.c[_pk(name)])
    return [{c.name: _plain(c, r[c.name]) for c in cols} for r in db.connection().execute(q).mappings()]


def _already(db: Session, user: User, c: dict[str, Any]) -> list[Any] | None:
    """Which row of this device is what the phone wrote, if there is one."""
    return next((who(c["t"], r) for r in _rows(db, user, c["t"]) if ONCE[c["t"]](r, c["new"])), None)


def lock_for(entry: dict[str, Any]) -> Any:
    """Never both (core/locks.py). No single action of the app touches real and virtual money at once."""
    touched = {c["t"] for c in entry["changes"]}
    if touched & {"paper_accounts", "paper_trades"}:
        if "portfolio_transactions" in touched:
            raise DoesNotFit(UNREADABLE)
        return paper_lock
    return money_lock


def _put_in(db: Session, user: User, todo: list[dict[str, Any]], same: Same, at: str, number: Number | None) -> None:
    from app.services import phone_check

    for c in todo:
        if c["t"] not in KINDS or (c["t"] == "app_settings" and not str(c["id"][0]).startswith(MINE_SETTINGS)):
            raise DoesNotFit("Αυτό αλλάζει μόνο από τον υπολογιστή.")
        if c["new"] is not None:  # before anything is counted with it
            phone_check.times(c["t"], c["new"])
            if c["t"] in phone_check.TRADES:
                phone_check.movement(c["new"], paper=c["t"] == "paper_trades")
    _fund(db, user, todo, at)
    had = {key(c["t"], c["id"]): len(_all_of(db, user, c["t"], c["id"])) for c in todo if c["old"] is None}
    fresh = [c for c in todo if c["old"] is None and not _once(had, key(c["t"], c["id"]))]  # the rest are here: the same entry again
    if moves := [c for c in todo if c["t"] == "portfolio_transactions" and (c["old"] is not None or c in fresh)]:
        _tell_drawdown(db, user, moves, same)
        db.flush()
    rows: set[tuple[str, Any]] = set()
    names = {key(c["t"], w) for c in todo if c["old"] is None for w in (c["id"], c.get("was", c["id"]))}
    # As they are before anything is deleted: a thought loses its purchase with it, and the same entry may give it the new one.
    changes = [(c, _as_it_is(db, user, c, same), _points_to(c, names)) for c in todo if c["old"] is not None and c["new"] is not None]
    for c, was, later in changes:
        if not later:
            rows.add((c["t"], _change(db, user, c, same, was)))
    for c in reversed(todo):
        if c["new"] is None:
            _remove(db, user, c, same)
    for c in todo:
        if c["old"] is None:
            rows.add((c["t"], _add(db, user, c, same, any(c is x for x in fresh), number)))
    for c, was, later in changes:
        if later:
            rows.add((c["t"], _change(db, user, c, same, was)))
    db.flush()
    _check(db, user, rows, {c["t"] for c in todo}, {c["t"] for c in fresh})


def _once(left: dict[str, int], k: str) -> bool:
    left[k] -= 1
    return left[k] >= 0


def _points_to(c: dict[str, Any], names: set[str]) -> bool:
    kind = KINDS[c["t"]]
    for col, v in c["new"].items():
        if v is not None and ((col in kind.refs and key(kind.refs[col], v) in names)
                              or (col in kind.lists and any(key(kind.lists[col][1], w) in names for w in v.get(kind.lists[col][0]) or []))):
            return True
    return False


def _open_account(db: Session, name: str, row: dict[str, Any]) -> None:
    """Nothing is added to a virtual account that this computer has closed: it would be nowhere to be seen."""
    acc = row if name == "paper_accounts" else _row(db, "paper_accounts", row["account_id"])
    if acc is None or acc["closed_at"] is not None:
        raise DoesNotFit("Αυτός ο εικονικός λογαριασμός έχει κλείσει στον υπολογιστή.")


Was = tuple[Any, dict[str, Any] | None, dict[str, Any]]


def _as_it_is(db: Session, user: User, c: dict[str, Any], same: Same) -> Was:
    """The row that a change is about, and what the phone saw in it, in this device's own numbers."""
    name = c["t"]
    i = _find(db, user, name, c["id"], same)
    now = _row(db, name, i) if i is not None else None
    if now is None:
        return None, None, {}
    seen = {**(c.get("seen") or {}), **c["old"]}
    return i, now, {col: _in(db, user, name, col, v, same, old=True) for col, v in seen.items() if col != "user_id" and (name, col) not in BIG}


def _change(db: Session, user: User, c: dict[str, Any], same: Same, was: Was) -> Any:
    name, t = c["t"], _table(c["t"])
    i, now, old = was
    if now is None:
        if name == "notifications":
            return None  # an old message that is gone here: nothing to mark as read
        raise DoesNotFit(NOT_HERE)
    if name == "paper_accounts":
        _open_account(db, name, now)
    loose = _loose(name)
    if KINDS[name].whole and any(col not in loose and not _agree(v, now[col], loose) for col, v in old.items()):
        raise DoesNotFit(CHANGED)
    take = ("results", "system", "next_check_at") if name == "decision_entries" and _MOVED & c["new"].keys() else ()
    values = {}
    for col, new in c["new"].items():
        if (name, col) in BIG or col == "user_id":
            continue
        new = _in(db, user, name, col, new, same)
        if name == "app_settings" and str(i).startswith(WHOLE_SETTINGS) and col == "value" and now[col] not in (old[col], new):
            raise DoesNotFit(CHANGED)
        values[col] = _value(t.c[col], merge(old[col], new, now[col], col, loose, take))
    if values:
        db.execute(t.update().where(t.c[_pk(name)] == i).values(**values))
    return i


def _remove(db: Session, user: User, c: dict[str, Any], same: Same) -> None:
    name, t = c["t"], _table(c["t"])
    i = _find(db, user, name, c["id"], same)
    now = _row(db, name, i) if i is not None else None
    if now is None:
        return  # gone on both sides
    loose = _loose(name) | ({"due_at"} if name == "reminders" and now["repeat"] != "none" else set())  # it moves on by itself
    for col, old in c["old"].items():
        if (name, col) in BIG or col in loose or col == "user_id":
            continue
        if not _agree(_in(db, user, name, col, old, same, old=True), now[col], loose):
            raise DoesNotFit("Άλλαξε στον υπολογιστή στο μεταξύ, γι' αυτό δεν σβήστηκε.")
    if name == "portfolio_transactions":
        from app.services import proofs, revolut_link

        proofs.forget(db, user, i)
        if ref := now["data"].get("ref"):  # deleted by the owner: the connection must not put it back by itself
            revolut_link.leave_out(db, {ref})
        db.flush()
    db.execute(t.delete().where(t.c[_pk(name)] == i))


def _add(db: Session, user: User, c: dict[str, Any], same: Same, fresh: bool, number: Number | None) -> Any:
    name, t = c["t"], _table(c["t"])
    new = {col: _in(db, user, name, col, v, same) for col, v in c["new"].items() if col in t.columns}
    now = None if fresh else _row(db, name, _find(db, user, name, c["id"], same))
    if name == "app_settings":
        if now is None:
            db.execute(insert(t).values(key=c["id"][0], **{k: _value(t.c[k], v) for k, v in new.items()}))
        elif now["value"] != new["value"]:
            if not isinstance(new["value"], dict) or c["id"][0].startswith(WHOLE_SETTINGS):
                raise DoesNotFit(CHANGED)
            db.execute(t.update().where(t.c.key == c["id"][0]).values(value=merge({}, new["value"], now["value"], "value")))
        return c["id"][0]
    if now is not None:
        loose = _loose(name)
        if any(not _agree(v, now[k], loose) for k, v in new.items() if k not in loose and k not in ("created_at", "user_id") and (name, k) not in BIG):
            raise DoesNotFit("Υπάρχει ήδη στον υπολογιστή, με άλλα στοιχεία. Κρατήθηκε αυτό που έχει ο υπολογιστής.")
        return now[_pk(name)]
    if name == "paper_trades":
        _open_account(db, name, new)
    if name == "proof_documents":
        from app.services import phone_check

        phone_check.proof(new)
        if paper := next((r for r in _rows(db, user, name) if r["data"]["sha256"] == new["data"]["sha256"]), None):
            # The same file again: only what it covers may be new (services/proofs.py).
            same[key(name, c["id"])] = who(name, paper)
            data = {**paper["data"], "tx_ids": sorted({*paper["data"]["tx_ids"], *new["data"]["tx_ids"]})}
            db.execute(t.update().where(t.c.id == paper["id"]).values(data=data))
            return paper["id"]
    if number and (i := number(name, c.get("was", c["id"]))) is not None:
        new["id"] = i
    return db.execute(insert(t).values(**{k: _value(t.c[k], v) for k, v in new.items()})).inserted_primary_key[0]


# ------------------------------------------------------------------ the locked file


MAGIC = b"GSPH1\n"


def seal(key: bytes, who: str, plain: bytes) -> bytes:
    """`who` (pc, the phone's number, the name of a piece) is part of the seal: one file cannot be passed off as another."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, gzip.compress(plain, 6), MAGIC + who.encode())


def lock(key: bytes, who: str, data: dict[str, Any]) -> bytes:
    return seal(key, who, _dump(data).encode())


class WrongKey(Exception):
    pass


MOST_BYTES, MOST_PLAIN = 80 * 1024 * 1024, 400 * 1024 * 1024


def unseal(key: bytes, who: str, blob: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28 or len(blob) > MOST_BYTES:
        raise WrongKey
    at = len(MAGIC)
    try:
        packed = AESGCM(key).decrypt(blob[at:at + 12], blob[at + 12:], MAGIC + who.encode())
        with gzip.GzipFile(fileobj=io.BytesIO(packed)) as f:
            plain = f.read(MOST_PLAIN + 1)
    except (InvalidTag, OSError, EOFError, zlib.error) as e:
        raise WrongKey from e
    if len(plain) > MOST_PLAIN:
        raise WrongKey
    return plain


def _read(plain: bytes, shape: type) -> Any:
    try:
        data = json.loads(plain)
    except (ValueError, RecursionError) as e:
        raise WrongKey from e
    if not isinstance(data, shape):
        raise WrongKey
    return data


def unlock(key: bytes, who: str, blob: bytes) -> dict[str, Any]:
    return _read(unseal(key, who, blob), dict)


def unlock_piece(key: bytes, name: str, blob: bytes) -> list[Any]:
    return _read(unseal(key, name, blob), list)
