# ruff: noqa: E501
"""The computer's side of the link with the GoldSeeker that runs by itself on the owner's phone.

Off until the owner turns it on, on this computer, with password and 2FA code. Then a locked copy of the data goes to
the owner's own private GitHub repository after every change and every scan, and the phone reads it there, also with
the computer switched off. The key of that lock exists only here and in the phone, which gets it from the QR code of
the pairing.

What the phone sends back is never added by itself: it waits until the owner says yes, a backup is made first, and
only what still fits goes in (services/phone_data.py).
"""

from __future__ import annotations

import base64
import functools
import hashlib
import io
import json
import logging
import os
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import qrcode
import qrcode.image.svg
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import utcnow
from app.models import ProviderSecret, ResearchCycle, User
from app.providers.data_repo import TOKEN_RE, DataRepo, DataRepoError
from app.services import app_settings, audit, backups, channels, jobs, notifications, phone_data

log = logging.getLogger("goldseeker.phone_link")

KEY = "phone_link"  # the row of the secret and of the state
INBOX = "phone_inbox"  # what waits for the owner's yes, locked like every saved key
PC = "pc"
DEVICE_RE = re.compile(r"^[0-9a-f]{16}$")
PUBLISH_AT_LEAST = timedelta(hours=6)
KEEP_RESULTS = 60
Factory = Callable[[str], DataRepo]

_busy = threading.Lock()  # one look at the repository at a time
_wrote: bool | None = None  # the owner changed something since the last copy; None: not known yet (the app just opened)


class LinkError(Exception):
    """Greek, safe to show."""


def default_factory(token: str) -> DataRepo:
    return DataRepo(get_settings().phone_data_repo, token)


def reset() -> None:
    global _wrote
    _wrote = None


def wrote() -> None:
    """Something was saved here: the phone should get it soon."""
    global _wrote
    _wrote = True


# ------------------------------------------------------------------ what is kept


def _secret(db: Session, key: str = KEY) -> dict[str, Any] | None:
    row = db.get(ProviderSecret, key)
    return json.loads(row.secret) if row else None


def _save_secret(db: Session, value: dict[str, Any] | None, key: str = KEY) -> None:
    row = db.get(ProviderSecret, key)
    if value is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(ProviderSecret(provider_key=key, secret=json.dumps(value)))
    else:
        row.secret = json.dumps(value)


def _state(db: Session) -> dict[str, Any]:
    return dict(app_settings.get_setting(db, KEY) or {})


def _note(db: Session, **changes: Any) -> None:
    app_settings.set_setting(db, KEY, {**_state(db), **changes})


def linked(db: Session) -> bool:
    return bool((_secret(db) or {}).get("key"))


def _key(s: dict[str, Any]) -> bytes:
    return base64.urlsafe_b64decode(s["key"])


def _device(st: dict[str, Any], device: str) -> dict[str, Any]:
    return (st.get("devices") or {}).get(device) or {"name": "iPhone", "handled": 0, "ids": {}, "results": []}


def _set_device(db: Session, device: str, **changes: Any) -> None:
    st = _state(db)
    _note(db, devices={**(st.get("devices") or {}), device: {**_device(st, device), **changes}})


def _waiting(db: Session) -> list[tuple[str, dict[str, Any], list[dict[str, Any]]]]:
    """(device, what it sent, its entries that were not answered yet)"""
    st = _state(db)
    out = []
    for device, box in (_secret(db, INBOX) or {}).items():
        done = _device(st, device)["handled"]
        left = [e for e in box["entries"] if e["n"] > done]
        if left:
            out.append((device, box, left))
    return out


