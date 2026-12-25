# ruff: noqa: E501  (Greek messages)
"""«Ενημέρωση»: the app finds a newer version of itself, and puts it in when the owner presses the button.

- It looks every ten minutes at one place, the owner's own repository of finished installers. Nothing about the owner
  or this computer is sent.
- Nothing is downloaded or changed by itself: only the owner starts it, and only from this computer.
- What came is compared with the announced size and SHA-256, once more just before it runs. Only a newer version is
  accepted, so an old one with a known fault cannot be put back this way.
- Only the parts that change are downloaded, a few MB, and the app stays open: they are tried beside the running
  version, the engine changes over, and the page loads again (app/parts.py). A version that does not open gives its
  place back to the one before it. A change of the database keeps a copy first (app/upgrade.py).
- Only when the program underneath changes too (Python, a library) the full installer is needed. It closes the app,
  replaces it and opens it again (`/REOPEN=1` in desktop/installer.iss). The data stay where they are.
- While that repository is private, a read-only key of the owner is needed. It is stored encrypted, never shown.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import background, parts
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.files import take_place
from app.models import ProviderSecret, User
from app.providers.updates_repo import Latest, NeedsKey, Package, UpdatesError, UpdatesRepo
from app.services import app_settings, audit, channels, jobs, notifications

log = logging.getLogger("goldseeker.updates")

KEY = "app_updates"  # the row of the secret and of the state
TOKEN_RE = re.compile(r"^github_pat_[A-Za-z0-9_]{20,250}$")
CHECK_EVERY = timedelta(minutes=10)
RETRY = timedelta(minutes=5)
FOLDER = "updates"
TESTED_WITHIN = timedelta(hours=12)  # a version that is still not out by then is no longer promised
LET_THE_PAGE_KNOW_S = 2.5  # it asks every second

RepoFactory = Callable[[str | None], UpdatesRepo]
Opener = Callable[[Path, Path], int]


class UpdateRefused(Exception):
    """Greek, safe to show."""


def default_repo(token: str | None) -> UpdatesRepo:
    return UpdatesRepo(get_settings().updates_repo, token)


def running() -> str:
    from app.api.system import APP_VERSION

    return APP_VERSION


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def newer(version: str, than: str) -> bool:
    try:
        return _number(version) > _number(than)
    except ValueError:
        return False


# ---------------------------------------------------------------- the key


def token(db: Session) -> str | None:
    row = db.get(ProviderSecret, KEY)
    return row.secret if row else None


def save_token(db: Session, user: User, raw: str, factory: RepoFactory = default_repo) -> None:
    raw = raw.strip()
    if not TOKEN_RE.match(raw):
        raise UpdateRefused("Αυτό δεν μοιάζει με κλειδί του GitHub. Πρέπει να ξεκινά με github_pat_ (fine-grained token).")
    api = factory(raw)
    try:
        found = api.latest()
    except UpdatesError as e:
        raise UpdateRefused(str(e)) from e
    finally:
        api.close()
    row = db.get(ProviderSecret, KEY)
    if row is None:
        db.add(ProviderSecret(provider_key=KEY, secret=raw))
    else:
        row.secret = raw
    _keep(db, found, utcnow())
    audit.record(db, "updates.key_saved", user_id=user.id)
    db.commit()


def delete_token(db: Session, user: User) -> None:
    row = db.get(ProviderSecret, KEY)
    if row is not None:
        db.delete(row)
        audit.record(db, "updates.key_deleted", user_id=user.id)
        db.commit()


# ---------------------------------------------------------------- is there a newer one


def _state(db: Session) -> dict[str, Any]:
    return dict(app_settings.get_setting(db, KEY) or {})


def _keep(db: Session, found: Latest, now: datetime) -> None:
    app_settings.set_setting(db, KEY, {"latest": json.loads(json.dumps(asdict(found))),
                                       "at": now.isoformat(), "error": None, "needs_key": False})


def look(db: Session, factory: RepoFactory = default_repo, now: datetime | None = None) -> bool:
    """Ask now. False when there was no answer: the reason is kept for the screen."""
    now = now or utcnow()
    api = factory(token(db))
    try:
        _keep(db, api.latest(), now)
        ok = True
    except UpdatesError as e:
        app_settings.set_setting(db, KEY, {**_state(db), "error": str(e), "needs_key": isinstance(e, NeedsKey)})
        ok = False
    finally:
        api.close()
    db.commit()
    return ok


def found_newer(db: Session) -> Package | None:
    """What this computer would download. The parts that were made for exactly this program come first: they go in
    while the app stays open, on every system."""
    latest = Latest.kept(_state(db).get("latest"))
    if latest is None:
        return None
    inside = latest.parts
    if (inside and background.current is not None and inside.base == parts.program().get("base")
            and newer(inside.version, running())):
        return inside
    return latest.setup if newer(latest.setup.version, running()) else None


def coming(db: Session, now: datetime | None = None) -> str | None:
    """A version that is being tested and is not out yet, so that nobody wonders where it is."""
    latest = Latest.kept(_state(db).get("latest"))
    if latest is None or latest.coming is None:
        return None
    out = [running(), latest.setup.version, *([latest.parts.version] if latest.parts else [])]
    fresh = timedelta(0) <= (now or utcnow()) - datetime.fromisoformat(latest.coming.since) + timedelta(hours=1) <= TESTED_WITHIN
    return latest.coming.version if fresh and all(newer(latest.coming.version, v) for v in out) else None


_next_look: datetime | None = None


def tick(
    db: Session, now: datetime | None = None, notify_with: channels.ChannelFactory = channels.default_factory,
    factory: RepoFactory = default_repo,
) -> object:
    """Every ten minutes, in the desktop app only. A new version is said once."""
    global _next_look
    now = now or utcnow()
    if background.current is None or (_next_look and now < _next_look <= now + CHECK_EVERY):
        return jobs.SKIPPED
    ok = look(db, factory, now)
    _next_look = now + (CHECK_EVERY if ok else RETRY)
    new = found_newer(db)
    if ok and new and new.version != _refused():
        for user in db.scalars(select(User).where(User.role == "owner")):
            notifications.notify(
                db, user, "system", f"new_version:{new.version}", f"Υπάρχει νέα έκδοση του GoldSeeker: {new.version}",
                "Πάτα «Reload» πάνω δεξιά στην εφαρμογή, στον υπολογιστή. Τα δεδομένα σου μένουν όπως είναι.",
                link="/health#upgrade", window=timedelta(days=365), factory=notify_with, now=now,
            )
    return ok


# ---------------------------------------------------------------- putting it in


WORKING = ("downloading", "checking", "restarting", "opening")


class Work:
    """The one update that may be running, as the screen sees it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stage = "idle"  # idle, downloading, checking, restarting, opening, failed
        self.done = self.total = 0
        self.error: str | None = None

    def view(self) -> dict[str, Any]:
        return {"stage": self.stage, "done": self.done, "total": self.total, "error": self.error}

    def begin(self, total: int) -> bool:
        with self.lock:
            if self.stage in WORKING:
                return False
            self.stage, self.done, self.total, self.error = "downloading", 0, total, None
            return True

    def fail(self, why: str) -> None:
        self.stage, self.error = "failed", why


