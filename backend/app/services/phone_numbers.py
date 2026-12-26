# ruff: noqa: E501
"""The number of each row on the phone.

A page names a row by its number, and it may stay open while a newer copy of the computer takes the place of the data
under it. Both devices give the next number to a row of their own, and the number of the purchase that was deleted last
goes to the next one: a button of an open page would then change another coin. So on the phone

- what is written there takes numbers that the computer never reaches,
- a row that comes again with a newer copy, or is laid on it again, keeps the number it had,
- a number is never given twice: an open page finds its own row or none.

The computer's own numbers do not change, and none of them travels: a row travels under what it is (phone_data.who).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import event, func, inspect, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.services import phone_data

# The tables whose rows are named by their number, on a page or in an action.
NUMBERED = ("watchlist_items", "wallets", "waits", "reminders", "fund_approvals", "portfolio_transactions", "proof_documents", "paper_trades",
            "decision_entries", "improvement_requests", "agent_messages", "notifications")
# Written by the research, which a newer copy replaces. Their numbers stay in what the owner closed on the first page and in a virtual purchase.
RESEARCH = ("news_items", "signal_ledger")
# Here the order of the numbers says what came first, among rows with the same value of this column (None: among all of them).
IN_ORDER: dict[str, str | None] = {"portfolio_transactions": "executed_at", "paper_trades": "executed_at", "fund_approvals": None, "agent_messages": None}

FAR = 10**8
AHEAD = 50_000  # the second engine works on a copy: what it writes meanwhile never meets what the first one writes
MOST_TOLD = 300

Tables = dict[str, Any]


class Numbers:
    def __init__(self, kept: dict[str, Any] | None = None) -> None:
        kept = kept or {}
        self.free: int = max(FAR, kept.get("free", 0))  # the next one of the phone's own
        self.seen: dict[str, int] = dict(kept.get("seen", {}))  # table -> the computer's highest number that was ever here
        self.told: list[int] = list(kept.get("told", []))  # the messages that this engine wrote by itself, not those of a scan
        self.ahead = 0
        self._measured = False
        self._had: dict[str, dict[str, list[int]]] = {}
        self._same: phone_data.Same = {}
        self._coming: dict[str, int] = {}

    def kept(self) -> dict[str, Any]:
        self.told = self.told[-MOST_TOLD:]
        return {"free": self.free, "seen": self.seen, "told": self.told}

    # ---- what is written here

    def watch(self, maker: sessionmaker[Session]) -> None:
        """Every row that the app writes through this maker, which is the phone's own."""
        event.listen(maker, "before_flush", self._born)
        self._measured = False

    def _born(self, db: Session, *_: Any) -> None:
        new = [o for o in db.new if getattr(o, "__tablename__", None) in NUMBERED + RESEARCH and o.id is None]
        for o in sorted(new, key=lambda o: inspect(o).insert_order):
            self.measure(db.connection())
            o.id = self.next()
            if o.__tablename__ == "notifications":
                self.told.append(o.id)

    def next(self) -> int:
        self.free += 1
        return self.free - 1

    def measure(self, conn: Connection) -> None:
        """Above everything that is here. Once for each database that is opened."""
        if not self._measured:
            tops = [conn.execute(select(func.max(phone_data._table(name).c.id))).scalar() or 0 for name in NUMBERED + RESEARCH]
            self.free, self.ahead, self._measured = max(self.free, max(tops) + 1) + self.ahead, 0, True

    # ---- another database takes the place of this one

    def remember(self, conn: Connection, same: phone_data.Same, names: Iterable[str] = NUMBERED) -> None:
        """How the rows are called here, before the other one comes. `same`: see phone_data.put_in."""
        self.measure(conn)
        self._same, self._had = dict(same), {}
        for name in names:
            raw, had = phone_data._raw(name), self._had.setdefault(name, {})
            for r in conn.execute(select(raw.c.id, *[raw.c[c] for c in phone_data._who_cols(name)]).order_by(raw.c.id)).mappings():
                had.setdefault(phone_data.key(name, phone_data._who_raw(name, dict(r))), []).append(r["id"])

    def fit(self, tables: Tables, piece: Callable[[str], list[Any]]) -> tuple[Tables, dict[str, dict[int, int]]]:
        """(the tables of a newer copy with the numbers that their rows have here, table -> number on the computer -> the one here).
        What points to such a row follows it."""
        out, to = dict(tables), {}
        for name in NUMBERED:
            if block := tables.get(name):
                cols, rows = block["columns"], [list(r) for some in (block["rows"], *map(piece, block.get("pieces") or [])) for r in some]
                rows.sort(key=lambda r, at=cols.index("id"): r[at])
                out[name], to[name] = {"columns": cols, "rows": rows}, self._names(name, cols, rows)
        for name, numbers in to.items():
            kind, cols, rows = phone_data.KINDS[name], out[name]["columns"], out[name]["rows"]
            points = {cols.index(c): to[other] for c, other in {"id": name, **kind.refs}.items() if other in to and c in cols}
            lists = {cols.index(c): (k, to[other]) for c, (k, other) in kind.lists.items() if other in to and c in cols}
            for r in rows:
                for at, here in points.items():
                    r[at] = here.get(r[at])
                for at, (k, here) in lists.items():
                    r[at] = {**r[at], k: [here[i] for i in r[at].get(k) or [] if i in here]}
            self._coming[name] = max(numbers, default=0)
        return out, to

    def _names(self, name: str, cols: list[str], rows: list[list[Any]]) -> dict[int, int]:
        had, seen, out, last = self._had.get(name, {}), self.seen.get(name, 0), {}, {}
        if not set(phone_data._who_cols(name)) <= set(cols):
            had = {}  # the computer has an older version, without a part of what tells its rows apart
        for r in rows:
            row = dict(zip(cols, r, strict=True))
            mine, i = had.get(phone_data.key(name, phone_data.who(name, row))) if had else None, row["id"]
            here = mine.pop(0) if mine else i if i > seen else None  # a lower one may have been another row's
            if name in IN_ORDER:
                moment = row.get(IN_ORDER[name] or "")
                here = None if here is not None and here <= last.get(moment, 0) else here
                last[moment] = out[i] = here or self.next()
            else:
                out[i] = here or self.next()
        return out

    def came(self) -> None:
        """The copy whose rows were named by `fit` is in."""
        self.seen.update({name: max(top, self.seen.get(name, 0)) for name, top in self._coming.items()})
        self._coming = {}

    def again(self, name: str, w: list[Any]) -> int | None:
        """The number for a row that is laid once more: the one it had."""
        if name not in NUMBERED:
            return None
        k, had = phone_data.key(name, w), self._had.get(name, {})
        left = had.get(phone_data.key(name, self._same[k]) if k in self._same else k) or had.get(k)
        return left.pop(0) if left else self.next()

    def follow(self, other: Numbers) -> None:
        """After the data went back to what the browser had kept: no number that was given since then is given again."""
        self.free = max(self.free, other.free)
        self.seen = {name: max(self.seen.get(name, 0), other.seen.get(name, 0)) for name in self.seen.keys() | other.seen.keys()}
