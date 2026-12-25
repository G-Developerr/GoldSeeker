"""Desktop app: the part that keeps working while the window is closed.

GoldSeeker runs as two processes of the same program:

- the engine (`--background`): server, research every 3 hours, alerts, paper stops, reports,
  backups. Starts with the computer unless the owner turns it off. On Windows it has an icon next
  to the clock; on macOS and Linux it is seen, and stopped, from the dashboard (System Health).
- the window: only a screen onto the engine. Closing it stops nothing.

`--quit` stops the engine (the installer calls it before replacing files). The engine writes a
random token to `control.json` in the data folder; only a program that can read that folder
(the same user of this computer) can stop it this way. The dashboard's own button needs the owner's login.

A computer that is off or asleep runs nothing: the engine catches up when it wakes.
"""

from __future__ import annotations

import contextlib
import hmac
import html
import json
import logging
import os
import plistlib
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from app.core.files import patiently, take_place

log = logging.getLogger("goldseeker.background")

HOST = "127.0.0.1"
CONTROL_FILE = "control.json"
CONFIG_FILE = "desktop.json"
ENGINE_LOCK = "engine.lock"
WINDOW_LOCK = "window.lock"
WINDOW_PID = "window.pid"
CONTROL_HEADER = "x-goldseeker-control"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
BORN_WITH = dict(os.environ)  # before app/desktop.py adds its own settings
DEFAULTS = {"background": True, "autostart": True, "told": False}
TOLD_NO_ICON = ("Δουλεύω και με κλειστό παράθυρο. Για να με κλείσεις εντελώς: "
                "Υγεία Συστήματος, μέσα στην εφαρμογή.")
TOLD = "Δουλεύω και με κλειστό παράθυρο. Για να με κλείσεις εντελώς: δεξί κλικ σε αυτό το εικονίδιο."


def supported() -> bool:
    """The built app everywhere, and always on Windows; GOLDSEEKER_BACKGROUND=1 for a source checkout."""
    return (sys.platform == "win32" or bool(getattr(sys, "frozen", False))
            or os.environ.get("GOLDSEEKER_BACKGROUND") == "1")


def system_name() -> str:
    return {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")


def self_command(*args: str) -> list[str]:
    base = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "app.desktop"]
    return [*base, *args]


# --- the owner's choices ---------------------------------------------------------------------


def read_config(data_dir: Path) -> dict[str, bool]:
    stored: Any = None
    with contextlib.suppress(OSError, ValueError):
        stored = json.loads((data_dir / CONFIG_FILE).read_text(encoding="utf-8"))
    if not isinstance(stored, dict):
        stored = {}
    return {k: stored[k] if isinstance(stored.get(k), bool) else d for k, d in DEFAULTS.items()}


def _write_json(path: Path, value: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f)
    take_place(tmp, path)


def write_config(data_dir: Path, **changes: bool) -> dict[str, bool]:
    config = {**read_config(data_dir), **changes}
    _write_json(data_dir / CONFIG_FILE, config)
    return config


# --- one engine, one window --------------------------------------------------------------------