def view(db: Session) -> dict[str, Any]:
    st, on = _state(db), linked(db)
    waiting = []
    for device, box, left in _waiting(db) if on else []:
        shown = [{"n": e["n"], "at": e["at"], "lines": phone_data.lines(e)} for e in left]
        waiting.append({"device": device, "name": box["name"], "upto": left[-1]["n"], "entries": [e for e in shown if e["lines"]],
                        "small": sum(not e["lines"] for e in shown)})
    return {
        "on": on, "repo": get_settings().phone_data_repo, "page": get_settings().phone_page, "page_qr": _page_qr(get_settings().phone_page),
        "sent_at": st.get("sent_at") if on else None,
        "size": st.get("size") if on else None, "error": st.get("error") if on else None,
        "devices": [{"id": i, "name": d["name"], "seen_at": d.get("seen_at"), "has": d.get("base")} for i, d in (st.get("devices") or {}).items()] if on else [],
        "waiting": waiting, "ask": sum(len(w["entries"]) for w in waiting),
        "results": sorted((r for d in (st.get("devices") or {}).values() for r in d["results"] if r["lines"]), key=lambda r: r["done_at"], reverse=True)[:12] if on else [],
    }


# ------------------------------------------------------------------ on and off


def pairing(s: dict[str, Any]) -> str:
    """Everything a new phone needs. Whoever photographs it can read the copy, so it is shown only right after the
    password and the 2FA code. Plain text on purpose: a camera app must not offer to open it anywhere."""
    return json.dumps({"goldseeker": 1, "repo": get_settings().phone_data_repo, "token": s["token"], "key": s["key"]}, separators=(",", ":"))


@functools.cache
def _page_qr(url: str) -> str:
    return _svg(url)


def _svg(text: str) -> str:
    buf = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, error_correction=qrcode.constants.ERROR_CORRECT_L, border=3).save(buf)
    return buf.getvalue().decode()


def turn_on(db: Session, user: User, token: str | None, factory: Factory = default_factory) -> str:
    """Password and 2FA are checked by the caller. Returns the QR code of the pairing. Already on: the same code again,
    for a second device or a phone that was wiped."""
    s = _secret(db)
    token = (token or "").strip() or (s or {}).get("token") or ""
    if not TOKEN_RE.match(token):
        raise LinkError("Αυτό δεν μοιάζει με κλειδί του GitHub. Πρέπει να ξεκινά με github_pat_ (fine-grained token).")
    new = {"token": token, "key": s["key"] if s else base64.urlsafe_b64encode(os.urandom(32)).decode()}
    api = factory(token)
    try:
        api.check()
        with _busy:
            _publish(db, api, new)  # proves that the key may write, and the phone finds the copy at once
    except DataRepoError as e:
        db.rollback()
        raise LinkError(str(e)) from e
    finally:
        api.close()
    _save_secret(db, new)
    audit.record(db, "phone.link_shown" if s else "phone.link_on", user_id=user.id)
    db.commit()
    return _svg(pairing(new))


def turn_off(db: Session, user: User, factory: Factory = default_factory) -> bool:
    """The phones erase what they hold the next time they look, and the copy is gone from GitHub. False when GitHub
    did not answer: the link is off here all the same, and the owner deletes the key there."""
    s = _secret(db)
    if s is None:
        return True
    told = True
    with _busy:
        api = factory(s["token"])
        try:
            heads = api.heads()
            api.write(PC, phone_data.lock(_key(s), PC, {"format": phone_data.FORMAT, "made_at": utcnow().isoformat(), "over": True}), PC in heads)
            for b in heads:
                if b.startswith("phone-"):
                    api.drop(b)
        except DataRepoError:
            log.warning("GitHub could not be told that the link is off")
            told = False
        finally:
            api.close()
        _save_secret(db, None)
        _save_secret(db, None, INBOX)
        app_settings.set_setting(db, KEY, {})
        audit.record(db, "phone.link_off", user_id=user.id)
        db.commit()
    return told


# ------------------------------------------------------------------ to the phone


