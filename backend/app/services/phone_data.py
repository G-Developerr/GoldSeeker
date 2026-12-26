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

import gzip
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Table, insert, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.crypto import get_cipher
from app.core.db import Base, EncryptedJSON, EncryptedText, utcnow
from app.core.format import coin_price, eur
from app.core.locks import money_lock, paper_lock
from app.models import PaperAccount, PortfolioTransaction, User
from app.services import backups

FORMAT = 1
NO_PASSWORD = "!"  # noqa: S105 - matches no password: the phone never asks for one
LEFT_OUT = {"user_sessions", "provider_secrets", "audit_log", "backup_runs", "job_status", "job_failures", "assessment_archives"}
# Settings that belong to one installation. Everything else in `app_settings` is the owner's choices and marks.
SETTINGS_OUT = ("app_updates", "backups", "notify_", "revolut_x", "auth.", "account", "improvements", "phone_", "agent.brain", "agent.ollama")

FULL_SCANS = 8  # a day of scans with every coin; the lists of older ones stay on the computer
SCANS, REPORTS, NEWS, MESSAGES, BACKTESTS = 400, 90, 300, 200, 10
OWN_COIN_SCANS = 40
PROOF_BYTES = 6 * 1024 * 1024  # papers, newest first; the rest open on the computer


class DoesNotFit(Exception):
    """An entry that cannot be added any more. Greek, shown to the owner."""


@dataclass(frozen=True)
class Kind:
    refs: dict[str, str] = field(default_factory=dict)  # column -> the table it points to
    lists: dict[str, tuple[str, str]] = field(default_factory=dict)  # column -> (key inside it, table): a list of ids
    same: tuple[str, ...] = ()  # the columns that make two rows the same thing
    quiet: bool = False  # not worth a question of its own
    only_changes: bool = False  # rows appear on each device by themselves; only what the owner does to them travels


# Every table the owner's own actions write to, parents first.
KINDS: dict[str, Kind] = {
    "app_settings": Kind(),
    "venues": Kind(same=("key",)),
    "venue_listings": Kind(same=("venue_key", "symbol")),
    "financial_profile_versions": Kind(same=("version",)),
    "monthly_actuals": Kind(same=("month",)),
    "monthly_plans": Kind(same=("user_id",)),
    "watchlist_items": Kind(same=("coingecko_id",)),
    "wallets": Kind(),
    "waits": Kind(),
    "reminders": Kind(),
    "fund_approvals": Kind(),
    "portfolio_transactions": Kind(),
    "proof_documents": Kind(lists={"data": ("tx_ids", "portfolio_transactions")}),
    "paper_accounts": Kind(),
    "paper_trades": Kind(refs={"account_id": "paper_accounts", "signal_id": "signal_ledger"}),
    "decision_entries": Kind(refs={"tx_id": "portfolio_transactions", "paper_trade_id": "paper_trades"}),
    "improvement_requests": Kind(same=("uid",)),
    "agent_messages": Kind(quiet=True),
    "notifications": Kind(quiet=True, only_changes=True),
}
QUIET_SETTINGS = ("visit:", "digest.")
MINE_SETTINGS = ("agent.name", "daily_report_hour", "weekly_review_hour", "scoring.weights", "venue_mode", "notifications:", *QUIET_SETTINGS)
# Times the app itself moves on: a difference there is not a disagreement.
MOVING = {"checked_at", "updated_at", "last_at", "next_check_at", "told_at", "told_month", "deliveries", "delivery_error", "count"}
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


def _slim(name: str, row: dict[str, Any], left: list[int]) -> dict[str, Any]:
    if name == "users":
        return {**row, "password_hash": NO_PASSWORD, "totp_secret": None, "totp_enabled": False, "failed_logins": 0, "locked_until": None}
    if name == "proof_documents":
        left[0] -= row["size"]
        if left[0] < 0:
            return {**row, "content": ""}
    return row