class FileLock:
    """Held by a running process; the system releases it even after a crash."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file: IO[bytes] | None = None

    def acquire(self) -> bool:
        f = patiently(lambda: self.path.open("a+b"))
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._file = f
        return True

    @property
    def held(self) -> bool:
        return self._file is not None

    def release(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


def lock_is_free(path: Path) -> bool:
    lock = FileLock(path)
    if not lock.acquire():
        return False
    lock.release()
    return True


def _wait(condition: Callable[[], bool], timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.3)
    return True


def _nothing_to_wait_for() -> bool:
    return True


def watch_exit(pid: object) -> Callable[[], bool]:
    """A check for "that process is gone". The lock is free a moment before the process ends, and until
    then Windows keeps its program file in use, so an uninstall would leave it behind."""
    if not isinstance(pid, int) or pid <= 0:
        return _nothing_to_wait_for
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE: only to wait for it
        return (lambda: kernel.WaitForSingleObject(handle, 0) == 0) if handle else _nothing_to_wait_for
    if hasattr(os, "pidfd_open"):
        import select

        try:
            fd = os.pidfd_open(pid)
        except OSError:
            return _nothing_to_wait_for
        return lambda: bool(select.select([fd], [], [], 0)[0])

    def gone() -> bool:
        try:
            # When this window started it, the ended engine stays listed until it is collected here.
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                return True
        except OSError:  # somebody else's child
            pass
        try:
            os.kill(pid, 0)  # sends nothing, only asks whether the process is there
        except OSError:
            return True
        return False

    return gone


# --- start with the computer ------------------------------------------------------------------


def _autostart_name() -> str | None:
    """None when the start-up entry must be left alone: a source checkout or a test folder."""
    name = os.environ.get("GOLDSEEKER_AUTOSTART_NAME")
    if name:
        return name
    return "GoldSeeker" if _installed() else None


def _installed() -> bool:
    # macOS runs an app that was never moved out of the downloads from a random temporary folder.
    temporary = "/AppTranslocation/" in sys.executable
    return bool(getattr(sys, "frozen", False)) and not os.environ.get("GOLDSEEKER_DATA_DIR") and not temporary


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def startup_file(name: str) -> Path:
    """macOS and Linux: the file that makes the system start the engine when the owner signs in."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "LaunchAgents" / f"app.{name.lower()}.engine.plist"
    return _config_home() / "autostart" / f"{name.lower()}.desktop"


def _desktop_exec(command: list[str]) -> str:
    """The Exec line of a Linux .desktop file, quoted as its specification asks."""

    def quoted(arg: str) -> str:
        for c in ("\\", '"', "`", "$"):
            arg = arg.replace(c, "\\" + c)
        return '"' + arg.replace("\\", "\\\\").replace("%", "%%") + '"'

    return " ".join(quoted(a) for a in command)


def _startup_text(name: str) -> bytes:
    command = self_command("--background")
    if sys.platform == "darwin":
        return plistlib.dumps(
            {"Label": f"app.{name.lower()}.engine", "ProgramArguments": command, "RunAtLoad": True})
    return (f"[Desktop Entry]\nType=Application\nName={name}\nExec={_desktop_exec(command)}\n"
            "Terminal=false\nNoDisplay=true\n").encode()


def add_to_menu(icon_file: Path) -> None:
    """Linux: GoldSeeker in the applications menu, pointing at the folder it was unpacked in."""
    if sys.platform != "linux" or not _installed():
        return
    share = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    path = share / "applications" / "goldseeker.desktop"
    text = (f"[Desktop Entry]\nType=Application\nName=GoldSeeker\nExec={_desktop_exec(self_command())}\n"
            f"Icon={icon_file}\nTerminal=false\nCategories=Office;Finance;\n")
    try:
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    except OSError:
        log.warning("Could not add GoldSeeker to the applications menu", exc_info=True)


def sync_autostart(config: dict[str, bool]) -> None:
    """Make the start-up entry match the owner's choice (and this program's folder)."""
    name = _autostart_name()
    if name is None:
        return
    if sys.platform != "win32":
        path = startup_file(name)
        try:
            if config["background"] and config["autostart"]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(_startup_text(name))
            else:
                path.unlink(missing_ok=True)
        except OSError:
            log.warning("Could not change the start-up entry", exc_info=True)
        return
    import winreg

    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if config["background"] and config["autostart"]:
                command = subprocess.list2cmdline(self_command("--background"))
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
            else:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(key, name)
    except OSError:
        log.warning("Could not change the Windows start-up entry", exc_info=True)


def autostart_available() -> bool:
    """False when no start-up entry can be made, e.g. a Mac app that still runs from the downloads."""
    return _autostart_name() is not None


def autostart_blocked() -> bool:
    """Turned off by the owner in Task Manager or Windows Settings: respected, only shown."""
    name = _autostart_name()
    if name is None or sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY) as key:
            value, _ = winreg.QueryValueEx(key, name)
    except OSError:
        return False
    return bool(value) and bool(value[0] & 1)


# --- the engine -------------------------------------------------------------------------------