def _print_of(db: Session) -> str:
    """A fingerprint of the owner's own rows, to see after a restart whether the phone missed something."""
    rows = phone_data.state(db.connection())
    plain = {t: [{c: v for c, v in r.items() if c not in phone_data.MOVING} for r in x.values()] for t, x in rows.items() if not phone_data.KINDS[t].quiet}
    plain["app_settings"] = [r for r in plain["app_settings"] if r["key"].startswith(phone_data.MINE_SETTINGS) and not r["key"].startswith(phone_data.QUIET_SETTINGS)]
    db.rollback()
    return hashlib.sha256(json.dumps(plain, default=str, sort_keys=True).encode()).hexdigest()


def _last_scan(db: Session) -> int:
    return db.scalar(select(func.max(ResearchCycle.id)).where(ResearchCycle.status.in_(("completed", "partial")))) or 0


def _publish(db: Session, api: DataRepo, s: dict[str, Any], now: datetime | None = None) -> None:
    global _wrote
    _wrote = False  # what is written while this runs counts for the next one
    now = now or utcnow()
    try:
        st, scan, mark = _state(db), _last_scan(db), _print_of(db)
        data = phone_data.pack(db)
        data["devices"] = {i: {"handled": d["handled"], "ids": d["ids"], "results": d["results"][-KEEP_RESULTS:]} for i, d in (st.get("devices") or {}).items()}
        blob = phone_data.lock(_key(s), PC, data)
        api.write(PC, blob, PC in api.heads())
    except BaseException:
        _wrote = True
        raise
    _note(db, sent_at=now.isoformat(), size=len(blob), scan=scan, mark=mark, error=None)
    db.commit()


def _due(db: Session, now: datetime) -> bool:
    global _wrote
    st = _state(db)
    if _wrote is None:
        _wrote = st.get("mark") != _print_of(db)
    sent = datetime.fromisoformat(st["sent_at"]) if st.get("sent_at") else None
    return bool(_wrote) or sent is None or not timedelta(0) <= now - sent < PUBLISH_AT_LEAST or st.get("scan") != _last_scan(db)


# ------------------------------------------------------------------ from the phone


def _fits(d: dict[str, Any], device: str) -> bool:
    try:
        ns = [e["n"] for e in d["entries"]]
        return (d["format"] == phone_data.FORMAT and d["device"] == device and isinstance(d["name"], str) and ns == sorted(set(ns))
                and all(type(n) is int and n > 0 for n in ns) and datetime.fromisoformat(d["at"]).tzinfo is not None
                and all(isinstance(e["changes"], list) and datetime.fromisoformat(e["at"]) and all(c["t"] in phone_data.KINDS for c in e["changes"]) for e in d["entries"]))
    except (KeyError, TypeError, ValueError):
        return False


def _collect(db: Session, api: DataRepo, s: dict[str, Any]) -> tuple[int, str | None]:
    """What the phones sent since the last look: how many entries are new and ask for an answer, and what went wrong."""
    st, box, fresh, wrong = _state(db), dict(_secret(db, INBOX) or {}), 0, None
    seen = dict(st.get("heads") or {})
    for branch, sha in api.heads().items():
        device = branch.removeprefix("phone-")
        if branch == device or not DEVICE_RE.match(device) or seen.get(branch) == sha:
            continue
        blob = api.read(sha)
        try:
            d = phone_data.unlock(_key(s), branch, blob or b"")
        except (phone_data.WrongKey, ValueError, OSError, EOFError):
            log.warning("A phone's file does not open with this link's key")
            seen[branch] = sha
            continue
        if not _fits(d, device):
            wrong = "Το κινητό έχει νεότερη έκδοση του GoldSeeker. Ενημέρωσε πρώτα τον υπολογιστή για να δεις τι γράφτηκε εκεί."
            continue
        had = {e["n"] for e in (box.get(device) or {"entries": []})["entries"]}
        old = _device(_state(db), device)
        ids = old["ids"]
        if (d.get("base") or "") > (old.get("answered_at") or ""):  # the phone knows the real numbers now, except in what it had already written
            text = json.dumps(d["entries"])
            ids = {k: v for k, v in ids.items() if f'"{k}"' in text}
        fresh += sum(e["n"] not in had and e["n"] > old["handled"] and bool(phone_data.lines(e)) for e in d["entries"])
        box[device] = {"name": d["name"][:40], "entries": d["entries"]}
        _set_device(db, device, name=d["name"][:40], seen_at=d["at"], base=d.get("base"), ids=ids)
        seen[branch] = sha
    _save_secret(db, box, INBOX)
    _note(db, heads=seen)
    db.commit()
    return fresh, wrong