def pack(db: Session) -> dict[str, Any]:
    """The copy for the phone, as plain data. One moment for all tables, like a backup."""
    from app.api.system import APP_VERSION

    db.rollback()
    opts = {"isolation_level": "REPEATABLE READ"} if db.get_bind().dialect.name == "postgresql" else {}
    conn = db.connection(execution_options=opts)
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:  # type: ignore[union-attr]
        conn.exec_driver_sql("BEGIN")
    try:
        raws = {name: _raw(name) for name in Base.metadata.tables}
        wanted, out, ids = _wanted(conn, raws), {}, {}
        left = [PROOF_BYTES]
        for t in Base.metadata.sorted_tables:
            if t.name in LEFT_OUT:
                continue
            raw, cols, pk = raws[t.name], list(t.columns), _pk(t.name)
            q = select(*[raw.c[c.name] for c in cols]).order_by(raw.c[pk].desc() if t.name == "proof_documents" else raw.c[pk])
            if t.name in wanted:
                q = q.where(wanted[t.name])
            points = {c.name: next(iter(c.foreign_keys)).column.table.name for c in cols if c.foreign_keys}
            rows = []
            for r in conn.execute(q):
                row = {c.name: _plain(c, v) for c, v in zip(cols, r, strict=True)}
                if t.name == "app_settings" and not _setting_travels(row["key"]):
                    continue
                gone = [c for c, to in points.items() if row[c] is not None and row[c] not in ids.get(to, ())]
                if any(not t.columns[c].nullable for c in gone):
                    continue  # its parent stayed on the computer
                rows.append(_slim(t.name, {**row, **dict.fromkeys(gone)}, left))
            ids[t.name] = {row[pk] for row in rows}
            out[t.name] = {"columns": [c.name for c in cols], "rows": [[row[c.name] for c in cols] for row in rows]}
        return {"format": FORMAT, "app_version": APP_VERSION, "made_at": utcnow().isoformat(), "alembic": backups._alembic_rev(conn), "tables": out}
    finally:
        db.rollback()


def unpack(conn: Connection, data: dict[str, Any]) -> int:
    """Into an empty database of the same layout. Columns that one side does not know are left alone."""
    if data.get("format") != FORMAT:
        raise DoesNotFit("Το αντίγραφο είναι από νεότερη έκδοση του GoldSeeker. Ενημέρωσε πρώτα το κινητό.")
    total = 0
    for t in Base.metadata.sorted_tables:
        block = data["tables"].get(t.name)
        if not block or not block["rows"]:
            continue
        cols = [(i, t.columns[c]) for i, c in enumerate(block["columns"]) if c in t.columns]
        rows = [{c.name: _value(c, r[i]) for i, c in cols} for r in block["rows"]]
        for i in range(0, len(rows), 200):
            conn.execute(insert(t), rows[i:i + 200])
        total += len(rows)
    return total


# ------------------------------------------------------------------ what one action changed


State = dict[str, dict[Any, dict[str, Any]]]


def state(conn: Connection) -> State:
    """The owner's rows as they are stored, to compare before and after an action."""
    from sqlalchemy import func

    out: State = {}
    for name in KINDS:
        raw, pk = _raw(name), _pk(name)
        cols = [func.length(c).label(c.name) if (name, c.name) in BIG else c for c in raw.columns]
        out[name] = {r[pk]: dict(r) for r in conn.execute(select(*cols)).mappings()}
    return out


Ids = dict[str, dict[Any, str]]  # table -> id on this device -> the name it travels under


def _named(ids: Ids, table: str, i: Any) -> Any:
    return ids.get(table, {}).get(i, i)


