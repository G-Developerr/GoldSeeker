# ruff: noqa: E501  (Greek messages)
"""The parts of the desktop app that change with every version: the code of GoldSeeker, the layout of the
database and the pages. They come from inside the app as one small file and open without an installer.

The program that runs them (Python and the libraries) stays the same. `base` says which program a version was made
for; for another one a full installer is needed. Which version opens is decided by desktop/launcher.py, which reads
`state.json`; this module writes it.

    <data>/app/<version>/     app, alembic, web, icons, and files.json with the size of every file
    <data>/app/<version>.zip  what it came from: a folder that lost a file is made again from it
    <data>/app/state.json     the version that opens, the one before it, and whether it has opened once
    <data>/app/restarting     while the engine changes versions: the window waits instead of closing
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from app import background
from app.core.files import take_place

log = logging.getLogger("goldseeker.parts")

FOLDER = "app"
STATE = "state.json"
MARK = "restarting"
TRIAL = "trial"
MARK_S = 300.0  # longer than this and the engine is not coming back
CHECK_S = 300.0
SAY_IT_S = 900.0
MOST_FILES, MOST_BYTES = 20_000, 300 * 1024 * 1024
TOP = {"app", "alembic", "web", "icons"}
VERSION = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}")


class PartsError(Exception):
    """Greek, safe to show. Nothing has changed."""


def program() -> dict[str, Any]:
    """What the installed program says about itself: {"base", "version"}. Empty in a source checkout."""
    inside = getattr(sys, "_MEIPASS", None)
    return _read(Path(inside) / "base.json") if inside else {}


def running_from() -> Path:
    """The folder that holds app, alembic, web and icons of the version that runs."""
    here = Path(__file__).resolve().parent.parent
    inside = getattr(sys, "_MEIPASS", None)
    if inside is None or (here / "files.json").is_file():
        return here
    return Path(inside)


def _read(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, value: dict[str, Any]) -> None:
    new = path.with_suffix(".new")
    new.write_text(json.dumps(value), encoding="utf-8")
    take_place(new, path)


def state(data_dir: Path) -> dict[str, Any]:
    return _read(data_dir / FOLDER / STATE)


def refused(data_dir: Path) -> str | None:
    """The version that did not open here and was given up."""
    found = state(data_dir).get("refused")
    return found if isinstance(found, str) else None


# ---------------------------------------------------------------- putting a version beside the others


def _names(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    files = [i for i in z.infolist() if not i.is_dir()]
    if len(files) > MOST_FILES or sum(i.file_size for i in files) > MOST_BYTES:
        raise PartsError("Το αρχείο της νέας έκδοσης δεν είναι αυτό που περίμενα. Δεν άλλαξε τίποτα.")
    for i in files:
        p = PurePosixPath(i.filename)
        if p.is_absolute() or ".." in p.parts or p.parts[0] not in TOP or re.search(r'[\\:<>"|?*\x00-\x1f]', i.filename):
            raise PartsError("Το αρχείο της νέας έκδοσης δεν είναι αυτό που περίμενα. Δεν άλλαξε τίποτα.")
    return files


def _when_free(do: Callable[[], object], patience_s: float = 60.0) -> None:
    """An antivirus reads what was just written, and until it has finished a folder cannot get its name."""
    deadline = time.monotonic() + patience_s
    while True:
        try:
            do()
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)


def unpack(file: Path, data_dir: Path, version: str) -> Path:
    """The folder of that version, complete. A half-finished one never gets its name."""
    if not VERSION.fullmatch(version):
        raise PartsError("Η νέα έκδοση δεν έχει σωστό αριθμό.")
    home = data_dir / FOLDER
    folder, work = home / version, home / f"{version}.part"
    for old in (work, folder):
        shutil.rmtree(old, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        sizes: dict[str, int] = {}
        with zipfile.ZipFile(file) as z:
            for i in _names(z):
                target = work / i.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, target.open("wb") as dst:  # reading it to the end checks its CRC
                    shutil.copyfileobj(src, dst)
                sizes[i.filename] = i.file_size
        if "app/desktop.py" not in sizes or "web/index.html" not in sizes:
            raise PartsError("Το αρχείο της νέας έκδοσης δεν είναι ολόκληρο. Δεν άλλαξε τίποτα.")
        (work / "files.json").write_text(json.dumps(sizes), encoding="utf-8")
        _when_free(lambda: work.replace(folder))
    except zipfile.BadZipFile as e:
        raise PartsError("Το αρχείο της νέας έκδοσης δεν διαβάζεται. Δεν άλλαξε τίποτα.") from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return folder


def check(folder: Path, data_dir: Path) -> None:
    """The new version opens once beside this one, on a copy of the database, and answers (`try_out` in its own
    app/desktop.py). Whatever is wrong with it shows here, while this one still works."""
    try:
        done = subprocess.run(  # noqa: S603 - this same program
            background.self_command("--check", str(folder)), cwd=data_dir, check=False, timeout=CHECK_S,
            env={**background.BORN_WITH, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        code: int | None = done.returncode
    except subprocess.TimeoutExpired:
        code = None
    finally:
        shutil.rmtree(data_dir / FOLDER / TRIAL, ignore_errors=True)
    if code != 0:
        log.warning("The new version in %s did not pass its check (%s)", folder.name, code)
        shutil.rmtree(folder, ignore_errors=True)
        raise PartsError("Δοκίμασα τη νέα έκδοση στην άκρη και δεν άνοιξε σωστά, γι' αυτό δεν την έβαλα. Συνεχίζεις κανονικά με αυτήν που έχεις.")


# ---------------------------------------------------------------- changing over


def activate(data_dir: Path, version: str, file: Path, sha256: str) -> None:
    """From the next start on, this version opens. Its file is kept too: the launcher repairs the folder from it."""
    _when_free(lambda: file.replace(data_dir / FOLDER / f"{version}.zip"))
    now = state(data_dir)
    ours = running_from()
    previous = ours.name if ours.parent == (data_dir / FOLDER).resolve() else None
    _write(data_dir / FOLDER / STATE, {
        "version": version, "base": program().get("base"), "confirmed": False, "tries": 0, "sha256": sha256,
        "previous": previous, "previous_sha256": now.get("sha256") if previous == now.get("version") else None,
        "refused": now.get("refused"), "since": time.time()})


def on_trial(data_dir: Path) -> bool:
    now = state(data_dir)
    return not now.get("confirmed", True) and now.get("version") == running_from().name


def confirm(data_dir: Path) -> None:
    """The engine of this version answers: it stays, and what is no longer needed goes."""
    if on_trial(data_dir):
        _write(data_dir / FOLDER / STATE, {**state(data_dir), "confirmed": True, "refused": None})
        log.info("Version %s has opened and stays", running_from().name)
    with contextlib.suppress(OSError):
        (data_dir / FOLDER / MARK).unlink(missing_ok=True)
    now = state(data_dir)
    keep = {now.get("version"), now.get("previous")}
    with contextlib.suppress(OSError):
        for old in (data_dir / FOLDER).iterdir():
            if old.name == TRIAL or (VERSION.match(old.name) and old.name.removesuffix(".zip") not in keep):
                if old.is_dir():
                    shutil.rmtree(old, ignore_errors=True)
                else:
                    old.unlink(missing_ok=True)


def mark_restart(data_dir: Path) -> None:
    (data_dir / FOLDER).mkdir(exist_ok=True)
    (data_dir / FOLDER / MARK).write_text(str(os.getpid()), encoding="ascii")


def restarting(data_dir: Path) -> float | None:
    """For how long the engine has been changing over; None when it is not."""
    try:
        for_s = time.time() - (data_dir / FOLDER / MARK).stat().st_mtime
    except OSError:
        return None
    # abs: the clock of the computer may have been set back meanwhile, and nobody waits for hours because of it
    return max(for_s, 0.0) if abs(for_s) < MARK_S else None


def just_in(data_dir: Path, version: str) -> bool:
    """This version went in from inside the app a moment ago: the page says so once."""
    now = state(data_dir)
    since = now.get("since")
    return (now.get("version") == version and bool(now.get("confirmed")) and not now.get("refused")
            and isinstance(since, int | float) and 0 <= time.time() - since < SAY_IT_S)


def undo_since(data_dir: Path) -> float | None:
    """A version that never opened may have changed the layout of the database: since when. Asked once."""
    now = state(data_dir)
    if not now.get("undo"):
        return None
    _write(data_dir / FOLDER / STATE, {**now, "undo": False})
    since = now.get("since")
    return float(since) if isinstance(since, int | float) else None
