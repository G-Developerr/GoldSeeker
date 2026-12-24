# ruff: noqa: E501
"""The connection with the owner's Revolut X account: purchases and sales come in without typing them.

- Off until the owner makes a key for it. The pair of keys is made on this computer, the private one is stored
  encrypted and is never shown; the owner gives Revolut X only the public one and asks for a read-only key.
- It reads finished orders and balances (providers/revolut_x.py) and nothing else. No order can be sent.
- What it finds becomes the same rows as an imported file (services/revolut_import.py): the same checks, the same
  duplicates, the same refusals. An order without its fee is not imported.
- An order that cannot go in, or that nobody answered for, is kept by its number and asked for again, so nothing is
  lost between two readings. The owner can put it aside; what the owner deleted does not come back by itself.
- By default every movement waits for the owner's yes. When the owner turns "by itself" on, only the certain ones
  go in alone; anything that looks like a record already there still waits.
- Balances are compared and shown, never stored. Messages say how many movements came, never which or how much.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import ProviderSecret, User
from app.providers.binance import Binance
from app.providers.revolut_x import (
    KEY_RE,
    UUID,
    RevolutX,
    RevolutXError,
    RevolutXMissing,
    RevolutXRefused,
    RevolutXUnavailable,
    new_pair,
)
from app.services import app_settings, audit, channels, jobs, notifications
from app.services import exchange_import as ex
from app.services import portfolio as port
from app.services import revolut_import as ri

KEY = "revolut_x"  # the row of the secret and of the state
FIRST = datetime(2024, 5, 1, tzinfo=UTC)  # the exchange opened in May 2024
BACK = timedelta(days=7)  # read again: an order can finish later than a newer one
EVERY = timedelta(hours=1)
KEEP_READ = 20 * 60  # seconds: from the reading to the owner's yes
MOST_ORDERS = 3000
MOST_AGAIN = 100  # of the ones that wait, in the hourly reading
MOST_KEPT = 5000
MOST_RATES = 600  # requests for euro rates; a thousand hours each
OPEN = ("new", "pending_new", "partially_filled")
ZERO = Decimal(0)

Factory = Callable[[str, str], RevolutX]
_lock = threading.Lock()  # one reading at a time
_read: dict[int, tuple[float, list[ri.Row]]] = {}  # user -> (when, rows), in memory only


class LinkError(ValueError):
    pass


class Stopped(LinkError):
    """The owner disconnected, or connected something else, while it was reading."""


@dataclass
class Found:
    rows: list[ri.Row]
    balances: list[dict[str, Any]]
    active: list[str]  # orders that still wait at the exchange
    asked: set[str]  # orders this reading looked at, there or not


def default_factory(api_key: str, private_pem: str) -> RevolutX:
    return RevolutX(api_key, private_pem)


def reset() -> None:
    _read.clear()


# ---------------------------------------------------------------- key


def _secret(db: Session) -> dict[str, Any] | None:
    row = db.get(ProviderSecret, KEY)
    return json.loads(row.secret) if row else None


def _save_secret(db: Session, value: dict[str, Any]) -> None:
    row = db.get(ProviderSecret, KEY)
    if row is None:
        db.add(ProviderSecret(provider_key=KEY, secret=json.dumps(value)))
    else:
        row.secret = json.dumps(value)


def _state(db: Session) -> dict[str, Any]:
    return dict(app_settings.get_setting(db, KEY) or {})


def _note(db: Session, **changes: Any) -> None:
    app_settings.set_setting(db, KEY, {**_state(db), **changes})


def linked(db: Session) -> bool:
    return bool((_secret(db) or {}).get("api_key"))


def view(db: Session) -> dict[str, Any]:
    s, st = _secret(db) or {}, _state(db)
    on = bool(s.get("api_key"))
    return {
        "linked": on, "public_key": s.get("public") if s and not on else None, "auto": bool(st.get("auto")) and on,
        "last_ok_at": st.get("last_ok") if on else None, "error": st.get("error") if on else None,
        "waiting": len(st.get("pending") or []) if on else 0, "attention": len(st.get("attention") or []) if on else 0,
    }


def start(db: Session, user: User) -> dict[str, Any]:
    """The first step: a new pair of keys. Asked again before the end, it shows the same public one."""
    s = _secret(db)
    if s and s.get("api_key"):
        raise LinkError("Το Revolut X είναι ήδη συνδεδεμένο. Αποσύνδεσέ το πρώτα.")
    if s is None:
        private, public = new_pair()
        _save_secret(db, {"private": private, "public": public, "api_key": None})
        audit.record(db, "revolut.pair_made", user_id=user.id)
        db.commit()
    return view(db)


def finish(db: Session, user: User, api_key: str, factory: Factory = default_factory) -> dict[str, Any]:
    s, api_key = _secret(db), api_key.strip()
    if s is None:
        raise LinkError("Ξεκίνα τη σύνδεση από το πρώτο βήμα")
    if s.get("api_key"):
        raise LinkError("Το Revolut X είναι ήδη συνδεδεμένο. Αποσύνδεσέ το πρώτα.")
    if KEY_RE.fullmatch(api_key) is None:
        raise LinkError("Αυτό δεν μοιάζει με κλειδί του Revolut X: έχει 64 γράμματα και αριθμούς. Μη βάλεις εδώ το δημόσιο κλειδί ή κωδικό σου.")
    client = factory(api_key, s["private"])
    try:
        client.balances()
    except RevolutXError as e:
        raise LinkError(str(e)) from e
    finally:
        client.close()
    _save_secret(db, {**s, "api_key": api_key})
    app_settings.set_setting(db, KEY, {"auto": False, "linked_at": utcnow().isoformat(), "ignored": _state(db).get("ignored") or []})
    audit.record(db, "revolut.linked", user_id=user.id)
    db.commit()
    return view(db)


def remove(db: Session, user: User) -> None:
    """The keys are deleted here. What was imported stays: it is the owner's record."""
    row = db.get(ProviderSecret, KEY)
    if row is not None:
        db.delete(row)
        audit.record(db, "revolut.unlinked", user_id=user.id)
    app_settings.set_setting(db, KEY, {"ignored": _state(db).get("ignored") or []})
    db.commit()
    _read.pop(user.id, None)


