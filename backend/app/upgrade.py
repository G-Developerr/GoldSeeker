"""Bring the desktop app's database to this version's layout without risking what is in it.

A new version of the app may change the layout of the database. Before that happens a copy of the file goes to
`before-update` in the data folder (as it is on the disk: the financial data in it stays encrypted). If the
change fails, the copy goes back and the owner is told; the previous version then still opens. A database
written by a newer version is left alone.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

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


def upgrade(db_file: Path, cfg: Config) -> None:
    from alembic import command
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    at = _revision(db_file)
    if at == script.get_current_head():
        return
    if at is None:  # first start
        command.upgrade(cfg, "head")
        return
    if at not in {r.revision for r in script.walk_revisions()}:
        raise StartError(
            "Τα δεδομένα σου είναι από νεότερη έκδοση του GoldSeeker από αυτήν που άνοιξες. "
            "Εγκατέστησε ξανά τη νεότερη. Δεν άλλαξε τίποτα στα δεδομένα σου."
        )
    kept = _keep_copy(db_file, at)
    log.info("Database %s is being brought up to date; the copy is %s", at, kept.name)
    try:
        command.upgrade(cfg, "head")
    except Exception as e:
        log.exception("The database could not be brought up to date")
        try:
            _copy(kept, db_file)
        except (OSError, sqlite3.Error) as again:
            raise StartError(
                "Η αναβάθμιση της βάσης σταμάτησε στη μέση. Τα δεδομένα σου είναι ολόκληρα στο αρχείο:\n"
                f"{kept}\nΜην το σβήσεις."
            ) from again
        kept.unlink(missing_ok=True)  # it is the database again
        raise StartError(
            "Η αναβάθμιση της βάσης δεν πέτυχε και την έβαλα όπως ήταν: δεν χάθηκε τίποτα. "
            "Μέχρι να διορθωθεί, εγκατέστησε ξανά την προηγούμενη έκδοση."
        ) from e
    for old in copies(db_file.parent)[KEEP:]:
        old.unlink(missing_ok=True)