def changes(conn: Connection, before: State, after: State, ids: Ids, n: int, top: int = 0) -> list[dict[str, Any]]:
    """What turned `before` into `after`. Rows born here get a name (entry.number) and `ids` learns it: the number a
    row has on the phone may already belong to another row on the computer. `top` is the last message that came with
    the copy: later ones were written by the phone itself, and the computer does not know them."""
    out: list[dict[str, Any]] = []
    for name in KINDS:  # names first: a row may point to one that was born in the same action
        for i in after[name]:
            if i not in before[name] and name not in ("app_settings", "notifications"):
                ids.setdefault(name, {})[i] = f"{n}.{sum(len(x) for x in ids.values())}"
    for name, kind in KINDS.items():
        t, pk = _table(name), _pk(name)
        for i in [*before[name], *(i for i in after[name] if i not in before[name])]:
            old, new = before[name].get(i), after[name].get(i)
            if old == new or (name == "app_settings" and not str(i).startswith(MINE_SETTINGS)) or (kind.only_changes and (old is None or new is None or i > top)):
                continue
            if name == "venue_listings" and (new or old or {})["source"] == "api":
                continue  # each device reads the platform's own list
            touched = [c.name for c in t.columns if c.name != pk and (old is None or new is None or old[c.name] != new[c.name])]
            was = {c: _out(conn, name, c, old, ids) for c in touched} if old else None
            now = {c: _out(conn, name, c, new, ids) for c in touched} if new else None
            if was is not None and now is not None and was == now:
                continue  # only locked again: the same words
            out.append({"t": name, "id": _named(ids, name, i), "old": was, "new": now})
            if was is not None and now is not None and name in ("watchlist_items", "venues"):
                out[-1]["about"] = new["name"]  # for the owner's eyes: what changed does not say of whom
    return out


def _out(conn: Connection, name: str, c: str, row: dict[str, Any], ids: Ids) -> Any:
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
        to = kind.refs[c]
        return _named(ids, to, v) if to in KINDS else {"id": v, "is": _what(conn, to, v)}
    if c in kind.lists and v is not None:
        key, to = kind.lists[c]
        return {**v, key: [_named(ids, to, i) for i in v.get(key) or []]}
    return v


def _what(conn: Connection, table: str, i: int) -> list[Any] | None:
    """A signal is the same one on both devices when coin and moment agree, whatever its number is."""
    t = _table(table)
    r = conn.execute(select(t.c.coingecko_id, t.c.created_at).where(t.c.id == i)).first()
    return [r[0], r[1].isoformat()] if r else None


def is_quiet(change: dict[str, Any]) -> bool:
    return KINDS[change["t"]].quiet or (change["t"] == "app_settings" and str(change["id"]).startswith(QUIET_SETTINGS))


# ------------------------------------------------------------------ adding an entry


_MISSING = object()


def merge(old: Any, new: Any, now: Any, name: str = "") -> Any:
    """What `now` becomes when old -> new is done to it. Only what the owner changed moves."""
    if now == new or old == new:
        return now
    if now == old:
        return new
    if all(isinstance(x, dict) for x in (old, new, now)):
        out = {}
        for k in [*now, *(k for k in new if k not in now)]:
            v = merge(old.get(k, _MISSING), new.get(k, _MISSING), now.get(k, _MISSING), k)
            if v is not _MISSING:
                out[k] = v
        return out
    if name in MOVING:
        return now
    raise DoesNotFit("Άλλαξε και στον υπολογιστή στο μεταξύ. Κρατήθηκε αυτό που έχει ο υπολογιστής.")


Known = dict[str, int]  # the name a row travels under -> its number on this device


def _here(known: Known, v: Any) -> int:
    if isinstance(v, int):
        return v
    if v not in known:
        raise DoesNotFit("Αφορά κάτι που γράφτηκε στο κινητό και δεν προστέθηκε στον υπολογιστή.")
    return known[v]


def _in(db: Session, name: str, c: str, v: Any, known: Known, user: User) -> Any:
    """A travelled value in this device's own numbers."""
    kind = KINDS[name]
    if c == "user_id":
        return user.id
    if c in kind.refs and v is not None:
        to = kind.refs[c]
        if to in KINDS:
            return _here(known, v)
        return v["id"] if v.get("is") and _what(db.connection(), to, v["id"]) == v["is"] else None
    if c in kind.lists and v is not None:
        key, _ = kind.lists[c]
        return {**v, key: [_here(known, i) for i in v.get(key) or []]}
    return v