def set_auto(db: Session, user: User, on: bool) -> dict[str, Any]:
    if not linked(db):
        raise LinkError("Δεν έχεις συνδέσει το Revolut X")
    _note(db, auto=on)
    audit.record(db, "revolut.auto", user_id=user.id, on=on)
    db.commit()
    return view(db)


# ---------------------------------------------------------------- reading


def _ms(at: datetime) -> int:
    return int(at.timestamp() * 1000)


def _when(v: Any) -> datetime | None:
    if isinstance(v, bool) or not isinstance(v, int) or not 1_200_000_000_000 < v < 5_000_000_000_000:
        return None
    return datetime.fromtimestamp(v / 1000, UTC)


def _num(v: Any) -> Decimal | None:
    return ex.number(v) if isinstance(v, str) else None


def _trade(line: int, o: dict[str, Any]) -> ex.Trade | str:
    base, _, quote = str(o.get("symbol") or "").upper().partition("/")
    side = str(o.get("side") or "")
    qty, total, price = _num(o.get("filled_quantity")), _num(o.get("filled_amount")), _num(o.get("average_fill_price"))
    if price is None and total is not None and qty:
        price = total / qty
    if total is None and price is not None and qty:
        total = price * qty
    if o.get("total_fee") is None:
        return "no_fee_given"
    fee, coin = _num(o["total_fee"]), str(o.get("fee_currency") or "").upper()
    if not coin:
        if fee != 0:
            return "no_fee_given"
        coin = quote
    at = _when(o.get("updated_date")) or _when(o.get("created_date"))
    if at is None:
        return "bad_date"
    return ex.trade(line, side, base, quote, qty, price, total, fee, coin, at)


def _id(r: ri.Row) -> str:
    return (r.ref or "").partition(":")[0]


