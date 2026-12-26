# ruff: noqa: E501
"""The computer's side of the link with the GoldSeeker that runs by itself on the owner's phone.

Off until the owner turns it on, on this computer, with password and 2FA code. Then a locked copy of the data goes to
the owner's own private GitHub repository when something changed, and the phone reads it there, also with the computer
switched off. The key of that lock exists only here and in the phone, which gets it from the QR code of the pairing.

What the phone sends back is never added by itself: it waits until the owner says yes to exactly what they see, a backup
is made first, and only what still fits goes in (services/phone_data.py).

What is kept: the keys, what the phones sent and what was answered, in rows locked like every saved key. The open
settings hold only times, a size and an error.
"""

from __future__ import annotations

import base64
import contextlib
import functools
import hashlib
import io
import json
import logging
import os
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta
from typing import Any

import qrcode
import qrcode.image.svg
from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import DecryptionError
from app.core.db import session_factory, utcnow
from app.core.timeutil import athens_local
from app.models import BackupRun, ProviderSecret, ResearchCycle, User
from app.providers.data_repo import (
    SHA_RE,
    TOKEN_RE,
    DataRepo,
    DataRepoError,
    NoAnswer,
    NotThere,
    Refused,
    as_text,
)
from app.services import (
    app_settings,
    audit,
    backups,
    channels,
    jobs,
    notifications,
    phone_check,
    phone_data,
    phone_units,
    phone_words,
)

log = logging.getLogger("goldseeker.phone_link")

KEY = "phone_link"  # the row of the secret and of the state
INBOX = "phone_inbox"  # what was answered; `phone_inbox:<device>`: the entries of that phone that wait
OVER = "phone_over"  # links that were closed, until their phones can read it
PC = "pc"
DEVICE_RE = re.compile(r"^[0-9a-f]{16}$")
AT_LEAST = timedelta(hours=6)  # between two copies, with nothing new in them but prices
QUIET = timedelta(minutes=30)  # the same, for a message that was read or a talk with the assistant
KEEP_RESULTS, KEEP_BORN, KEEP_SAME, KEEP_STRANGE, KEEP_OVER = 60, 1000, 50, 20, 5
TELL_FOR = timedelta(days=60)
LONGEST_PAUSE, AFTER_NO = timedelta(minutes=30), timedelta(hours=1)
Factory = Callable[[str], DataRepo]

NEWER = "Το κινητό έχει νεότερη έκδοση του GoldSeeker. Ενημέρωσε πρώτα τον υπολογιστή για να δεις τι γράφτηκε εκεί."
BROKEN = "Αυτό που έστειλε το κινητό δεν διαβάζεται, και δεν μπήκε τίποτα. Άνοιξε το GoldSeeker στο κινητό και πάτα εκεί «Συγχρονισμός τώρα»."
FAULT = "Δεν μπήκε από σφάλμα της εφαρμογής. Αν το χρειάζεσαι, γράψ' το εδώ με το χέρι."
NOT_WANTED = "Δεν το ήθελες στον υπολογιστή."
WITH_THE_REST = "Σβήστηκε μαζί με τα υπόλοιπα οικονομικά σου στοιχεία."
TOGETHER = "Μια διόρθωση μπαίνει ολόκληρη ή καθόλου, γι' αυτό έμεινε ό,τι έχει ο υπολογιστής."
DAMAGED = "Τα στοιχεία της σύνδεσης δεν διαβάζονται πια σε αυτόν τον υπολογιστή, και το κινητό δεν ενημερώνεται. Άνοιξε τη σύνδεση ξανά και σκάναρε τον καινούργιο κωδικό στο κινητό."

# Always in this order, and before the locks of core/locks.py. `rows` is never held during a call to GitHub.
_busy = threading.Lock()  # one conversation with the repository at a time
rows = threading.RLock()  # what is kept here about the link: read, changed and written in one go
_running = threading.Lock()  # the job, in its own thread
_prints: dict[str, tuple[str, str]] = {}  # only spares work: see phone_data.prints


class LinkError(Exception):
    """Greek, safe to show."""


def default_factory(token: str) -> DataRepo:
    return DataRepo(get_settings().phone_data_repo, token)


# ------------------------------------------------------------------ what is kept


def _fresh(db: Session) -> None:
    """What other threads wrote until now."""
    db.rollback()
    db.expire_all()