def _row(db: Session, name: str, i: Any) -> dict[str, Any] | None:
    raw = _raw(name)
    r = db.connection().execute(select(raw).where(raw.c[_pk(name)] == i)).mappings().first()
    return {c.name: _plain(c, r[c.name]) for c in _table(name).columns if (name, c.name) not in BIG} if r else None


def _twin(db: Session, name: str, new: dict[str, Any], user: User) -> dict[str, Any] | None:
    """The row that is already the same thing (a coin followed on both devices)."""
    kind = KINDS[name]
    if not kind.same:
        return None
    t = _table(name)
    q = select(t.c[_pk(name)]).where(*[t.c[c] == (user.id if c == "user_id" else _value(t.c[c], new[c])) for c in kind.same])
    if _owned(name):
        q = q.where(t.c.user_id == user.id)
    i = db.execute(q).scalar()
    return _row(db, name, i) if i is not None else None


def _movement(user: User, name: str, new: dict[str, Any], i: int) -> Any:
    from app.services import portfolio

    r = {c: _value(_table(name).c[c], v) for c, v in new.items()}
    return portfolio._tx(PortfolioTransaction(**{**r, "id": i, "user_id": user.id}))


def _tell_drawdown(db: Session, user: User, todo: list[dict[str, Any]], known: Known) -> None:
    """Purchases and sales that come from outside: the measured fall must stay as honest as when they are typed here."""
    from app.services import portfolio

    have = portfolio.transactions(db, user)
    top = max((t.id for t in have), default=0)
    born = [_movement(user, c["t"], c["new"], top + n) for n, c in enumerate((c for c in todo if c["old"] is None), 1)]
    out = {_here(known, c["id"]) for c in todo if c["new"] is None}
    gone = [t for t in have if t.id in out]
    if not born and not gone:
        return
    after = [*(t for t in have if t.id not in out), *born]
    _check_portfolio(after)
    portfolio.before_change(db, user, min(t.executed_at for t in [*born, *gone]), have, after)


def _check_portfolio(txs: list[Any]) -> None:
    from app.services import portfolio

    try:
        portfolio.replay(txs)
        for symbol in {t.symbol for t in txs}:
            portfolio.check_same_coin(txs, symbol)
    except portfolio.PortfolioError as e:
        raise DoesNotFit(str(e)) from e


def _check(db: Session, user: User, touched: set[str]) -> None:
    """What must hold after an entry, whatever both devices did in the meantime."""
    from app.services import paper, portfolio

    db.expire_all()
    if "portfolio_transactions" in touched:
        _check_portfolio(portfolio.transactions(db, user))
    if touched & {"paper_trades", "paper_accounts"}:
        accounts = db.scalars(select(PaperAccount).where(PaperAccount.user_id == user.id)).all()
        if sum(a.closed_at is None for a in accounts) > 1:
            raise DoesNotFit("Ο υπολογιστής έχει ήδη άλλον εικονικό λογαριασμό ανοιχτό.")
        for a in accounts:
            rows = paper.trades(db, a)
            try:
                portfolio.replay([paper._tx(t) for t in rows])
            except portfolio.PortfolioError as e:
                raise DoesNotFit("Αυτή η εικονική θέση έκλεισε ήδη στον υπολογιστή.") from e
            if paper.cash(a, rows) < 0:
                raise DoesNotFit("Τα εικονικά χρήματα του υπολογιστή δεν φτάνουν πια για αυτό.")