class Engine:
    """The running background process, as seen by the API."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.token = secrets.token_urlsafe(32)
        self.stopping = threading.Event()
        self.again = False  # another version takes over (app/parts.py)

    def restart(self) -> None:
        log.info("Changing version")
        self.again = True
        self.stopping.set()

    def stop(self) -> None:
        log.info("Asked to stop")
        self.stopping.set()

    def token_ok(self, given: str | None) -> bool:
        return given is not None and hmac.compare_digest(given.encode(), self.token.encode())

    def announce(self, port: int, version: str) -> None:
        _write_json(self.data_dir / CONTROL_FILE,
                    {"pid": os.getpid(), "port": port, "version": version, "token": self.token})

    def retract(self) -> None:
        with contextlib.suppress(OSError):
            (self.data_dir / CONTROL_FILE).unlink()


current: Engine | None = None  # set only inside the background process


def read_control(data_dir: Path) -> dict[str, Any] | None:
    try:
        c = json.loads((data_dir / CONTROL_FILE).read_text(encoding="utf-8"))
        return c if isinstance(c["port"], int) and isinstance(c["token"], str) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def start_engine(data_dir: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    # The engine outlives this process: PyInstaller must treat it as a separate program.
    env = {**(os.environ if env is None else env), "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    cwd = data_dir if getattr(sys, "frozen", False) else None  # never keep the installer's folder in use
    return subprocess.Popen(  # noqa: S603 - this same program
        self_command("--background", *args), env=env, cwd=cwd, creationflags=flags, close_fds=True,
        start_new_session=sys.platform != "win32",
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def stop_engine(data_dir: Path, timeout_s: float = 30.0) -> bool:
    """Ask the engine to stop and wait until it has. True when none is running any more."""
    asked: str | None = None
    gone = _nothing_to_wait_for

    def stopped() -> bool:
        nonlocal asked, gone
        if lock_is_free(data_dir / ENGINE_LOCK):
            return gone()
        control = read_control(data_dir)  # appears once the engine is up: it may still be starting
        if control is not None and control["token"] != asked:
            asked = control["token"]
            watch = watch_exit(control.get("pid"))
            if _ask_to_stop(control):  # it knew the token, so the number is its own
                gone = watch
        return False

    return _wait(stopped, timeout_s)


def end_stuck_engine(data_dir: Path) -> bool:
    """The last resort for an engine that holds its lock and its port but answers nothing, not even `stop`.
    The installed Windows app only, as its installer does. The database is made for this: nothing half-done
    is kept."""
    if sys.platform == "win32" and _installed():
        log.warning("Ending an engine that does not answer")
        taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(  # noqa: S603 - the system's own program
                [str(taskkill), "/F", "/FI", f"IMAGENAME eq {Path(sys.executable).name}",
                 "/FI", f"PID ne {os.getpid()}"],
                check=False, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return _wait(lambda: lock_is_free(data_dir / ENGINE_LOCK), 10)


# This computer talks to itself: a proxy of the system must neither be asked nor see the token.
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _ask_to_stop(control: dict[str, Any]) -> bool:
    req = urllib.request.Request(  # noqa: S310 - always http on this computer
        f"http://{HOST}:{control['port']}/api/desktop/stop", method="POST", data=b"",
        headers={CONTROL_HEADER: control["token"], "x-goldseeker-csrf": "1"})
    try:
        LOCAL.open(req, timeout=5).close()
        return True
    except (urllib.error.URLError, OSError):
        log.warning("The engine did not accept the stop request", exc_info=True)
        return False


def quit_all(data_dir: Path) -> int:
    """`--quit`: the engine stops, and an open window closes itself when the engine is gone."""
    if not data_dir.is_dir():
        return 0
    window_gone = _nothing_to_wait_for
    if not lock_is_free(data_dir / WINDOW_LOCK):
        with contextlib.suppress(OSError, ValueError):
            window_gone = watch_exit(int((data_dir / WINDOW_PID).read_text(encoding="ascii")))
    ok = stop_engine(data_dir)
    return 0 if ok and _wait(lambda: lock_is_free(data_dir / WINDOW_LOCK) and window_gone(), 15) else 1


# --- the icon next to the clock ----------------------------------------------------------------


class Tray:
    """Best effort: without an icon the engine still works and the dashboard can stop it."""

    def __init__(self, icon_file: Path, open_window: Callable[[], None], stop: Callable[[], None]) -> None:
        import pystray
        from PIL import Image

        menu = pystray.Menu(
            pystray.MenuItem("Άνοιγμα GoldSeeker", lambda: open_window(), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Κλείσιμο εντελώς (σταματά η έρευνα)", lambda: stop()),
        )
        with Image.open(icon_file) as image:
            small = image.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
        self.icon = pystray.Icon("GoldSeeker", small, "GoldSeeker: δουλεύει στο παρασκήνιο", menu)
        self.shown = threading.Event()
        self._closed = threading.Event()
        self.icon.run_detached(self._show)

    def _show(self, icon: Any) -> None:
        # Right after sign-in the taskbar may not exist yet.
        while not self._closed.is_set():
            try:
                icon.visible = True
            except Exception:  # noqa: BLE001
                log.info("The taskbar is not ready for the icon yet", exc_info=True)
                self._closed.wait(5)
                continue
            log.info("Tray icon ready")
            self.shown.set()
            return

    def message(self, title: str, text: str) -> bool:
        """True when it was shown."""
        if not self.shown.wait(15):
            return False
        self.icon.notify(text[:250], title[:60])
        return True

    def close(self) -> None:
        self._closed.set()
        with contextlib.suppress(Exception):
            self.icon.stop()


class SystemMessages:
    """macOS and Linux: the system's own notifications, without an icon next to the clock."""

    def message(self, title: str, text: str) -> bool:
        """True when it was shown."""
        # The words are arguments of a fixed command, never part of a script.
        if sys.platform == "darwin":
            command = ["/usr/bin/osascript", "-e", "on run argv", "-e",
                       "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run",
                       title[:60], text[:250]]
        else:
            program = shutil.which("notify-send")
            if program is None:
                return False
            command = [program, "--app-name=GoldSeeker", "--", title[:60], html.escape(text[:250])]
        try:
            return subprocess.run(  # noqa: S603
                command, env=clean_environment(), check=False, timeout=10, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            log.info("The system did not show a message", exc_info=True)
            return False

    def close(self) -> None:
        pass


def clean_environment() -> dict[str, str]:
    """For other programs: without the library folders that PyInstaller sets for this one."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            original = env.pop(f"{name}_ORIG", None)
            env.pop(name, None)
            if original:
                env[name] = original
    return env


def stop_on_sign_out(engine: Engine) -> None:
    """macOS and Linux ask every program to end when the owner signs out: stop as if it was closed."""
    if sys.platform != "win32" and threading.current_thread() is threading.main_thread():
        for s in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, lambda *_: engine.stop())


def make_tray(icon_file: Path, open_window: Callable[[], None],
              stop: Callable[[], None]) -> Tray | SystemMessages | None:
    if sys.platform != "win32":
        return SystemMessages()
    try:
        return Tray(icon_file, open_window, stop)
    except Exception:  # noqa: BLE001
        log.warning("No tray icon", exc_info=True)
        return None


def focus_window(data_dir: Path) -> bool:
    """Bring the window that is already open to the front. False: its process shows no window."""
    if sys.platform != "win32":
        return True  # nothing to find out with
    import ctypes
    from ctypes import wintypes

    shown = False
    with contextlib.suppress(Exception):
        pid = int((data_dir / "window.pid").read_text(encoding="ascii"))
        user32 = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd: int, _: int) -> bool:
            nonlocal shown
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
            if owner.value != pid or not user32.IsWindowVisible(wintypes.HWND(hwnd)):
                return True
            if user32.IsIconic(wintypes.HWND(hwnd)):
                user32.ShowWindow(wintypes.HWND(hwnd), 9)  # SW_RESTORE
            user32.SetForegroundWindow(wintypes.HWND(hwnd))
            shown = True
            return False

        user32.EnumWindows(visit, 0)
    return shown
