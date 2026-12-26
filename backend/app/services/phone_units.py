# ruff: noqa: E501
"""Entries of the phone that go in together or not at all.

A purchase is corrected by deleting it and writing it again. On the phone these are two actions, so two entries, and by the
time the owner says yes the computer may have a later sale: one of the two would fit without the other, and the same
purchase would be there twice, or nowhere. `units` finds the entries that make one correction and `compose` makes one entry
out of them, with what changed from the first to the last. Everything else stays one entry, one answer.
"""

from __future__ import annotations

from typing import Any

from app.services import phone_data
from app.services.phone_data import Trade

Entry = dict[str, Any]
REAL = "portfolio_transactions"


def _like(old: Trade, new: Trade) -> bool:
    """Written again with something else in it. Whoever corrects a purchase leaves most of it as it was."""
    minute = old.at.replace(second=0, microsecond=0) == new.at.replace(second=0, microsecond=0)
    if (old.kind, old.symbol) != (new.kind, new.symbol):  # also another coin, or a sale that was a purchase
        return minute and old.quantity == new.quantity
    return minute or old.quantity == new.quantity or old.price == new.price


def _spans(entries: list[Entry]) -> list[tuple[int, int]]:
    """From the entry with the one half to the entry with the other: deleted and written again, or written and deleted."""
    out: list[tuple[int, int]] = []
    born: dict[str, int] = {}
    gone: list[tuple[int, Trade]] = []
    for n, e in enumerate(entries):
        for c in e["changes"]:
            if c["t"] != REAL:
                continue
            if c["new"] is None:
                t = phone_data.trade_of(c["old"])
                if t.who in born:
                    out.append((born.pop(t.who), n))
                gone.append((n, t))
            elif c["old"] is None:
                t = phone_data.trade_of(c["new"])
                born[t.who] = n
                if was := next((g for g in gone if _like(g[1], t)), None):
                    gone.remove(was)
                    out.append((was[0], n))
    return out


def _touches(e: Entry) -> set[Any]:
    """The rows that an entry is about, and for a trade everything that has to stand next to it: its coin and its minute."""
    out: set[Any] = set()
    for c in e["changes"]:
        kind = phone_data.KINDS[c["t"]]
        out.add(phone_data.key(c["t"], c["id"]))
        for side in (c["old"], c["new"], c.get("seen")):
            for col, v in (side or {}).items():
                if v is not None and col in kind.refs:
                    out.add(phone_data.key(kind.refs[col], v))
                elif v is not None and col in kind.lists:
                    out |= {phone_data.key(kind.lists[col][1], w) for w in v.get(kind.lists[col][0]) or []}
        if c["t"] == REAL:
            t = phone_data.trade_of(c["new"] or c["old"])
            out |= {("coin", t.symbol), ("minute", t.at.replace(second=0, microsecond=0))}
    return out


def _virtual(e: Entry) -> bool:
    return any(c["t"] in ("paper_accounts", "paper_trades") for c in e["changes"])  # another lock (core/locks.py)


def units(entries: list[Entry], readable: list[bool] | None = None) -> list[list[Entry]]:
    """The entries in groups, in the order in which they go in. A group stands where its last entry stands. What this version cannot read
    stands alone."""
    ok = [n for n in range(len(entries)) if readable is None or readable[n]]
    some = [entries[n] for n in ok]
    groups: list[list[int]] = []  # places in `some`
    for low, high in sorted(_spans(some)):
        if low == high:
            continue
        if groups and low <= groups[-1][-1]:  # corrections that cross are one: the sale and what was bought with it
            groups[-1] = sorted({*groups[-1], low, high})
        else:
            groups.append([low, high])
    for g in groups:
        about = set().union(*(_touches(some[n]) for n in g))
        left = [n for n in range(g[0] + 1, g[-1]) if n not in g and not _virtual(some[n])]
        while more := next((n for n in left if _touches(some[n]) & about), None):
            left.remove(more)
            g.append(more)
            about |= _touches(some[more])
        g.sort()
    last = {ok[g[-1]]: [entries[ok[n]] for n in g] for g in groups}
    inside = {ok[n] for g in groups for n in g}
    return [last.get(n) or [e] for n, e in enumerate(entries) if n in last or n not in inside]


def compose(unit: list[Entry]) -> Entry:
    """One entry that does what all of them did. Each change remembers which one it came from."""
    if len(unit) == 1:
        return unit[0]
    out: list[dict[str, Any] | None] = []
    rows: dict[str, list[int]] = {}  # the row -> where its changes are in `out`
    for e in unit:
        for given in e["changes"]:
            c = {**given, "n": e["n"], "at": e["at"], "base": e.get("base")}
            mine = rows.setdefault(phone_data.key(c["t"], c["id"]), [])
            last = out[mine[-1]] if mine else None
            if last is None or last["new"] is None or c["old"] is None:
                mine.append(len(out))
                out.append(c)
            elif c["new"] is None:
                if last["old"] is None:  # born and gone in between
                    out[mine.pop()] = None
                else:
                    out[mine[-1]] = {**c, "old": {**c["old"], **last["old"]}}
            elif last["old"] is None:
                out[mine[-1]] = {**last, "new": {**last["new"], **c["new"]}}
            else:
                old, new = {**c["old"], **last["old"]}, {**last["new"], **c["new"]}
                seen = {k: v for k, v in {**(c.get("seen") or {}), **(last.get("seen") or {})}.items() if k not in new}
                out[mine[-1]] = {**last, "old": old, "new": new, **({"seen": seen} if last.get("seen") is not None else {})}
    return {"n": unit[-1]["n"], "at": unit[-1]["at"], "base": unit[-1].get("base"), "changes": [c for c in out if c is not None]}