def _fetch(db: Session, user: User, factory: Factory, binance: Callable[[], Binance], now: datetime, everything: bool = False, again: int = MOST_ORDERS) -> Found:
    s, st = _secret(db), _state(db)
    if not s or not s.get("api_key"):
        raise LinkError("Δεν έχεις συνδέσει το Revolut X")
    # From the beginning the first time; then from a little before the last reading.
    since = FIRST if everything or not st.get("last_ok") else max(FIRST, min(datetime.fromisoformat(st["last_ok"]), now) - BACK)
    aside = set() if everything else set(st.get("ignored") or [])
    db.rollback()  # nothing is held open while the exchange answers
    known = {t.ref for t in port.transactions(db, user) if t.ref}
    db.rollback()
    client = factory(s["api_key"], s["private"])
    try:
        balances = client.balances()
        # Before the finished ones: an order that ends in between is seen as active now and looked at next time.
        active = [o["id"] for o in client.active() if re.fullmatch(UUID, o["id"])]
        still = set(active)
        # An order that was cancelled half way did buy something, so every state is read.
        found = [o for o in client.orders(_ms(since), _ms(now)) if (_num(o.get("filled_quantity")) or ZERO) > 0 and re.fullmatch(UUID, o["id"]) and o["id"] not in still and o.get("status") not in OPEN]
        # Paid with another coin: only when both sides are here is there nothing more to show.
        fresh = [o["id"] for o in found if o["id"] not in aside and not all(f"{o['id']}:{leg}" in known for leg in ((0,) if str(o.get("symbol", "")).upper().endswith("/EUR") else (0, 1)))]
        # What waited since an older reading, and what has ended since: a limit order may take months.
        waited = list(dict.fromkeys([*reversed((st.get("pending") or [])[-again:]), *(st.get("attention") or [])[-again:], *(st.get("open") or [])]))
        seen = {o["id"] for o in found}
        older = [i for i in waited if i not in still and i not in aside and i not in seen]
        if len(fresh) + len(older) > MOST_ORDERS:
            raise LinkError("Έχεις πάρα πολλές εντολές για αυτόν τον δρόμο. Κάνε εξαγωγή σε CSV και βάλε το αρχείο.")
        full = []
        for i in [*fresh, *older]:  # the fee is only here
            try:
                o = client.order(i)
                if (_num(o.get("filled_quantity")) or ZERO) <= 0 or o.get("status") in OPEN:
                    continue
                if o.get("status") != "filled" and (at := client.last_fill(i)):
                    o = {**o, "updated_date": at}  # not the moment it was cancelled
                full.append(o)
            except RevolutXMissing:
                continue
    finally:
        client.close()
    if (_secret(db) or {}).get("api_key") != s["api_key"]:
        raise Stopped("Η σύνδεση με το Revolut X άλλαξε όσο διάβαζα. Τίποτα δεν μπήκε.")
    db.rollback()
    full.sort(key=lambda o: (o.get("updated_date") or 0, o["id"]))
    trades = []
    for i, o in enumerate(full, 1):
        trades.append((i, str(o.get("symbol") or "").upper().replace("/", "")[:24], str(o.get("side") or "")[:10], _trade(i, o)))
    source = binance()
    try:
        rows = ex.rows_of(trades, ri.VENUE_KEY, ex.market_rates(source, MOST_RATES))
    finally:
        source.close()
    for r in rows:
        o = full[r.line % ex.LEG - 1]
        r.ref = f"{o['id']}:{r.line // ex.LEG}"
        if r.status == "error":
            r.executed_at, r.kind = r.executed_at or _when(o.get("updated_date")), r.kind or (o.get("side") if o.get("side") in ("buy", "sell") else None)
            r.symbol = str(o.get("symbol") or "").upper().partition("/")[0][:24] or r.symbol
    return Found(rows, balances, active, {*seen, *older})


