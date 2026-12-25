"""Bring the desktop app's database to this version's layout without risking what is in it.

A new version of the app may change the layout of the database. Before that happens a copy of the file goes to
`before-update` in the data folder (as it is on the disk: the financial data in it stays encrypted). The
change itself is made on a second file, which takes the place of the database only when it is finished:
whatever stops it, an error or the computer going off, the database is as it was. A database written by a
newer version is left alone.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from app import parts
from app.core.db import sqlite_url
from app.core.files import remove, take_place

if TYPE_CHECKING:
    from alembic.config import Config

FOLDER = "before-update"
KEEP = 2

log = logging.getLogger("goldseeker.upgrade")


class StartError(RuntimeError):
    """Why the app cannot start, shown to the owner as it is (Greek)."""


def _revision(db_file: Path) -> str | None:
    """The layout the file has now, None for a new or empty one."""
    if not db_file.exists() or db_file.stat().st_size == 0:
        return None
    with contextlib.closing(sqlite3.connect(db_file, timeout=30)) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'alembic_version'").fetchone():
            return None
        row = con.execute("SELECT version_num FROM alembic_version").fetchone()
    return row[0] if row else None


def _copy(src: Path, dst: Path) -> None:
    """Every committed row, also those still in the write-ahead log, which a plain file copy would miss."""
    with (contextlib.closing(sqlite3.connect(src, timeout=30)) as a,
          contextlib.closing(sqlite3.connect(dst, timeout=30)) as b):
        a.backup(b)


def copies(data_dir: Path) -> list[Path]:
    """The kept copies, newest first."""
    return sorted((data_dir / FOLDER).glob("goldseeker-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)


def forget_copies(data_dir: Path) -> None:
    """The owner deleted financial data for good: the copies still hold it."""
    for p in copies(data_dir):
        p.unlink(missing_ok=True)


def _keep_copy(db_file: Path, revision: str) -> Path:
    folder = db_file.parent / FOLDER
    done = folder / f"goldseeker-{revision}-{datetime.now(UTC):%Y%m%d-%H%M%S}.db"
    part = done.with_suffix(".part")
    try:
        folder.mkdir(exist_ok=True)
        part.unlink(missing_ok=True)
        os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))  # the owner only
        _copy(db_file, part)
        take_place(part, done)
    except (OSError, sqlite3.Error) as e:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        raise StartError(
            "Η νέα έκδοση χρειάζεται να αλλάξει τη βάση, αλλά δεν μπόρεσα να κρατήσω πρώτα αντίγραφο. "
            "Έλεγξε ότι υπάρχει χώρος στον δίσκο και ξανάνοιξε την εφαρμογή. "
            "Δεν άλλαξε τίποτα στα δεδομένα σου."
        ) from e
    return done


def _alone(db_file: Path) -> None:
    """Puts everything into the file itself, so that nothing of it is left beside it."""
    with contextlib.closing(sqlite3.connect(db_file, timeout=30)) as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for end in ("-wal", "-shm"):
        remove(db_file.with_name(db_file.name + end))


def _drop(file: Path) -> None:
    for end in ("", "-wal", "-shm", "-journal"):
        with contextlib.suppress(OSError):
            file.with_name(file.name + end).unlink(missing_ok=True)


def _take_place(new: Path, db_file: Path) -> None:
    _alone(new)
    if db_file.exists():
        _alone(db_file)
    take_place(new, db_file)


def _take_back(db_file: Path, at: str, known: set[str]) -> bool:
    """A new version changed the layout and then never opened, so nothing was written with it: the copy
    that was kept just before that is the database again."""
    since = parts.undo_since(db_file.parent)
    kept = next((c for c in copies(db_file.parent) if since is not None and c.stat().st_mtime >= since - 2
                 and _revision(c) in known), None)
    if kept is None:
        return False
    log.warning("Going back to the database as it was before the version that did not open: %s", kept.name)
    work = db_file.with_name(db_file.name + ".updating")
    _drop(work)
    os.close(os.open(work, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    _copy(kept, work)
    aside = kept.with_name(f"goldseeker-unfinished-{at}.db")  # nothing is thrown away, only put aside
    _drop(aside)
    os.close(os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    _copy(db_file, aside)
    _take_place(work, db_file)
    return True


def upgrade(db_file: Path, cfg: Config) -> None:
    from alembic import command
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    at = _revision(db_file)
    if at == script.get_current_head():
        return
    known = {r.revision for r in script.walk_revisions()}
    if at is not None and at not in known and _take_back(db_file, at, known):
        return upgrade(db_file, cfg)
    if at is not None and at not in known:
        raise StartError(
            "Τα δεδομένα σου είναι από νεότερη έκδοση του GoldSeeker από αυτήν που άνοιξες. "
            "Εγκατέστησε ξανά τη νεότερη. Δεν άλλαξε τίποτα στα δεδομένα σου."
        )
    kept = _keep_copy(db_file, at) if at is not None else None
    if kept is not None:
        log.info("Database %s is being brought up to date; the copy is %s", at, kept.name)
    work = db_file.with_name(db_file.name + ".updating")
    _drop(work)  # of an update that was cut off
    try:
        os.close(os.open(work, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))  # the owner only
        if kept is not None:
            _copy(db_file, work)
        cfg.set_main_option("sqlalchemy.url", sqlite_url(work).replace("%", "%%"))
        command.upgrade(cfg, "head")
        if kept is None and db_file.exists() and db_file.stat().st_size:
            # A first start that was cut off halfway: nothing was ever saved in it.
            _alone(db_file)
            take_place(db_file, db_file.with_name(db_file.name + ".unfinished"))
        _take_place(work, db_file)
    except Exception as e:
        log.exception("The database could not be brought up to date")
        _drop(work)
        if kept is None:
            raise
        with contextlib.suppress(OSError):
            kept.unlink(missing_ok=True)  # the database itself was not touched
        raise StartError(
            "Η αναβάθμιση της βάσης δεν πέτυχε και την άφησα όπως ήταν: δεν χάθηκε τίποτα. "
            "Μέχρι να διορθωθεί, εγκατέστησε ξανά την προηγούμενη έκδοση."
        ) from e
    for old in copies(db_file.parent)[KEEP:]:
        with contextlib.suppress(OSError):  # the next update tries again
            old.unlink(missing_ok=True)
