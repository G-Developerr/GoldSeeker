"""PyInstaller entry point: opens the newest GoldSeeker that is on this computer.

The program that the installer puts in place (Python and the libraries) rarely changes. What changes with every
version, the code of GoldSeeker and its pages, comes from inside the app as a folder `<data>/app/<version>`
(backend/app/parts.py writes it and `state.json`), and this file decides which one opens:

- only a version made for exactly this program (`base`), and newer than the one the program has inside it
- a new one is on trial until its engine has answered once; one that does not open is given up, and the version
  before it opens in its place

Keep it small and without surprises: only a full installer can change it. Raise SHELL when the app needs a newer one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import zipfile
from pathlib import Path
from typing import Any

SHELL = 1
BORN_WITH = dict(os.environ)  # before the app puts its key in it
VERSION = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}")
TRIES = 2  # the computer may go off in the middle of the first


def data_dir() -> Path:
    """The same folder as app/desktop.py."""
    if override := os.environ.get("GOLDSEEKER_DATA_DIR"):
        return Path(override).expanduser()
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "GoldSeeker"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "GoldSeeker"
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "goldseeker"


def read(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def write(path: Path, value: dict[str, Any]) -> None:
    new = path.with_suffix(".new")
    new.write_text(json.dumps(value), encoding="utf-8")
    for again in range(20):
        try:
            new.replace(path)
            return
        except PermissionError:  # an antivirus reads it
            if again == 19:
                raise
            time.sleep(0.25)


def number(version: object) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split(".")) if isinstance(version, str) and VERSION.fullmatch(version) else ()


def whole(folder: Path) -> bool:
    """Every file is there with its size: a disk that lost power or a tidy-up program may have left half of it."""
    files = read(folder / "files.json")
    try:
        return bool(files) and all((folder / name).stat().st_size == size for name, size in files.items())
    except (OSError, TypeError):
        return False


def repair(home: Path, version: str, sha256: object) -> bool:
    """The folder again, from the file it came from."""
    kept, folder = home / f"{version}.zip", home / version
    try:
        if hashlib.sha256(kept.read_bytes()).hexdigest() != sha256:
            return False
        shutil.rmtree(folder, ignore_errors=True)
        with zipfile.ZipFile(kept) as z:  # its names were checked when it came
            z.extractall(folder)
            sizes = {i.filename: i.file_size for i in z.infolist() if not i.is_dir()}
        (folder / "files.json").write_text(json.dumps(sizes), encoding="utf-8")
    except (OSError, zipfile.BadZipFile):
        return False
    return whole(folder)


def give_up(home: Path, state: dict[str, Any]) -> dict[str, Any]:
    """The version before it takes its place (None: the one inside the program)."""
    state = {"version": state.get("previous"), "base": state.get("base"), "confirmed": True, "previous": None,
             "sha256": state.get("previous_sha256"),
             "refused": state.get("version"), "since": state.get("since"), "undo": not state.get("confirmed")}
    write(home / "state.json", state)
    return state


def choose(home: Path, inside: dict[str, Any], engine: bool) -> Path | None:
    state = read(home / "state.json")
    while number(state.get("version")) > number(inside.get("version")) and state.get("base") == inside.get("base"):
        folder = home / str(state["version"])
        tries = state.get("tries", 0)
        ready = whole(folder) or repair(home, folder.name, state.get("sha256"))
        if ready and (state.get("confirmed") or tries < TRIES):
            if engine and not state.get("confirmed"):
                write(home / "state.json", {**state, "tries": tries + 1})
            return folder
        state = give_up(home, state)
    return None


def start_again(args: list[str]) -> None:
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    subprocess.Popen(
        [sys.executable, *args], env={**BORN_WITH, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, creationflags=flags,
        close_fds=True, start_new_session=sys.platform != "win32",
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run() -> int:
    args, home = sys.argv[1:], data_dir() / "app"
    engine, checking = "--background" in args, args[:1] == ["--check"]
    parts: Path | None = None
    if getattr(sys, "frozen", False):
        inside = read(Path(getattr(sys, "_MEIPASS", "")) / "base.json")
        try:
            parts = Path(args[1]) if checking else choose(home, inside, engine)
        except OSError:  # the state cannot be written now: the version inside the program always opens
            parts = None
    if parts is None:
        from app.desktop import main

        return main()

    sys.path.insert(0, str(parts))
    sys.dont_write_bytecode = False  # compiled once, not at every start
    started = False
    try:
        from app.desktop import main

        started = True
        code = main()
    except Exception:
        if checking:
            raise
        code = 1
        with (home / "launcher.log").open("a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {parts.name}\n{traceback.format_exc()}\n")
    state = read(home / "state.json")
    failed = code != 0 and engine and not state.get("confirmed")
    if not checking and state.get("version") == parts.name and (failed or not started):
        give_up(home, state)
        start_again(args)
        os._exit(0)  # nothing of the failed version may keep the database or the port
    return code


if __name__ == "__main__":
    raise SystemExit(run())