def sync(db: Session, factory: Factory = default_factory, now: datetime | None = None, force: bool = False) -> int:
    """Look and, when something changed, send. Returns how many new entries wait for the owner."""
    s = _secret(db)
    if not s or not s.get("key"):
        return 0
    now = now or utcnow()
    with _busy:
        api = factory(s["token"])
        try:
            fresh, wrong = _collect(db, api, s)
            if force or _due(db, now):
                _publish(db, api, s, now)
            if _state(db).get("error") != wrong:
                _note(db, error=wrong)
                db.commit()
            return fresh
        except DataRepoError as e:
            db.rollback()
            _note(db, error=str(e))
            db.commit()
            raise
        finally:
            api.close()


def tick(db: Session, now: datetime | None = None, notify_with: channels.ChannelFactory = channels.default_factory,
         factory: Factory = default_factory) -> object:
    now = now or utcnow()
    if not linked(db):
        return jobs.SKIPPED
    fresh = sync(db, factory, now)
    if fresh:
        for user in db.scalars(select(User).where(User.role == "owner")):
            notifications.notify(
                db, user, "system", f"phone:{now.isoformat()}", "Έγραψες κάτι στο κινητό: να το προσθέσω;",
                "Δες τι είναι και πάτα ναι ή όχι. Πριν μπει οτιδήποτε, κρατάω αντίγραφο ασφαλείας.",
                link="/devices#phone", factory=notify_with, now=now,
            )
    return fresh


# ------------------------------------------------------------------ the owner's answer


def answer(db: Session, user: User, device: str, upto: int, yes: bool) -> dict[str, Any]:
    """Yes: a backup, then each entry by itself, so that one that no longer fits does not hold the others.
    No: they are forgotten, on the phone too."""
    todo = next((left for d, _, left in _waiting(db) if d == device), [])
    todo = [e for e in todo if e["n"] <= upto]
    if not todo:
        raise LinkError("Δεν περιμένει κάτι από αυτή τη συσκευή. Ανανέωσε τη σελίδα.")
    if yes:
        try:
            backups.create(db, "phone")
        except backups.BackupError as e:
            raise LinkError(f"Δεν πρόσθεσα τίποτα, γιατί δεν έγινε το αντίγραφο ασφαλείας: {e}") from e
    added, left_out = 0, []
    for e in todo:
        why = None if yes else "Δεν το ήθελες στον υπολογιστή."
        known = dict(_device(_state(db), device)["ids"])
        if yes:
            try:
                phone_data.put_in(db, user, e, known)
            except phone_data.DoesNotFit as x:
                db.rollback()
                why = str(x)
            except Exception:
                db.rollback()
                raise
        said = phone_data.lines(e)
        d = _device(_state(db), device)
        result = {"n": e["n"], "at": e["at"], "done_at": utcnow().isoformat(), "ok": why is None, "why": why, "lines": said}
        # In the same step as the rows themselves: whatever happens next, nothing goes in twice.
        _set_device(db, device, handled=e["n"], ids=known if why is None else d["ids"], results=[*d["results"], result][-KEEP_RESULTS:], answered_at=result["done_at"])
        audit.record(db, "phone.entry_added" if why is None else "phone.entry_left_out", user_id=user.id)
        db.commit()
        if why is None:
            added += bool(said)  # a message that was read is not something the owner added
        elif said:
            left_out.append({"lines": said, "why": why})
    db.expire_all()
    wrote()
    return {"added": added, "left_out": left_out if yes else []}