def put_in(db: Session, user: User, entry: dict[str, Any], known: Known) -> None:
    """Add one entry. The caller commits, or rolls back when it raises DoesNotFit."""
    learned = dict(known)
    with _lock_for(entry):
        try:
            _put_in(db, user, entry["changes"], learned)
            db.flush()
            _check(db, user, {c["t"] for c in entry["changes"]})
        except IntegrityError as e:
            raise DoesNotFit("Υπάρχει ήδη κάτι ίδιο στον υπολογιστή.") from e
        except (KeyError, TypeError, ValueError) as e:
            raise DoesNotFit("Δεν διαβάζεται από αυτή την έκδοση.") from e
    known.update(learned)


def _lock_for(entry: dict[str, Any]) -> Any:
    """Never both (core/locks.py). No single action of the app touches real and virtual money at once."""
    touched = {c["t"] for c in entry["changes"]}
    if touched & {"paper_accounts", "paper_trades"}:
        if "portfolio_transactions" in touched:
            raise DoesNotFit("Δεν διαβάζεται από αυτή την έκδοση.")
        return paper_lock
    return money_lock


def _put_in(db: Session, user: User, todo: list[dict[str, Any]], known: Known) -> None:
    for c in todo:
        if c["t"] not in KINDS or (c["t"] == "app_settings" and not str(c["id"]).startswith(MINE_SETTINGS)):
            raise DoesNotFit("Αυτό αλλάζει μόνο από τον υπολογιστή.")
    if moves := [c for c in todo if c["t"] == "portfolio_transactions"]:
        _tell_drawdown(db, user, moves, known)
    later = []
    for c in todo:
        if c["old"] is not None and c["new"] is not None:
            try:
                _change(db, user, c, known)
            except DoesNotFit:
                if not _names_new(c, todo):
                    raise
                later.append(c)
    for c in reversed(todo):
        if c["new"] is None:
            _remove(db, user, c, known)
    for c in todo:
        if c["old"] is None:
            _add(db, user, c, known)
    for c in later:
        _change(db, user, c, known)


def _names_new(c: dict[str, Any], todo: list[dict[str, Any]]) -> bool:
    text = json.dumps(c["new"])
    return any(f'"{x["id"]}"' in text for x in todo if x["old"] is None and isinstance(x["id"], str))


def _mine_or_raise(name: str, row: dict[str, Any], user: User) -> None:
    if _owned(name) and row["user_id"] not in (user.id, None):
        raise DoesNotFit("Δεν είναι δικό σου.")


def _change(db: Session, user: User, c: dict[str, Any], known: Known) -> None:
    name, t = c["t"], _table(c["t"])
    i = c["id"] if name == "app_settings" else _here(known, c["id"])
    now = _row(db, name, i)
    if now is None:
        if name == "notifications":
            return  # an old message that is gone here: nothing to mark as read
        raise DoesNotFit("Σβήστηκε στον υπολογιστή στο μεταξύ.")
    _mine_or_raise(name, now, user)
    values = {}
    for col, new in c["new"].items():
        if (name, col) in BIG or col == "user_id":
            continue
        old = _in(db, name, col, c["old"][col], known, user)
        values[col] = _value(t.c[col], merge(old, _in(db, name, col, new, known, user), now[col], col))
    if values:
        db.execute(t.update().where(t.c[_pk(name)] == i).values(**values))


def _remove(db: Session, user: User, c: dict[str, Any], known: Known) -> None:
    name, t = c["t"], _table(c["t"])
    i = c["id"] if name == "app_settings" else _here(known, c["id"])
    now = _row(db, name, i)
    if now is None:
        return  # gone on both sides
    _mine_or_raise(name, now, user)
    for col, old in c["old"].items():
        if (name, col) in BIG or col in MOVING or col == "user_id":
            continue
        if _in(db, name, col, old, known, user) != now[col]:
            raise DoesNotFit("Άλλαξε στον υπολογιστή στο μεταξύ, γι' αυτό δεν σβήστηκε.")
    db.execute(t.delete().where(t.c[_pk(name)] == i))