def _secret(db: Session, key: str = KEY) -> Any:
    """What a row holds. None: there is no such row, or it does not open any more. Of the keys themselves {}: the link is there and
    cannot be used."""
    try:
        row = db.get(ProviderSecret, key)
        return json.loads(row.secret) if row else None
    except (DecryptionError, ValueError) as e:
        log.warning("What is kept about the phone does not open: %s", type(e).__name__)
        return {} if key == KEY else None


def _save(db: Session, value: Any, key: str = KEY) -> None:
    try:
        row = db.get(ProviderSecret, key)
    except (DecryptionError, ValueError):
        db.execute(delete(ProviderSecret).where(ProviderSecret.provider_key == key))
        row = None
    if value is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(ProviderSecret(provider_key=key, secret=json.dumps(value)))
    else:
        row.secret = json.dumps(value)
    db.flush()  # so that it is found when it is read again before the commit


def _state(db: Session) -> dict[str, Any]:
    return dict(app_settings.get_setting(db, KEY) or {})


def linked(db: Session) -> bool:
    return bool((_secret(db) or {}).get("key"))


def _on(db: Session, s: dict[str, Any]) -> bool:
    """Still this link: not closed, and not closed and opened again."""
    return (_secret(db) or {}).get("key") == s["key"]


def _note(db: Session, s: dict[str, Any], **changes: Any) -> None:
    with rows:
        _fresh(db)
        st = _state(db)
        if _on(db, s) and any(st.get(k) != v for k, v in changes.items()):
            app_settings.set_setting(db, KEY, {**st, **changes})
            db.commit()


def _key(s: dict[str, Any]) -> bytes:
    return base64.urlsafe_b64decode(s["key"])


def _box(db: Session) -> dict[str, Any]:
    """held: the files that GitHub has. devices: for each phone what was answered. strange: files that do not open. came: when a
    purchase or a sale of a phone was added here."""
    return {**_box_of_none(), **(_secret(db, INBOX) or {})}


def _device(box: dict[str, Any], device: str) -> dict[str, Any]:
    """handled: the last entry that was answered, `gone`: later ones that were answered before their turn, `answered`: those
    that the phone still has, `same` and `born`: see phone_data.put_in."""
    return box["devices"].setdefault(device, {"name": "iPhone", "handled": 0, "gone": [], "answered": [], "answered_at": None, "results": [], "same": {}, "born": []})


def _entries(db: Session, device: str, d: dict[str, Any]) -> list[dict[str, Any]]:
    return phone_data.complete([e for e in _secret(db, f"{INBOX}:{device}") or [] if e["n"] > d["handled"] and e["n"] not in d["gone"]])