work = Work()


def _refused() -> str | None:
    return parts.refused(background.current.data_dir) if background.current is not None else None


def can_install() -> bool:
    """The full installer, only where it was used before: the plain folder, a Mac and Linux follow the guide."""
    return (sys.platform == "win32" and bool(getattr(sys, "frozen", False)) and background.current is not None
            and (Path(sys.executable).parent / "unins000.exe").is_file())


def _just_in(db: Session) -> dict[str, Any] | None:
    if background.current is None or not parts.just_in(background.current.data_dir, running()):
        return None
    latest = Latest.kept(_state(db).get("latest"))
    inside = latest.parts if latest else None
    return {"version": running(), "notes": list(inside.notes) if inside and inside.version == running() else []}


def view(db: Session) -> dict[str, Any]:
    st, new = _state(db), found_newer(db)
    error, gave_up = st.get("error"), None
    if new and new.version == _refused():
        error = (f"Η {new.version} δεν άνοιξε σωστά σε αυτόν τον υπολογιστή και γύρισα μόνο μου σε αυτήν που έχεις. "
                 "Δεν χάθηκε τίποτα. Θα σου πω μόλις βγει διορθωμένη.")
        new, gave_up = None, new.version
    here = new is not None and new.base is not None
    return {
        "current": running(), "supported": background.current is not None,
        "can_install": here or can_install() or (new is None and bool(parts.program())), "in_app": here,
        "new": {"version": new.version, "size": new.size, "notes": list(new.notes)} if new else None,
        "coming": coming(db), "refused": gave_up, "just_in": _just_in(db), "checked_at": st.get("at"), "error": error, "needs_key": bool(st.get("needs_key")),
        "has_key": token(db) is not None, "work": work.view(),
    }


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(api: UpdatesRepo, found: Package, folder: Path) -> Path:
    """The file on this disk, whole and exactly the announced one; otherwise nothing is left."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / found.file
    for old in folder.iterdir():  # only what this function writes
        if old != target and old.name.startswith(("GoldSeeker-Setup-", "GoldSeeker-App-")) and old.suffix in (".exe", ".zip", ".part"):
            with contextlib.suppress(OSError):
                old.unlink()
    if target.is_file() and target.stat().st_size == found.size and _sha256(target) == found.sha256:
        work.done = found.size
        return target
    part, digest, size = target.with_suffix(".part"), hashlib.sha256(), 0
    try:
        with part.open("wb") as f:
            for piece in api.download(found):
                size += len(piece)
                if size > found.size:
                    break
                f.write(piece)
                digest.update(piece)
                work.done = size
        if size != found.size or digest.hexdigest() != found.sha256:
            raise UpdatesError("Το αρχείο δεν κατέβηκε σωστά, και δεν το άνοιξα. Δοκίμασε ξανά.")
        take_place(part, target)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
    return target


def open_installer(setup: Path, data_dir: Path) -> int:
    """The new version starts from the installer, so it gets the surroundings this program was started with, not
    what it has set for itself since (the encryption key among them).

    Normally the installer closes this program, so this returns only when it stopped before that."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(  # noqa: S603 - the checked file; it outlives this process
        [str(setup), "/SILENT", "/NORESTART", "/REOPEN=1", f"/LOG={setup.parent / 'setup.log'}"],
        env={**background.BORN_WITH, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, cwd=data_dir, creationflags=flags, close_fds=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).wait()