def _add(db: Session, user: User, c: dict[str, Any], known: Known) -> None:
    name, t, pk = c["t"], _table(c["t"]), _pk(c["t"])
    new = {col: _in(db, name, col, v, known, user) for col, v in c["new"].items() if col in t.columns}
    if name == "app_settings":
        now = _row(db, name, c["id"])
        if now is None:
            db.execute(insert(t).values(key=c["id"], **{k: _value(t.c[k], v) for k, v in new.items()}))
        elif now["value"] != new["value"]:
            values = merge({}, new["value"], now["value"], "value") if isinstance(new["value"], dict) else None
            if values is None:
                raise DoesNotFit("Άλλαξε και στον υπολογιστή στο μεταξύ. Κρατήθηκε αυτό που έχει ο υπολογιστής.")
            db.execute(t.update().where(t.c.key == c["id"]).values(value=values))
        return
    twin = _twin(db, name, new, user)
    if twin is not None:
        if any(twin[k] != v for k, v in new.items() if k not in MOVING and k != "created_at" and (name, k) not in BIG):
            raise DoesNotFit("Υπάρχει ήδη στον υπολογιστή, με άλλα στοιχεία. Κρατήθηκε αυτό που έχει ο υπολογιστής.")
        known[c["id"]] = twin[pk]
        return
    known[c["id"]] = db.execute(insert(t).values(**{k: _value(t.c[k], v) for k, v in new.items()})).inserted_primary_key[0]


# ------------------------------------------------------------------ in words


def _amount(v: Any) -> str:
    return eur(float(v))


def _when(v: str | None) -> str:
    from app.core.timeutil import athens_local

    return f"{athens_local(datetime.fromisoformat(v)):%d/%m/%Y %H:%M}" if v else ""


def _trade_words(row: dict[str, Any], paper: bool) -> str:
    d = row["data"]
    what = {"buy": "Αγορά", "sell": "Πώληση"}[row["kind"]]
    qty = str(d["quantity"]).rstrip("0").rstrip(".").replace(".", ",") if "." in str(d["quantity"]) else str(d["quantity"])
    text = f"{what} {qty} {row['symbol']} στα {_amount(d['price_eur'])}"
    if float(d.get("fee_eur") or 0):
        text += f" με προμήθεια {_amount(d['fee_eur'])}"
    return f"{text}, {_when(row['executed_at'])}{' (εικονικά χρήματα)' if paper else ''}"


_WORDS = {
    "venues": "Πλατφόρμα", "venue_listings": "Νομίσματα μιας πλατφόρμας", "financial_profile_versions": "Οικονομικό Προφίλ", "monthly_plans": "Μηνιαίο πλάνο",
    "waits": "Αναμονή 24 ωρών", "fund_approvals": "Έγκριση από το Ταμείο Ευκαιριών", "proof_documents": "Αποδεικτικό αγοράς",
    "paper_accounts": "Εικονικός λογαριασμός", "decision_entries": "Ημερολόγιο αποφάσεων", "improvement_requests": "Αίτημα βελτίωσης",
    "agent_messages": "Συζήτηση με τον βοηθό", "notifications": "Ειδοποίηση", "app_settings": "Ρυθμίσεις",
}
_SETTING_WORDS = {
    "agent.name": "όνομα του βοηθού", "daily_report_hour": "ώρα της ημερήσιας σύνοψης", "weekly_review_hour": "ώρα της εβδομαδιαίας ανασκόπησης",
    "scoring.weights": "βάρη της βαθμολογίας", "venue_mode": "πού ψάχνει η έρευνα", "notifications:": "ποιες ειδοποιήσεις θέλεις",
}


