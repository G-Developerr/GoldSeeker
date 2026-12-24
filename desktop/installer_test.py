"""Windows, CI only: install, update while GoldSeeker is running, uninstall.

Uses the real install and data folders of the current user, so it refuses to run outside CI.
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import winreg  # type: ignore[import-not-found,unused-ignore]
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = Path(os.environ["LOCALAPPDATA"])
APP = LOCAL / "Programs" / "GoldSeeker"
EXE = APP / "GoldSeeker.exe"
DATA = LOCAL / "GoldSeeker"
ENV = {**os.environ, "GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED": "false"}
UNINSTALL_LOG = Path(tempfile.gettempdir()) / "gs-uninstall.log"
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def answers(port: int = 8765) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=3) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def wait(what: str, condition: Callable[[], bool], timeout_s: float = 90) -> None:
    deadline = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < deadline, f"timed out: {what}"
        time.sleep(0.5)
    print("ok:", what, flush=True)


def startup_entry() -> str | None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"
        ) as key:
            return winreg.QueryValueEx(key, "GoldSeeker")[0]
    except FileNotFoundError:
        return None


def install(setup: Path) -> None:
    log = Path(tempfile.gettempdir()) / "gs-setup.log"
    done = subprocess.run([str(setup), *SILENT, f"/LOG={log}"], timeout=300, check=False)
    if done.returncode:
        print(log.read_text(encoding="utf-8", errors="replace")[-4000:])
    assert done.returncode == 0, f"setup exited with code {done.returncode}"


def quit_frees_the_program() -> None:
    """Right after `--quit` nothing may still use the program file: the installer replaces or deletes it."""
    for _ in range(3):
        subprocess.Popen([str(EXE), "--background"], env=ENV)
        wait("the engine answers", answers)
        subprocess.run([str(EXE), "--quit"], timeout=60, check=True)
        with EXE.open("r+b"):  # Windows refuses this while the program runs
            pass
    print("ok: --quit frees the program file", flush=True)


def stuck_version_is_replaced(setup: Path) -> None:
    """A running version that cannot be asked to close (no control.json) used to stop the update with
    "DeleteFile failed; code 5"."""
    engine = subprocess.Popen([str(EXE), "--background"], env=ENV)
    wait("the engine that will not listen answers", answers)
    wait("it can be asked to close", (DATA / "control.json").is_file)
    (DATA / "control.json").unlink()
    install(setup)
    assert engine.poll() is not None and not answers(), "the update left the stuck version running"
    print("ok: a version that does not close is replaced", flush=True)


def the_button_opens_it_again(setup: Path) -> None:
    """What «Ενημέρωση» does: the installer closes the engine, and the new version opens."""
    engine = subprocess.Popen([str(EXE), "--background"], env=ENV)
    wait("the engine before the update answers", answers)
    button = [str(setup), "/SILENT", "/NORESTART", "/REOPEN=1"]
    done = subprocess.run(button, env=ENV, timeout=300, check=False)
    assert done.returncode == 0 and engine.poll() is not None, done.returncode
    wait("the updated app opened by itself", answers)
    subprocess.run([str(EXE), "--quit"], timeout=60, check=True)


def control() -> dict[str, object]:
    try:
        found = json.loads((DATA / "control.json").read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def close_all() -> None:
    subprocess.run([str(EXE), "--quit"], timeout=90, check=True)
    assert not answers()


def a_stuck_engine_is_replaced() -> None:
    """An engine that has the port and answers nothing used to stop every later start with
    «Η θύρα 8765 χρησιμοποιείται από άλλο πρόγραμμα»."""
    engine = subprocess.Popen([str(EXE), "--background"], env=ENV)
    wait("the engine that will be stuck answers", lambda: answers() and control().get("pid") == engine.pid)
    ctypes.windll.ntdll.NtSuspendProcess(int(engine._handle))  # type: ignore[attr-defined]  # noqa: SLF001
    assert not answers()
    subprocess.Popen([str(EXE)], env=ENV)
    wait("the icon opens a new engine in the place of the stuck one", answers, 120)
    assert engine.poll() is not None
    wait("the new engine can be asked to close", lambda: control().get("pid") not in (None, engine.pid))
    close_all()


def another_program_keeps_its_port() -> None:
    with socket.create_server(("127.0.0.1", 8765), backlog=100):
        subprocess.Popen([str(EXE)], env=ENV)

        def on_another_port() -> bool:
            port = control().get("port")
            return isinstance(port, int) and port != 8765 and answers(port)

        wait("it opens on another port when a program has 8765", on_another_port, 120)
        subprocess.run([str(EXE), "--quit"], timeout=90, check=True)


def files_that_cannot_be_replaced(setup: Path) -> None:
    """Something keeps the old program file and it is not GoldSeeker (0.36.0 asked for a window to be closed that
    was not there). The new version goes beside it, and the next update cleans up."""
    beside = APP.with_name("GoldSeeker-2")
    kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel.CreateFileW.restype = ctypes.c_void_p
    held = kernel.CreateFileW(str(EXE), 0x80000000, 1, None, 3, 0, None)  # read it, and let nobody write
    assert held not in (None, ctypes.c_void_p(-1).value)
    try:
        install(setup)
        subprocess.Popen([str(beside / "GoldSeeker.exe")], env=ENV)
        wait("the new version opens from beside the old files", answers)
        wait("the new one starts with Windows", lambda: str(beside) in (startup_entry() or ""))
        subprocess.run([str(beside / "GoldSeeker.exe"), "--quit"], timeout=90, check=True)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(held))
    install(setup)
    assert beside.is_dir() and not APP.exists(), "the old files were left behind"
    subprocess.run([str(beside / "unins000.exe"), *SILENT], timeout=120, check=True)
    wait("the version beside it is removed", lambda: not (beside / "GoldSeeker.exe").exists(), 60)
    time.sleep(5)  # the uninstaller still removes its own entry
    print("ok: files that cannot be replaced do not stop an update", flush=True)
    install(setup)
    assert EXE.exists()


def main() -> int:
    if os.environ.get("CI") != "true":
        raise SystemExit("CI only: this installs and removes the real GoldSeeker")
    setup = next((ROOT / "dist").glob("GoldSeeker-Setup-*.exe"))
    try:
        install(setup)
        assert startup_entry() is None  # the app adds it, not the installer
        window = subprocess.Popen([str(EXE)], env=ENV)
        wait("the app answers", answers)
        wait("starts with Windows", lambda: startup_entry() is not None)
        entry = startup_entry() or ""
        assert str(EXE) in entry and entry.endswith("--background"), entry
        wait("the window has started", lambda: (DATA / "window").is_dir())

        install(setup)
        assert not answers(), "the update left the old engine running"
        wait("the open window closed for the update", lambda: window.poll() is not None, 20)

        quit_frees_the_program()
        stuck_version_is_replaced(setup)
        the_button_opens_it_again(setup)
        a_stuck_engine_is_replaced()
        another_program_keeps_its_port()
        files_that_cannot_be_replaced(setup)
        subprocess.Popen([str(EXE), "--background"], env=ENV)
        wait("the updated app answers", answers)
        subprocess.run([str(APP / "unins000.exe"), *SILENT, f"/LOG={UNINSTALL_LOG}"], timeout=120, check=True)
        try:
            wait("the program is removed", lambda: not EXE.exists(), 60)
        except AssertionError:
            print(UNINSTALL_LOG.read_text(encoding="utf-8", errors="replace")[-6000:])
            raise
        assert not answers() and startup_entry() is None
        assert (DATA / "goldseeker.db").is_file() and (DATA / "encryption.key").is_file()
        print("installer test passed; the owner's data was kept")
        return 0
    finally:
        log = DATA / "goldseeker.log"
        if log.is_file():
            print(log.read_text(encoding="utf-8", errors="replace")[-4000:])


if __name__ == "__main__":
    sys.exit(main())