def _run(key: str | None, found: Package, data_dir: Path, factory: RepoFactory,
         opener: Opener) -> None:
    try:
        api = factory(key)
        try:
            setup = fetch(api, found, data_dir / FOLDER)
        finally:
            api.close()
        if _sha256(setup) != found.sha256:  # an antivirus or somebody else touched it in between
            raise UpdatesError("Το αρχείο άλλαξε πριν ανοίξει, και δεν το άνοιξα. Δοκίμασε ξανά.")
        work.stage = "opening"
        code = opener(setup, data_dir)
        log.warning("The installer ended with code %s and this version still runs", code)
        work.fail("Η εγκατάσταση σταμάτησε και δεν άλλαξε τίποτα. Αν το antivirus σαρώνει ακόμα το αρχείο, περίμενε "
                  "να τελειώσει και πάτα ξανά Ενημέρωση.")
    except UpdatesError as e:
        work.fail(str(e))
    except OSError:
        log.warning("The update did not go in", exc_info=True)
        work.fail("Δεν άνοιξε το αρχείο της νέας έκδοσης. Ίσως το κρατάει το antivirus: περίμενε λίγο και δοκίμασε ξανά.")
    except Exception:
        log.exception("The update did not go in")
        work.fail("Κάτι πήγε στραβά και δεν άλλαξε τίποτα. Δοκίμασε ξανά.")


def _run_parts(key: str | None, found: Package, engine: background.Engine, factory: RepoFactory) -> None:
    """Nothing of the running version is touched until the new one has opened beside it."""
    data_dir = engine.data_dir
    try:
        api = factory(key)
        try:
            file = fetch(api, found, data_dir / FOLDER)
        finally:
            api.close()
        work.stage = "checking"
        parts.check(parts.unpack(file, data_dir, found.version), data_dir)
        parts.activate(data_dir, found.version, file, found.sha256)
        work.stage = "restarting"
        time.sleep(LET_THE_PAGE_KNOW_S)
        engine.restart()
    except (UpdatesError, parts.PartsError) as e:
        work.fail(str(e))
    except OSError:
        log.warning("The update did not go in", exc_info=True)
        work.fail("Δεν γράφτηκε η νέα έκδοση στον δίσκο. Έλεγξε ότι υπάρχει χώρος και δοκίμασε ξανά. Δεν άλλαξε τίποτα.")
    except Exception:
        log.exception("The update did not go in")
        work.fail("Κάτι πήγε στραβά και δεν άλλαξε τίποτα. Δοκίμασε ξανά.")


def install(db: Session, user: User, factory: RepoFactory = default_repo,
            opener: Opener = open_installer) -> threading.Thread:
    """Starts it and returns: the screen follows `view`. The thread is returned for the tests."""
    found = found_newer(db)
    here = found is not None and found.base is not None
    if background.current is None or not (here or can_install()):
        raise UpdateRefused("Σε αυτή την εγκατάσταση η νέα έκδοση μπαίνει με τον οδηγό, όχι με το κουμπί.")
    if found is None or found.version == _refused():
        raise UpdateRefused("Έχεις ήδη την πιο νέα έκδοση.")
    if not work.begin(found.size):
        raise UpdateRefused("Η ενημέρωση τρέχει ήδη.")
    audit.record(db, "updates.install", user_id=user.id, version=found.version)
    db.commit()
    if here:
        t = threading.Thread(target=_run_parts, args=(token(db), found, background.current, factory),
                             name="update", daemon=True)
    else:
        t = threading.Thread(target=_run, args=(token(db), found, background.current.data_dir, factory, opener),
                             name="update", daemon=True)
    t.start()
    return t