def words(change: dict[str, Any]) -> str | None:
    """One line in Greek for the owner to say yes to. None for what needs no line of its own."""
    if is_quiet(change):
        return None
    name, old, new = change["t"], change["old"], change["new"]
    row = new if new is not None else old
    verb = "Νέο" if old is None else "Διαγραφή" if new is None else "Αλλαγή"
    if old is not None and new is not None and set(new) <= MOVING:
        return None
    if name in ("portfolio_transactions", "paper_trades") and "kind" in row:
        text = _trade_words(row, name == "paper_trades")
        return text if old is None else f"Διαγραφή: {text}"
    if name == "watchlist_items":
        if "symbol" in row:
            return f"{row['name']} ({row['symbol']}) {'στη Λίστα παρακολούθησης' if old is None else 'εκτός Λίστας παρακολούθησης'}"
        said = [f"ειδοποίηση {way} από {coin_price(new[c])}" if new[c] is not None else f"χωρίς ειδοποίηση {way} από μια τιμή"
                for c, way in (("alert_below_eur", "κάτω"), ("alert_above_eur", "πάνω")) if c in new]
        said += ["σημείωση"] if "note" in new else []
        return f"Λίστα παρακολούθησης, {change.get('about') or 'ένα νόμισμα'}: {', '.join(said) or 'αλλαγή'}"
    if name == "reminders":
        text = (row.get("data") or {}).get("text") if isinstance(row.get("data"), dict) else None
        return f"Υπενθύμιση{' (διαγραφή)' if new is None else ' (αλλαγή)' if old is not None else ''}{f': {text}' if text else ''}"
    if name == "monthly_actuals":
        return f"Πραγματικά έξοδα και έσοδα{' ' + row['month'] if 'month' in row else ''}{' (διαγραφή)' if new is None else ''}"
    if name == "wallets":
        return "Νέο πορτοφόλι για παρακολούθηση" if old is None else "Πορτοφόλι εκτός παρακολούθησης" if new is None else None
    if name == "venues" and new is not None and old is not None:
        whose = change.get("about") or "άλλη πλατφόρμα"
        if "is_active" in new:
            return f"Η πλατφόρμα που χρησιμοποιείς: {whose}" if new["is_active"] else None
        return f"Αλλαγή στα στοιχεία της πλατφόρμας: {whose}"
    if name == "app_settings":
        return f"Ρυθμίσεις: {next((w for k, w in _SETTING_WORDS.items() if str(change['id']).startswith(k)), 'αλλαγή')}"
    if name == "paper_accounts" and old is not None and new is not None:
        return "Αλλαγή στα όρια (stop ή στόχος) εικονικής θέσης"
    return f"{_WORDS.get(name, name)}: {verb.lower() if verb != 'Νέο' else 'νέα εγγραφή'}"


def lines(entry: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for c in entry["changes"]:
        w = words(c)
        if w and w not in out:
            out.append(w)
    if any("εικονικά χρήματα" in w for w in out):  # the levels that came with a paper trade
        out = [w for w in out if not w.startswith("Αλλαγή στα όρια")]
    return out


# ------------------------------------------------------------------ the locked file


MAGIC = b"GSPH1\n"


def lock(key: bytes, who: str, data: dict[str, Any]) -> bytes:
    """`who` (pc, or the phone's number) is part of the seal: one file cannot be passed off as the other."""
    import os

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    plain = gzip.compress(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode(), 6)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, plain, MAGIC + who.encode())


class WrongKey(Exception):
    pass


MOST_BYTES = 80 * 1024 * 1024


def unlock(key: bytes, who: str, blob: bytes) -> dict[str, Any]:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28 or len(blob) > MOST_BYTES:
        raise WrongKey
    at = len(MAGIC)
    try:
        plain = AESGCM(key).decrypt(blob[at:at + 12], blob[at + 12:], MAGIC + who.encode())
    except InvalidTag as e:
        raise WrongKey from e
    data = json.loads(gzip.decompress(plain))
    if not isinstance(data, dict):
        raise WrongKey
    return data


def names_of(entries: Iterable[dict[str, Any]]) -> set[str]:
    return {c["id"] for e in entries for c in e["changes"] if c["old"] is None and isinstance(c["id"], str)}
