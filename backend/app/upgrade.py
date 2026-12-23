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
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.db import sqlite_url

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
        part.replace(done)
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
        beside = db_file.with_name(db_file.name + end)
        if beside.exists():
            beside.unlink()


def _drop(file: Path) -> None:
    for end in ("", "-wal", "-shm", "-journal"):
        with contextlib.suppress(OSError):
            file.with_name(file.name + end).unlink(missing_ok=True)


def _take_place(new: Path, db_file: Path) -> None:
    _alone(new)
    if db_file.exists():
        _alone(db_file)
    for wait in (0.2, 0.5, 1, 2, 4):  # Windows: an antivirus may still be reading the new file
        try:
            new.replace(db_file)
            return
        except PermissionError:
            time.sleep(wait)
    new.replace(db_file)


def upgrade(db_file: Path, cfg: Config) -> None:
    from alembic import command
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    at = _revision(db_file)
    if at == script.get_current_head():
        return
    if at is not None and at not in {r.revision for r in script.walk_revisions()}:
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
            db_file.replace(db_file.with_name(db_file.name + ".unfinished"))
        _take_place(work, db_file)
    except Exception as e:
        log.exception("The database could not be brought up to date")
        _drop(work)
        if kept is None:
            raise
        kept.unlink(missing_ok=True)  # the database itself was not touched
        raise StartError(
            "Η αναβάθμιση της βάσης δεν πέτυχε και την άφησα όπως ήταν: δεν χάθηκε τίποτα. "
            "Μέχρι να διορθωθεί, εγκατέστησε ξανά την προηγούμενη έκδοση."
        ) from e
    for old in copies(db_file.parent)[KEEP:]:
        old.unlink(missing_ok=True)