def _at(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


# ------------------------------------------------------------------ what waits for the owner


def _since(db: Session, box: dict[str, Any]) -> phone_data.Since:
    """From when a trade is on this computer: later than when it was written, if another phone sent it or a backup brought it back.
    A copy from before that did not have it."""
    back = db.scalar(select(func.max(BackupRun.finished_at)).where(BackupRun.kind == "restore", BackupRun.status == "ok"))

    def since(t: phone_data.Trade) -> datetime:
        return max(x for x in (t.born, back, _at(box["came"].get(phone_data.short(t.who)))) if x)

    return since


def _shown(db: Session, user: User, box: dict[str, Any], d: dict[str, Any], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the owner is asked about, entry by entry. The page and the answer are made from this same list."""
    know, born, since, out = phone_words.Known(db, user), set(d["born"]), _since(db, box), []
    here = phone_data.trades_here(db, user)
    for e in entries:
        item: dict[str, Any] = {"n": e["n"], "at": e["at"], "lines": [phone_words.UNKNOWN], "unknown": True, "here": [], "maybe": []}
        out.append(item)
        if not phone_check.entry(e) or (lines := phone_words.lines(e, know)) == [phone_words.UNKNOWN]:
            continue
        try:
            for t, sure in phone_data.twins(e, here, born, since).values():
                item["here" if sure else "maybe"].append(phone_words.trade(t.row))
            know.learn(e)
        except (LookupError, TypeError, ValueError, ArithmeticError, AttributeError):
            log.exception("An entry of the phone cannot be shown")  # one that cannot be read must not hide the others
            item.update(here=[], maybe=[])
            continue
        gone = {phone_data.key(c["t"], c["id"]) for c in e["changes"] if c["new"] is None}
        here = [t for t in here if t.who not in gone]
        item.update(lines=lines, unknown=False)
    return out


def _seal(entries: list[dict[str, Any]], shown: list[dict[str, Any]]) -> str:
    """A yes counts for what was on the screen and for nothing else."""
    return hashlib.sha256(json.dumps([entries, shown], sort_keys=True).encode()).hexdigest()


def _loud(e: dict[str, Any]) -> bool:
    return not phone_check.entry(e) or any(not phone_data.is_quiet(c) for c in e["changes"])


def view(db: Session, user: User) -> dict[str, Any]:
    st, s = _state(db), get_settings()
    on, damaged = linked(db), _secret(db) == {}
    box = _box(db) if on else _box_of_none()
    waiting = []
    for device, d in box["devices"].items():
        if entries := _entries(db, device, d):
            shown = _shown(db, user, box, d, entries)
            waiting.append({"device": device, "name": d["name"], "upto": entries[-1]["n"], "seal": _seal(entries, shown),
                            "entries": [x for x in shown if x["lines"]], "small": phone_words.small(entries)})
    problems = [d["problem"] for d in box["devices"].values() if d.get("problem")]
    return {
        "on": on, "repo": s.phone_data_repo, "page": s.phone_page, "page_qr": _page_qr(s.phone_page),
        "sent_at": st.get("sent_at") if on else None, "size": st.get("size") if on else None,
        "error": (st.get("error") or next(iter(problems), None)) if on else DAMAGED if damaged else None, "refused": bool(on and st.get("refused")),
        "devices": [{"id": i, "name": d["name"], "seen_at": d.get("seen_at"), "has": d.get("base"), "version": d.get("app_version")} for i, d in box["devices"].items()],
        "waiting": waiting, "ask": sum(len(w["entries"]) for w in waiting),
        "results": sorted((r for d in box["devices"].values() for r in d["results"] if r["lines"]), key=lambda r: r["done_at"], reverse=True)[:12],
    }


def _box_of_none() -> dict[str, Any]:
    return {"held": {}, "devices": {}, "strange": {}, "came": {}}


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
    """Password and 2FA are checked by the caller. Returns the QR code of the pairing. Already on: the same lock, for a
    second device, a phone that was wiped, or a new key of GitHub in the place of one that ended."""
    with _turn():
        _fresh(db)
        s = _secret(db) or None  # keys that do not open any more: a new link
        token = (token or "").strip() or (s or {}).get("token") or ""
        if not TOKEN_RE.match(token):
            raise LinkError("Αυτό δεν μοιάζει με κλειδί του GitHub. Πρέπει να ξεκινά με github_pat_ (fine-grained token).")
        new = {"token": token, "key": s["key"] if s else base64.urlsafe_b64encode(os.urandom(32)).decode()}
        api = factory(token)
        try:
            # Before anything is kept: this proves that the key may write, and the phone finds the copy at once.
            done = _send(db, api, new, api.heads(), utcnow(), new=s is None)
        except DataRepoError as e:
            db.rollback()
            raise LinkError(str(e)) from e
        finally:
            api.close()
        with rows:
            _fresh(db)
            if on := done is not None and (s is None or _on(db, s)):
                if s is None:
                    _forget(db)
                _save(db, new)
                _sent(db, done)
                audit.record(db, "phone.link_shown" if s else "phone.link_on", user_id=user.id)
                db.commit()
        if not on:
            _tell_over(db, factory)
            raise LinkError("Η σύνδεση με το κινητό έκλεισε στο μεταξύ.")
        return _svg(pairing(new))


@contextlib.contextmanager
def _turn(wait: float = 90) -> Iterator[None]:
    """The conversation with GitHub, or a word that another one is under way."""
    if not _busy.acquire(timeout=wait):
        raise LinkError("Γίνεται ήδη ένας συγχρονισμός με το κινητό. Δοκίμασε ξανά σε ένα λεπτό.")
    try:
        yield
    finally:
        _busy.release()


def _forget(db: Session) -> None:
    db.execute(delete(ProviderSecret).where((ProviderSecret.provider_key == KEY) | ProviderSecret.provider_key.startswith(INBOX, autoescape=True)))
    db.expire_all()
    app_settings.set_setting(db, KEY, {})
    db.flush()


def turn_off(db: Session, user: User, factory: Factory = default_factory, wait: float = 15) -> bool:
    """Off here at once, whatever GitHub says. The phones erase what they hold the next time they look, and the copy is gone
    from GitHub. False when GitHub was not told: the job goes on trying, unless it does not take the key any more."""
    with rows:
        _fresh(db)
        s = _secret(db)
        if s is None:
            return True
        _forget(db)
        if s:
            _save(db, [*(_secret(db, OVER) or []), {**s, "since": utcnow().isoformat()}][-KEEP_OVER:], OVER)
        audit.record(db, "phone.link_off", user_id=user.id)
        db.commit()
    if not s:
        return True  # nobody can be told any more, and nothing goes on trying
    try:
        with _turn(wait):
            return s["key"] in _tell_over(db, factory)
    except LinkError:  # a look is under way, and tells it when it ends
        return False


def over_branch(key: bytes) -> str:
    """The branch that tells the phones of one link that it is closed. It stays there: `pc` belongs to the next link, and a
    lost phone may open months later."""
    return f"over-{hashlib.sha256(b'over' + key).hexdigest()[:16]}"


def _tell_over(db: Session, factory: Factory) -> set[str]:
    """The links that were closed and whose phones have not been told. Inside `_turn`. Returns the keys of those that were told."""
    _fresh(db)
    left, told = [], set()
    for s in _secret(db, OVER) or []:
        api, key, branch = factory(s["token"]), _key(s), over_branch(_key(s))
        try:
            heads = api.heads()
            for b in (branch, *([] if linked(db) else [PC])):  # the copy of a new link is not touched
                last = phone_data.lock(key, b, {"format": phone_data.FORMAT, "made_at": utcnow().isoformat(), "over": True})
                api.show(b, api.put(as_text(last)), b in heads)
            told.add(s["key"])
            for b in heads if not linked(db) else ():
                if b.startswith("phone-"):
                    api.drop(b)
        except Refused:
            log.warning("GitHub does not take the key of a closed link any more")
        except Exception as e:  # noqa: BLE001 - the link is off here all the same
            log.warning("GitHub could not be told that the link is off: %s", type(e).__name__)
            if utcnow() - datetime.fromisoformat(s["since"]) < TELL_FOR:
                left.append(s)
        finally:
            api.close()
    with rows:
        _fresh(db)
        _save(db, left or None, OVER)
        db.commit()
    return told


# ------------------------------------------------------------------ to the phone


def _last_answer(box: dict[str, Any]) -> str:
    return max((d["answered_at"] or "" for d in box["devices"].values()), default="")


def _last_scan(db: Session) -> int:
    return db.scalar(select(func.max(ResearchCycle.id)).where(ResearchCycle.status.in_(("completed", "partial")))) or 0


def _send(db: Session, api: DataRepo, s: dict[str, Any], heads: dict[str, str], now: datetime, new: bool = False) -> dict[str, Any] | None:
    """The copy as it is now. What did not change since the last one is not sent again. None: closed in the meantime."""
    api.check()  # the repository may have been made public since the last time
    key = _key(s)
    for again in (False, True):
        with rows:
            _fresh(db)
            if not new and not _on(db, s):
                return None
            box = _box(db) if not new else _box_of_none()
            held = {} if again else box["held"]
            marks, scan, data = phone_data.prints(db.connection(), _prints), _last_scan(db), phone_data.pack(db)
            papers = phone_data.papers(data)
            data["devices"] = {i: {k: d[k] for k in ("handled", "gone", "answered", "results")} for i, d in box["devices"].items()}
            data, pieces = phone_data.split(data)
            texts = {name: as_text(phone_data.seal(key, name, plain)) for name, plain in pieces.items() if name not in held}
            for sha, i in papers.items():
                if (name := f"paper-{sha}") not in held and (raw := phone_data.paper(db, i)) is not None:
                    texts[name] = as_text(phone_data.seal(key, name, raw))
            db.rollback()
        try:
            fresh = dict(zip(texts, api.keep(list(texts.values())), strict=True))
            files = {name: held.get(name) or [fresh[name], len(texts[name])] for name in (*pieces, *(f"paper-{sha}" for sha in papers)) if name in held or name in fresh}
            main = as_text(phone_data.lock(key, PC, {**data, "files": {name: sha for name, (sha, _) in files.items()}}))
            commit = api.put(main, sorted({sha for sha, _ in files.values()}))
            break
        except NotThere:
            if again:
                raise
    _fresh(db)
    if not new and not _on(db, s):
        return None
    api.show(PC, commit, PC in heads)
    size = len(main) + sum(size for _, size in files.values())
    return {"held": files, "note": {"sent_at": now.isoformat(), "size": size, "scan": scan, "marks": marks, "answered": _last_answer(box)}}


def _sent(db: Session, done: dict[str, Any]) -> None:
    _save(db, {**_box(db), "held": done["held"]}, INBOX)
    app_settings.set_setting(db, KEY, {**_state(db), **done["note"], "error": None, "refused": False, "pause": None, "tries": 0})


def _due(db: Session, now: datetime) -> bool:
    st, sent = _state(db), _at(_state(db).get("sent_at"))
    if sent is None or not timedelta(0) <= now - sent < AT_LEAST or st.get("scan") != _last_scan(db):
        return True
    if st.get("answered") != _last_answer(_box(db)):
        return True
    marks, was = phone_data.prints(db.connection(), _prints), st.get("marks") or {}
    return marks["asked"] != was.get("asked") or (marks["quiet"] != was.get("quiet") and now - sent >= QUIET)


# ------------------------------------------------------------------ from the phone


def _look(db: Session, api: DataRepo, s: dict[str, Any], now: datetime) -> tuple[int, dict[str, str]]:
    """What the phones sent since the last look: how many entries are new and ask for an answer."""
    from app.api.system import APP_VERSION

    heads, box, fresh = api.heads(), _box(db), 0
    for branch, sha in heads.items():
        device = branch.removeprefix("phone-")
        if branch == device or not DEVICE_RE.match(device) or box["strange"].get(device) == sha:
            continue
        d = box["devices"].get(device) or {}
        if d.get("head") == sha and not (d.get("problem") and d.get("read_by") != APP_VERSION) and _opens(db, f"{INBOX}:{device}"):
            continue
        db.rollback()  # nothing is held while the file comes
        raw = _opened(s, device, api.read(sha))
        papers = _papers(db, api, s, device, raw) if raw else {}
        fresh += _take(db, s, device, sha, raw, papers, now)
    return fresh, heads


def _opens(db: Session, key: str) -> bool:
    """False: what waits was damaged here, and the phone still has it."""
    return _secret(db, key) is not None or db.scalar(select(ProviderSecret.provider_key).where(ProviderSecret.provider_key == key)) is None


def _opened(s: dict[str, Any], device: str, blob: bytes | None) -> dict[str, Any] | None:
    try:
        return phone_data.unlock(_key(s), f"phone-{device}", blob or b"")
    except phone_data.WrongKey:
        return None


def _new_papers(entries: Any) -> Iterator[tuple[dict[str, Any], str]]:
    """The papers that these entries add: (the row, the print of its contents)."""
    for e in entries if isinstance(entries, list) else ():
        for c in e.get("changes") if isinstance(e, dict) and isinstance(e.get("changes"), list) else ():
            if isinstance(c, dict) and c.get("t") == "proof_documents" and c.get("old") is None and isinstance(c.get("new"), dict):
                data = c["new"].get("data")
                if isinstance(data, dict) and isinstance(data.get("sha256"), str):
                    yield c["new"], data["sha256"]


def _papers(db: Session, api: DataRepo, s: dict[str, Any], device: str, raw: dict[str, Any]) -> dict[str, str]:
    """The contents of the papers in a phone's file, which are files of their own: each one comes once."""
    have = {p: row["content"] for row, p in _new_papers(_secret(db, f"{INBOX}:{device}")) if row.get("content")}
    db.rollback()
    files = raw.get("files") if isinstance(raw.get("files"), dict) else {}
    for _, p in _new_papers(raw.get("entries")):
        sha = files.get(f"paper-{p}")
        if p not in have and isinstance(sha, str) and SHA_RE.match(sha):
            try:
                have[p] = as_text(phone_data.unseal(_key(s), f"paper-{p}", api.file(sha) or b""))
            except phone_data.WrongKey:
                log.warning("A paper of the phone does not open")
    return have


def _take(db: Session, s: dict[str, Any], device: str, sha: str, raw: dict[str, Any] | None, papers: dict[str, str], now: datetime) -> int:
    from app.api.system import APP_VERSION
    from app.services.updates import newer

    with rows:
        _fresh(db)
        if not _on(db, s):
            return 0
        box, fresh = _box(db), 0
        if raw is None:
            log.warning("A phone's file does not open with this link's key")
            box["strange"] = dict([*((k, v) for k, v in box["strange"].items() if k != device), (device, sha)][-KEEP_STRANGE:])
            _save(db, box, INBOX)
            db.commit()
            return 0
        for row, p in _new_papers(raw.get("entries")):
            row["content"] = row.get("content") or papers.get(p, "")
        d = _device(box, device)
        d.update(head=sha, read_by=APP_VERSION, problem=None)
        later = raw.get("format") != phone_data.FORMAT or newer(str(raw.get("app_version")), APP_VERSION)
        try:
            got = phone_check.file(raw, device)
            entries = phone_data.complete([e for e in got["entries"] if e["n"] > d["handled"] and e["n"] not in d["gone"]])
            if later and not all(phone_check.entry(e) for e in entries):
                raise phone_check.Unreadable
        except phone_check.Unreadable:
            d["problem"] = NEWER if later else BROKEN  # what was taken before stays as it was
        else:
            had = {e["n"]: phone_data._digest(e) for e in _entries(db, device, d)}
            fresh = sum(had.get(e["n"]) != phone_data._digest(e) and _loud(e) for e in entries)
            there = [[e["n"], e["at"]] for e in got["entries"]]
            base, answered = _at(got["base"]), _at(d["answered_at"])
            d.update(name=got["name"], seen_at=min(datetime.fromisoformat(got["at"]), now).isoformat(), base=got["base"], app_version=got["app_version"],
                     answered=[x for x in d["answered"] if x in there],
                     born=[] if base and answered and base > answered else d["born"])  # it knows them from the copy now
            _save(db, entries, f"{INBOX}:{device}")
        _save(db, box, INBOX)
        db.commit()
        return fresh


def sync(db: Session, factory: Factory = default_factory, now: datetime | None = None, force: bool = False) -> int:
    """Look and, when something changed, send. Returns how many new entries wait for the owner."""
    now = now or utcnow()
    with _turn():
        _fresh(db)
        s = _secret(db)
        if not s:
            return 0
        api = factory(s["token"])
        try:
            fresh, heads = _look(db, api, s, now)
            _fresh(db)
            done = _send(db, api, s, heads, now) if _on(db, s) and (force or _due(db, now)) else {}
            with rows:
                _fresh(db)
                if done and _on(db, s):
                    _sent(db, done)
                    db.commit()
            _note(db, s, error=None, refused=False, pause=None, tries=0)
            return fresh
        except DataRepoError as e:
            db.rollback()
            tries = (_state(db).get("tries") or 0) + 1
            pause = AFTER_NO if isinstance(e, Refused) else min(LONGEST_PAUSE, timedelta(minutes=2 ** min(tries, 6)))
            _note(db, s, error=str(e), refused=isinstance(e, Refused), pause=(now + pause).isoformat(), tries=tries)
            raise
        finally:
            api.close()
            _fresh(db)
            if not _on(db, s):
                _tell_over(db, factory)  # closed while this ran: what was sent meanwhile must not stay


def tick(db: Session, now: datetime | None = None, notify_with: channels.ChannelFactory = channels.default_factory,
         factory: Factory = default_factory) -> object:
    """Every minute. No internet is not a fault: the page says so, and the next look comes later each time."""
    now = now or utcnow()
    if _secret(db, OVER) and now.minute % 10 == 0:
        with contextlib.suppress(LinkError), _turn(1):
            _tell_over(db, factory)
    if not linked(db):
        return jobs.SKIPPED
    pause = _at(_state(db).get("pause"))
    if pause and timedelta(0) < pause - now <= AFTER_NO:
        return jobs.SKIPPED

    def tell(key: str, title: str, text: str, window: timedelta, severity: str = "info") -> None:
        for user in db.scalars(select(User).where(User.role == "owner")):
            notifications.notify(db, user, "system", key, title, text, severity=severity, link="/devices#phone", window=window, factory=notify_with, now=now)

    try:
        fresh = sync(db, factory, now)
    except (NoAnswer, LinkError):
        return jobs.SKIPPED
    except Refused as e:
        tell("phone:refused", "Το κινητό δεν ενημερώνεται πια", str(e), timedelta(days=7), "warning")
        return jobs.SKIPPED
    box = _box(db)
    if fresh:  # once until it is answered
        tell(f"phone:ask:{_last_answer(box)}", "Έγραψες κάτι στο κινητό: να το προσθέσω;",
             "Δες τι είναι και πάτα ναι ή όχι. Πριν μπει οτιδήποτε, κρατάω αντίγραφο ασφαλείας.", timedelta(hours=12))
    for text in {d["problem"] for d in box["devices"].values() if d.get("problem")}:
        tell("phone:problem", "Το κινητό έστειλε κάτι που δεν διαβάζεται εδώ", text, timedelta(days=7), "warning")
    return fresh


def tick_in_background(db: Session, now: datetime | None = None, notify_with: channels.ChannelFactory = channels.default_factory,
                       factory: Factory = default_factory) -> object:
    """In a thread of its own: a slow line to GitHub must not hold the stops, the reminders and the scans."""
    if not (linked(db) or _secret(db, OVER)) or not _running.acquire(blocking=False):
        return jobs.SKIPPED

    def work() -> None:
        try:
            with session_factory()() as own:
                jobs.run(own, "phone", tick, now, notify_with, factory, sensitive=True)
        finally:
            _running.release()

    threading.Thread(target=work, name="phone", daemon=True).start()
    return jobs.SKIPPED  # the thread writes down how it went


# ------------------------------------------------------------------ the owner's answer


def answer(db: Session, user: User, device: str, upto: int, yes: bool, seal: str, also: Iterable[int] = ()) -> dict[str, Any]:
    """Yes: a backup, then each entry by itself, so that one that no longer fits does not hold the others. The entries of one
    correction go in together (services/phone_units.py). `also`: entries with a trade that looks like one of this computer, and the
    owner says that it is another one. No: they are forgotten, on the phone too. `seal`: what the owner saw (`view`)."""
    also = set(also)
    with rows:
        _fresh(db)
        box = _box(db)
        d = box["devices"].get(device)
        entries = _entries(db, device, d) if d else []
        if not entries or d is None:
            raise LinkError("Δεν περιμένει κάτι από αυτή τη συσκευή.")
        shown = _shown(db, user, box, d, entries)
        if upto != entries[-1]["n"] or seal != _seal(entries, shown):
            raise LinkError("Άλλαξαν στο μεταξύ όσα ήρθαν από το κινητό. Δες τα ξανά και πάτα πάλι.")
        if yes:
            _same_time(entries)
            try:
                backups.create(db, "phone")
            except backups.BackupError as e:
                raise LinkError(f"Δεν πρόσθεσα τίποτα, γιατί δεν έγινε το αντίγραφο ασφαλείας: {e}") from e
        added, left_out, notes, stopped = 0, [], [], False
        of, left = {x["n"]: x for x in shown}, [e["n"] for e in entries]
        for unit in phone_units.units(entries, [not x["unknown"] for x in shown]):
            some, mine = [of[e["n"]] for e in unit], {e["n"] for e in unit}
            lines, left = [t for x in some for t in x["lines"]], [n for n in left if n not in mine]
            try:
                ok, said = _one(db, user, device, unit, some, left, yes, also)
            except OperationalError:  # another program holds the database: nothing is lost, the rest waits
                _fresh(db)
                stopped = True
                break
            if ok:
                added += sum(bool(x["lines"]) for x in some)  # a message that was read is not something the owner added
                notes += [said] if said else []
            elif lines:
                left_out.append({"lines": lines, "why": said})
        _fresh(db)
        if not stopped:
            with contextlib.suppress(OperationalError):  # what was answered is written down already: this only empties the drawer
                _save(db, _entries(db, device, _device(_box(db), device)) or None, f"{INBOX}:{device}")
                db.commit()
        _fresh(db)
    return {"added": added, "left_out": left_out if yes else [], "notes": notes, "stopped": stopped}


def _same_time(entries: list[dict[str, Any]]) -> None:
    """What was written later than now would be refused as impossible, and forgotten on the phone too, only because a clock is wrong."""
    now, last = utcnow(), max(datetime.fromisoformat(e["at"]) for e in entries)
    if last > now + phone_data.SLACK:
        raise LinkError(f"Δεν πρόσθεσα τίποτα ακόμα, γιατί τα ρολόγια δεν συμφωνούν: κάτι γράφτηκε στο κινητό στις {athens_local(last):%d/%m/%Y %H:%M} και στον υπολογιστή η ώρα είναι "
                        f"{athens_local(now):%d/%m/%Y %H:%M}. Διόρθωσε την ώρα και πάτα ξανά «Ναι». Δεν χάθηκε τίποτα.")


def _one(db: Session, user: User, device: str, unit: list[dict[str, Any]], shown: list[dict[str, Any]], left: list[int], yes: bool, also: set[int]) -> tuple[bool, str | None]:
    """(whether it went in, what to say about it). `left`: the entries that wait after these. The answer is written in the same step as
    the rows themselves: whatever happens next, nothing goes in twice."""
    why, same = NOT_WANTED, None
    if yes:
        try:
            if any(x["unknown"] for x in shown):
                raise phone_data.DoesNotFit(phone_data.UNREADABLE)
            box, e = _box(db), phone_units.compose(unit)
            d = _device(box, device)
            same = d["same"]
            with phone_data.lock_for(e):
                said = phone_data.put_in(db, user, e, same, set(d["born"]), also, _since(db, box))
                mine, now = sorted(phone_data.written(unit, same)), utcnow().isoformat()
                d["same"] = dict(list(same.items())[-KEEP_SAME:])
                d["born"] = [*d["born"], *mine][-KEEP_BORN:]
                box["came"] = dict([*((k, v) for k, v in box["came"].items() if k not in mine), *((k, now) for k in mine)][-KEEP_BORN:])
                _write_answer(db, user, box, device, unit, shown, left, None, said)
            return True, said
        except phone_data.DoesNotFit as no:
            why = str(no)
        except OperationalError:
            raise
        except Exception as fault:
            from app.services import improvements

            log.exception("An entry of the phone could not be added")
            why = FAULT
            _fresh(db)
            improvements.crashed(db, "Προσθήκη από το κινητό", fault)
        if len(unit) > 1:
            why = f"{why} {TOGETHER}"
        _fresh(db)
    box = _box(db)
    if same:  # a purchase that is here already: what comes next about it must find it
        _device(box, device)["same"] = dict(list(same.items())[-KEEP_SAME:])
    _write_answer(db, user, box, device, unit, shown, left, why, None)
    return False, why


def _write_answer(db: Session, user: User, box: dict[str, Any], device: str, unit: list[dict[str, Any]], shown: list[dict[str, Any]], left: list[int], why: str | None, said: str | None) -> None:
    d, now = _device(box, device), utcnow().isoformat()
    gone = {*d["gone"], *(e["n"] for e in unit)}
    d["handled"] = left[0] - 1 if left else max(d["handled"], *gone)  # what waits has its numbers in order
    d.update(gone=sorted(n for n in gone if n > d["handled"]), answered=[*d["answered"], *([e["n"], e["at"]] for e in unit)], answered_at=now,
             results=[*d["results"], *({"n": e["n"], "at": e["at"], "done_at": now, "ok": why is None, "why": why or (said if e is unit[-1] else None), "lines": x["lines"]}
                                       for e, x in zip(unit, shown, strict=True))][-KEEP_RESULTS:])
    _save(db, box, INBOX)
    audit.record(db, "phone.entry_added" if why is None else "phone.entry_left_out", user_id=user.id)
    db.commit()


def forget_finances(db: Session) -> None:
    """The owner deleted their financial data: neither what waits nor what was answered may keep them."""
    with rows:
        _fresh(db)
        if not linked(db):
            if _secret(db) == {}:  # a link that cannot be used any more: all that is left of it
                _forget(db)
                db.commit()
            return
        box, now = _box(db), utcnow().isoformat()
        for name in db.scalars(select(ProviderSecret.provider_key).where(ProviderSecret.provider_key.startswith(f"{INBOX}:", autoescape=True))).all():
            if not _opens(db, name):
                box["devices"].get(name.removeprefix(f"{INBOX}:"), {})["head"] = None  # it comes from the phone again
            elif name.removeprefix(f"{INBOX}:") not in box["devices"]:
                _save(db, None, name)
        for device, d in box["devices"].items():
            entries = _entries(db, device, d)
            out = [e for e in entries if any(isinstance(c, dict) and c.get("t") in ("financial_profile_versions", "monthly_actuals") for c in e["changes"])]
            d["results"] = [{"n": e["n"], "at": e["at"], "done_at": now, "ok": False, "why": WITH_THE_REST, "lines": ["Οικονομικά στοιχεία"]} for e in out]
            if out:
                d.update(gone=[*d["gone"], *(e["n"] for e in out)], answered=[*d["answered"], *([e["n"], e["at"]] for e in out)], answered_at=now)
            _save(db, [e for e in entries if e not in out] or None, f"{INBOX}:{device}")  # also without what was answered and is still in the drawer
        _save(db, box, INBOX)
        db.commit()