def _differences(db: Session, user: User, balances: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Coins whose quantity here is not the one the exchange holds. Only of what is recorded as being there."""
    there: dict[str, Decimal] = {}
    for b in balances:
        coin, total = str(b.get("currency") or "").upper(), _num(b.get("total"))
        if coin and coin not in ex.STATE and total is not None:
            there[coin] = there.get(coin, ZERO) + total + (_num(b.get("staked")) or ZERO)
    here: dict[str, Decimal] = {}
    for t in port.transactions(db, user):
        if t.venue_key == ri.VENUE_KEY:
            here[t.symbol] = here.get(t.symbol, ZERO) + (t.quantity if t.kind == "buy" else -t.quantity)
    out = []
    for coin in sorted({*there, *here}):
        a, b = there.get(coin, ZERO), max(ZERO, here.get(coin, ZERO))
        if abs(a - b) > max(a, b) / 1000 + port.QTY_EPS:
            out.append({"symbol": coin, "there": port._fmt_qty(a), "here": port._fmt_qty(b)})  # noqa: SLF001
    return out


def _stand(rows: list[ri.Row]) -> tuple[list[str], list[str]]:
    """Orders that wait for a yes, and orders that cannot go in as they are. In time order, once each."""
    waiting = list(dict.fromkeys(_id(r) for r in rows if r.status in ("new", "possible_duplicate")))
    return waiting, list(dict.fromkeys(_id(r) for r in rows if r.status == "error" and _id(r) not in waiting))


def _remember(db: Session, rows: list[ri.Row], asked: set[str], **more: Any) -> None:
    st = _state(db)
    out = set(st.get("ignored") or [])
    waiting, attention = _stand(rows)
    keep = lambda old, new: [*(i for i in old or [] if i not in asked), *(i for i in new if i not in out)][-MOST_KEPT:]  # noqa: E731
    _note(db, pending=keep(st.get("pending"), waiting), attention=keep(st.get("attention"), attention), **more)


def _busy() -> bool:
    return not _lock.acquire(timeout=1)


def _failed(db: Session, e: Exception) -> None:
    db.rollback()
    _note(db, error=str(e))
    db.commit()


def look(db: Session, user: User, factory: Factory = default_factory, binance: Callable[[], Binance] = Binance, now: datetime | None = None, everything: bool = False) -> dict[str, Any]:
    """What is new there. Nothing goes into the portfolio."""
    now = now or utcnow()
    if _busy():
        raise LinkError("Διαβάζω ήδη το Revolut X. Περίμενε λίγο.")
    try:
        f = _fetch(db, user, factory, binance, now, everything)
        _read[user.id] = (time.monotonic(), [replace(r) for r in f.rows])
        ri.against(db, user, f.rows)
        _remember(db, f.rows, f.asked, open=f.active, last_ok=now.isoformat(), error=None)
        db.commit()
        return {**ri.out([r for r in f.rows if r.status != "duplicate"]), "source": "Revolut X", "differences": _differences(db, user, f.balances), **view(db)}
    except Stopped:
        raise
    except (RevolutXError, ri.ImportFileError) as e:
        _failed(db, e)
        raise LinkError(str(e)) from e
    finally:
        _lock.release()


def accept(db: Session, user: User, refs: set[str]) -> int:
    """The movements the owner ticked, by the exchange's own number: a newer reading cannot change what they mean."""
    kept = _read.get(user.id)
    if kept is None or time.monotonic() - kept[0] > KEEP_READ:
        raise LinkError("Πέρασε ώρα από τότε που διάβασα το Revolut X. Πάτησε ξανά «Δες τι νέο υπάρχει».")
    lines = {r.line for r in kept[1] if r.ref in refs}
    changed = "Κάτι άλλαξε από τότε που τις διάβασα. Πάτησε ξανά «Δες τι νέο υπάρχει»."
    if len(lines) != len(refs):
        raise LinkError(changed)
    try:
        n = len(ri.store(db, user, [replace(r) for r in kept[1]], lines))
    except ri.ImportFileError as e:
        db.rollback()
        raise LinkError(changed) from e
    again = [replace(r) for r in kept[1]]
    ri.against(db, user, again)
    taken = {ref.partition(":")[0] for ref in refs}
    _note(db, ignored=[i for i in _state(db).get("ignored") or [] if i not in taken])
    _remember(db, again, {_id(r) for r in again})
    db.commit()
    return n


def leave_out(db: Session, refs: set[str]) -> None:
    """These orders are not asked about again, and never go in by themselves. The caller commits."""
    ids, st = {ref.partition(":")[0] for ref in refs}, _state(db)
    _note(db, **{k: [i for i in st.get(k) or [] if i not in ids] for k in ("pending", "attention")},
          ignored=[*(i for i in st.get("ignored") or [] if i not in ids), *sorted(ids)][-MOST_KEPT:])  # fmt: skip


def ignore(db: Session, user: User, refs: set[str]) -> dict[str, Any]:
    kept = _read.get(user.id)
    if kept is None or not refs <= {r.ref for r in kept[1]}:
        raise LinkError("Πάτησε ξανά «Δες τι νέο υπάρχει» και διάλεξε από εκεί.")
    leave_out(db, refs)
    db.commit()
    return view(db)


def due(db: Session, now: datetime) -> bool:
    st = _state(db)
    tried = st.get("tried")
    return linked(db) and (not tried or not timedelta(0) <= now - datetime.fromisoformat(tried) < EVERY)


def run(db: Session, user: User, factory: Factory = default_factory, binance: Callable[[], Binance] = Binance, now: datetime | None = None, channel: channels.ChannelFactory = channels.default_factory) -> object:
    """Once an hour: tells that something new is there, or puts the certain ones in when the owner asked for it."""
    now = now or utcnow()
    if not due(db, now) or _busy():
        return jobs.SKIPPED
    try:
        _note(db, tried=now.isoformat())
        db.commit()
        before = _state(db)
        try:
            f = _fetch(db, user, factory, binance, now, again=MOST_AGAIN)
        except RevolutXUnavailable:
            raise
        except Stopped:
            return 0
        except (RevolutXRefused, LinkError, ri.ImportFileError) as e:
            _failed(db, e)
            notifications.notify(db, user, "system", "revolut_key", "Η σύνδεση με το Revolut X σταμάτησε", str(e), severity="warning", link="/portfolio#revolut", window=timedelta(days=7), factory=channel, now=now)
            return 0
        rows = [replace(r) for r in f.rows]
        ri.against(db, user, rows)
        added = 0
        if _state(db).get("auto"):  # as it stands now, not when the reading began
            sure = _certain(rows)
            if sure:
                try:
                    added = len({r.group or r.line for r in rows if r.line in sure})
                    ri.store(db, user, [replace(r) for r in f.rows], sure)
                except (ri.ImportFileError, port.PortfolioError):
                    db.rollback()
                    added = 0  # they stay as waiting, for the owner to see why
                rows = [replace(r) for r in f.rows]
                ri.against(db, user, rows)
        _remember(db, rows, f.asked, open=f.active, last_ok=now.isoformat(), error=None)
        db.commit()
        waiting = len(_state(db)["pending"])
        if added:
            what = "1 κίνηση μπήκε" if added == 1 else f"{added} κινήσεις μπήκαν"
            notifications.notify(db, user, "revolut", f"revolut_in:{now.isoformat()}", f"{what} από το Revolut X", "Δες την στο Χαρτοφυλάκιο." if added == 1 else "Δες τις στο Χαρτοφυλάκιο.", link="/portfolio", window=timedelta(hours=1), factory=channel, now=now)
        if waiting and waiting > (0 if added else len(before.get("pending") or [])):
            what = "1 κίνηση περιμένει" if waiting == 1 else f"{waiting} κινήσεις περιμένουν"
            notifications.notify(db, user, "revolut", f"revolut_wait:{now.isoformat()}", f"{what} το ναι σου", "Τις βρήκα στο Revolut X. Διάλεξε ποιες μπαίνουν στο Χαρτοφυλάκιο.", link="/portfolio#revolut", window=timedelta(hours=1), factory=channel, now=now)
        # A rate that did not answer is asked for again in an hour: it is not the owner's problem yet.
        stuck = {_id(r) for r in rows if r.status == "error" and r.reason != "no_rate"} - {*(before.get("attention") or []), *(before.get("ignored") or [])}
        if stuck:
            what = "1 κίνηση δεν μπορεί" if len(stuck) == 1 else f"{len(stuck)} κινήσεις δεν μπορούν"
            notifications.notify(db, user, "revolut", f"revolut_stuck:{now.isoformat()}", f"{what} να μπει μόνη της" if len(stuck) == 1 else f"{what} να μπουν μόνες τους", "Δες γιατί, στη σύνδεση με το Revolut X.", link="/portfolio#revolut", window=timedelta(hours=1), factory=channel, now=now)
        return added + waiting
    finally:
        _lock.release()


def _certain(rows: list[ri.Row]) -> set[int]:
    """Lines of whole trades with nothing doubtful in any of their movements."""
    doubtful = {r.group for r in rows if r.group is not None and r.status not in ("new", "duplicate")}
    return {r.line for r in rows if r.status == "new" and r.group not in doubtful}
