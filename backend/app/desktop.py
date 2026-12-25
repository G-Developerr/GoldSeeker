"""GoldSeeker desktop app: one program, everything on this computer.

Starts the API and the dashboard on http://127.0.0.1 (never reachable from other
machines), keeps the data in the user's application-data folder (SQLite) and opens
its own window (on Linux the browser). The server is a separate background process, so research,
alerts and reports go on with the window closed (see `app/background.py`).

Data folder (override with GOLDSEEKER_DATA_DIR):
  Windows  %LOCALAPPDATA%\\GoldSeeker
  macOS    ~/Library/Application Support/GoldSeeker
  Linux    ~/.local/share/goldseeker  (or $XDG_DATA_HOME/goldseeker)

The encryption key for the financial data is created on first start in
`encryption.key` inside that folder. Back it up together with the database:
without it the encrypted financial profile cannot be read.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING

from app import background, parts
from app.core.files import patiently
from app.upgrade import StartError

if TYPE_CHECKING:
    from alembic.config import Config

DEFAULT_PORT = 8765
PORTS_TO_TRY = 20
SLOW_START_S = 240.0
HOST = "127.0.0.1"
KEY_FILE = "encryption.key"
DB_FILE = "goldseeker.db"

log = logging.getLogger("goldseeker.desktop")


def resource_dir() -> Path:
    """Folder with the files of the version that runs: bundled (PyInstaller), brought by an update inside the
    app (app/parts.py), or the repository's backend folder."""
    return parts.running_from()


def web_dir() -> Path:
    """The built dashboard: bundled next to the app, or frontend/out in a source checkout."""
    bundled = resource_dir() / "web"
    if bundled.is_dir():
        return bundled
    return resource_dir().parent / "frontend" / "out"


def default_data_dir() -> Path:
    override = os.environ.get("GOLDSEEKER_DATA_DIR")
    if override:
        return Path(override).expanduser()
    home = Path.home()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        return Path(base) / "GoldSeeker"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "GoldSeeker"
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "goldseeker"


class KeyFileError(StartError):
    """The encryption key is missing, damaged, or of another installation."""


KEY_HELP = ("Βάλε εκεί το κλειδί ανάκτησης που φύλαξες (ή το ίδιο το αρχείο από αντίγραφο) και ξανάνοιξε την "
            "εφαρμογή. Χωρίς αυτό τα κρυπτογραφημένα δεδομένα δεν ανοίγουν. Μη σβήσεις τη βάση.")


def keys_in(raw: bytes) -> list[str]:
    """The keys in a key file. The recovery file that the app saves has Greek text around them, and Notepad
    may add marks of its own."""
    wide = raw[:2] in (b"\xff\xfe", b"\xfe\xff")
    text = raw.decode("utf-16" if wide else "utf-8", errors="replace")
    found = re.findall(r"(?<![\w+/=-])[\w+/-]{43}=(?![\w+/=-])", text, flags=re.ASCII)
    return [k.replace("+", "-").replace("/", "_") for k in dict.fromkeys(found)]


def ensure_key(data_dir: Path) -> str:
    """Read the encryption key, creating it (owner-only permissions) on first start.

    A missing key next to an existing database is an error: a new one would open nothing in it,
    and data written from then on would hide the loss."""
    path = data_dir / KEY_FILE
    if path.exists():
        raw = patiently(path.read_bytes)
        if not raw.strip():
            raise KeyFileError(f"Το αρχείο {path} είναι άδειο. {KEY_HELP}")
        if not (keys := keys_in(raw)):
            raise KeyFileError(f"Το αρχείο {path} δεν περιέχει ολόκληρο κλειδί. {KEY_HELP}")
        return ",".join(keys)
    db_path = data_dir / DB_FILE
    if db_path.exists() and db_path.stat().st_size > 0:
        raise KeyFileError(f"Λείπει το αρχείο {path}, ενώ η βάση σου υπάρχει. {KEY_HELP}")
    key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(key + "\n")
    return key


def configure_environment(data_dir: Path, port: int, web_dir: Path) -> None:
    """Settings for a local single-user install (read by app.core.config)."""
    from app.core.db import sqlite_url

    os.environ["GOLDSEEKER_ENV"] = "production"
    os.environ["GOLDSEEKER_DATABASE_URL"] = sqlite_url(data_dir / DB_FILE)
    if not os.environ.get("GOLDSEEKER_ENCRYPTION_KEYS"):
        os.environ["GOLDSEEKER_ENCRYPTION_KEYS"] = ensure_key(data_dir)
    # Plain http is fine here: the server only listens on 127.0.0.1.
    os.environ["GOLDSEEKER_COOKIE_SECURE"] = "false"
    os.environ["GOLDSEEKER_CORS_ORIGINS"] = f"http://{HOST}:{port}"
    os.environ["GOLDSEEKER_FRONTEND_DIR"] = str(web_dir)
    os.environ["GOLDSEEKER_DESKTOP_DATA_DIR"] = str(data_dir)
    os.environ["GOLDSEEKER_DESKTOP_PORT"] = str(port)


def check_key(db_file: Path, encoded: str) -> None:
    """The key must open something of what the database has. With the key of another installation the app
    would start, open nothing, and write new data that the right key cannot read."""
    import app.models  # noqa: F401 - without it the list of tables is empty and nothing is checked
    from app.core.crypto import Cipher, DecryptionError
    from app.core.db import Base, EncryptedJSON, EncryptedText

    cipher, seen = Cipher.from_config(encoded), 0
    with contextlib.closing(sqlite3.connect(db_file, timeout=30)) as con:
        for t in Base.metadata.sorted_tables:
            for c in t.columns:
                if not isinstance(c.type, EncryptedJSON | EncryptedText):
                    continue
                # Names come from the app's own models.
                sql = f'SELECT "{c.name}" FROM "{t.name}" WHERE "{c.name}" IS NOT NULL LIMIT 1'  # noqa: S608
                rows = con.execute(sql)
                for (value,) in rows:
                    seen += 1
                    with contextlib.suppress(DecryptionError, ValueError):
                        cipher.decrypt(value)
                        return
    if seen:
        where = db_file.parent / KEY_FILE
        raise KeyFileError(f"Το κλειδί στο αρχείο {where} είναι άλλης εγκατάστασης: "
                           f"δεν ανοίγει τα δεδομένα σου. {KEY_HELP}")


def alembic_config(db_url: str) -> Config:
    from alembic.config import Config

    # No ini file: alembic's logging config would otherwise replace ours.
    cfg = Config()
    # The config file format gives % a meaning; a folder name may contain one.
    cfg.set_main_option("script_location", str(resource_dir() / "alembic").replace("%", "%%"))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    return cfg


def migrate(db_url: str) -> None:
    """Bring the database to this version's layout, keeping a copy of it first (see app/upgrade.py)."""
    from app import upgrade
    from app.core.db import sqlite_file

    db_file = sqlite_file(db_url)
    assert db_file is not None  # noqa: S101 - the desktop app always uses its own file
    upgrade.upgrade(db_file, alembic_config(db_url))
    if key := os.environ.get("GOLDSEEKER_ENCRYPTION_KEYS"):
        check_key(db_file, key)


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((HOST, port)) == 0


def running_version(port: int) -> str | None:
    """The version of the GoldSeeker that answers on this port, or None."""
    try:
        with background.LOCAL.open(f"http://{HOST}:{port}/api/health", timeout=2) as r:
            health = json.loads(r.read().decode("utf-8"))
            return str(health["version"]) if "research_engine" in health else None
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError):
        return None


def is_goldseeker(port: int) -> bool:
    return running_version(port) is not None


def _settles_as_goldseeker(port: int, patience_s: float) -> bool:
    """A busy GoldSeeker can take a while to answer. False: the port is free, or something else has it."""
    deadline = time.monotonic() + patience_s
    while port_in_use(port):
        if is_goldseeker(port):
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.5)
    return False


def _can_listen(port: int) -> bool:
    """Windows also keeps ranges of ports for itself, where nothing answers and listening is refused."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":  # there it would mean "take it even if another program has it"
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
        except OSError:
            return False
    return True


def free_port(wanted: int) -> int:
    """The wanted port, or the next one no other program has. The window finds it in control.json."""
    for port in range(wanted, min(wanted + PORTS_TO_TRY, 65536)):
        if not port_in_use(port) and _can_listen(port):
            if port != wanted:
                log.warning("Port %s belongs to another program: using %s", wanted, port)
            return port
    raise StartError(f"Άλλα προγράμματα χρησιμοποιούν τις θύρες από {wanted} και πάνω. "
                     "Κάνε επανεκκίνηση του υπολογιστή και άνοιξε ξανά το GoldSeeker.")


def wait_until_ready(port: int, timeout_s: float = SLOW_START_S) -> bool:
    """The first start of a version is slow: an antivirus reads every file of it as it is loaded."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_goldseeker(port):
            return True
        time.sleep(0.3)
    return False


def _fix_std_streams() -> None:
    """A windowed build has no console: give Python somewhere harmless to write."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - lives as long as the app
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.platform == "win32":
        import ctypes

        with contextlib.suppress(Exception):  # cosmetic only
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)  # type: ignore[attr-defined]
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def show_message(text: str, error: bool = False) -> None:
    """A visible message even without a console window."""
    print(text)
    try:
        if sys.platform == "win32":
            import ctypes

            flags = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
            ctypes.windll.user32.MessageBoxW(None, text, "GoldSeeker", flags)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            safe = text.replace("\\", "\\\\").replace('"', "'")
            subprocess.run(  # noqa: S603 - fixed program; the text is our own message, escaped
                [
                    "/usr/bin/osascript",
                    "-e",
                    f'display dialog "{safe}" with title "GoldSeeker" buttons {{"OK"}}',
                ],
                check=False,
                timeout=600,
            )
    except Exception:  # noqa: BLE001 - the message is also in the log
        log.warning("Could not show a message box", exc_info=True)


def open_browser(url: str) -> None:
    """The bundled program has its own system libraries: a browser started with them may not open."""
    opener = shutil.which("xdg-open") if sys.platform == "linux" and getattr(sys, "frozen", False) else None
    if opener:
        try:
            subprocess.Popen(  # noqa: S603 - the system's own program, our own address
                [opener, url], env=background.clean_environment(), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            log.info("xdg-open did not start", exc_info=True)
    webbrowser.open(url)


def _load_webview():  # type: ignore[no-untyped-def]
    """The native window library (Windows: Edge WebView2, macOS: WebKit), if available."""
    if os.environ.get("GOLDSEEKER_BROWSER") == "1":
        return None
    try:
        import webview
    except Exception:  # noqa: BLE001 - fall back to the browser
        log.info("Native window not available; using the browser", exc_info=True)
        return None
    return webview


def _enable_password_saving(window) -> None:  # type: ignore[no-untyped-def]
    """Edge WebView2 keeps saved passwords off unless the app turns them on.

    The owner asked to be remembered like in a browser; saved passwords stay in the WebView2
    profile inside the local data folder (protected by Windows for this user account).
    WebView2 objects may only be touched on the window's UI thread, hence Invoke."""
    try:
        from System import Action  # type: ignore[import-not-found]  # pythonnet, Windows only

        form = window.native

        def apply() -> None:
            settings = form.browser.webview.CoreWebView2.Settings
            settings.IsPasswordAutosaveEnabled = True
            settings.IsGeneralAutofillEnabled = True

        form.Invoke(Action(apply))
        log.info("Password saving enabled in the window")
    except Exception:  # noqa: BLE001 - older runtime or another backend: login still works
        log.info("Password saving not available in this window", exc_info=True)


def open_window(  # type: ignore[no-untyped-def]
        webview, url: str, storage_dir: Path, engine_port: int | None = None, note: str = "") -> None:
    """Blocks until the owner closes the GoldSeeker window.

    With `engine_port` the window belongs to a separate background engine, and closes itself
    when that engine stops ("close completely", or an update being installed)."""
    from app.api.system import APP_VERSION

    webview.settings["ALLOW_DOWNLOADS"] = True  # privacy export
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    window = webview.create_window(
        f"GoldSeeker {APP_VERSION}{note}",
        url,
        width=1360,
        height=880,
        min_size=(960, 640),
        maximized=True,
        text_select=True,
        zoomable=True,
        background_color="#0b0d10",
    )
    if sys.platform == "win32":
        window.events.loaded += lambda: _enable_password_saving(window)
    selftest = os.environ.get("GOLDSEEKER_WINDOW_SELFTEST") == "1"

    def check_and_close() -> None:
        """Build check: the window loads the dashboard, reports it, then closes."""

        def ask(expression: str) -> str | None:
            # `run_js`, not `evaluate_js`: that one wraps the question in eval(), which the page's
            # Content-Security-Policy refuses on macOS.
            answer = window.run_js(expression)
            return str(answer) if answer else None

        try:
            loaded = window.events.loaded.wait(90)
            title, href = None, None
            for _ in range(30):  # the first start creates the window profile: give the page time
                if not loaded:
                    break
                title, href = ask("document.title"), ask("location.href")
                if title:
                    break
                time.sleep(1)
            log.info("Window self-test: page=%s", href)
            log.info("Window self-test: loaded=%s title=%s", loaded, title)
            log.info("Window storage kept in %s: %s", storage_dir, storage_dir.is_dir())
            time.sleep(2)
        except Exception:  # noqa: BLE001 - the check reads the log; a window left open would only hang it
            log.exception("Window self-test failed")
        window.destroy()

    def close_with_engine() -> None:
        follow_engine(window, storage_dir.parent, engine_port or 0, APP_VERSION)
        log.info("The engine stopped: closing the window")
        with contextlib.suppress(Exception):  # already closed
            window.destroy()

    if engine_port is not None:
        threading.Thread(target=close_with_engine, name="goldseeker-engine-watch", daemon=True).start()

    # The window keeps its own profile (session cookie, saved login) inside the GoldSeeker data
    # folder, so "remember me" survives restarts. Deleting the data folder forgets everything.
    storage_dir.mkdir(parents=True, exist_ok=True)
    webview.start(check_and_close if selftest else None, private_mode=False, storage_path=str(storage_dir))


def follow_engine(  # type: ignore[no-untyped-def]
        window, data_dir: Path, port: int, version: str, tick_s: float = 1.0) -> None:
    """Returns when the engine has stopped. While it changes to another version the window stays as it is, and
    shows the new one when that answers."""
    missed, helped = 0, False
    while True:
        time.sleep(tick_s)
        missed = 0 if port_in_use(port) else missed + 1
        now = background.read_control(data_dir)
        other = now is not None and (now.get("version"), now["port"]) != (version, port)
        if now is not None and other and is_goldseeker(now["port"]):
            moved, port, version, helped = now["port"] != port, now["port"], str(now.get("version")), False
            log.info("The window shows version %s", version)
            with contextlib.suppress(Exception):
                window.set_title(f"GoldSeeker {version}")
                if moved:
                    window.load_url(f"http://{HOST}:{port}/")
                else:  # the page that asked for the update has already done it by itself
                    time.sleep(4 * tick_s)
                    window.run_js(f"window.__gsVersion==={json.dumps(version)}||location.reload()")
            continue
        changing = parts.restarting(data_dir)
        if changing is None:
            if missed >= 3:
                return
        elif (changing > 90 and missed and not helped
              and background.lock_is_free(data_dir / background.ENGINE_LOCK)):
            helped = True
            log.warning("The new version did not start its engine: starting it from the window")
            with contextlib.suppress(OSError):
                background.start_engine(data_dir)


def run_server_in_background(port: int):  # type: ignore[no-untyped-def]
    import uvicorn

    from app.main import app

    server = uvicorn.Server(
        uvicorn.Config(app, host=HOST, port=port, log_config=None, log_level="warning", access_log=False,
                       proxy_headers=False, timeout_graceful_shutdown=3)
    )
    thread = threading.Thread(target=server.run, name="goldseeker-server", daemon=True)
    thread.start()
    return server, thread


def _log_file(data_dir: Path) -> list[logging.Handler]:
    try:
        return [patiently(lambda: logging.FileHandler(data_dir / "goldseeker.log", encoding="utf-8"))]
    except OSError:  # the app is worth more than its log
        return []


def main() -> int:
    _fix_std_streams()
    data_dir = default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        data_dir.chmod(0o700)  # owner only (Windows: the user profile folder is already private)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[*_log_file(data_dir), logging.StreamHandler()],
    )
    for noisy in ("alembic", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        return _run(data_dir)
    except Exception as e:  # noqa: BLE001 - never vanish silently
        _opened.set()
        log.exception("GoldSeeker stopped because of an error")
        if "--check" in sys.argv[1:] or ("--background" in sys.argv[1:] and parts.on_trial(data_dir)):
            return 1  # the version before it comes back by itself (desktop/launcher.py)
        reason = f"Το GoldSeeker σταμάτησε λόγω σφάλματος ({type(e).__name__})."
        if isinstance(e, StartError):
            reason = str(e)
        show_message(
            f"{reason}\n\n"
            f"Λεπτομέρειες στο αρχείο goldseeker.log στον φάκελο:\n{data_dir}",
            error=True,
        )
        return 1


def flush_database(db_file: Path) -> None:
    """Everything saved goes into the file itself. Otherwise the newest part stays in `goldseeker.db-wal`,
    and an owner who copies the database by hand leaves it behind."""
    try:
        with contextlib.closing(sqlite3.connect(db_file, timeout=5)) as con:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        log.warning("The database could not be flushed", exc_info=True)


def _tell_by_the_clock(data_dir: Path, tray: background.Tray, title: str) -> None:
    """An open window shows it inside the app. Next to the clock only when there is no window to show it."""
    if background.lock_is_free(data_dir / background.WINDOW_LOCK):
        tray.message("GoldSeeker", title)


def run_engine(data_dir: Path, port: int) -> int:
    """`--background`: everything except the window, until the owner closes GoldSeeker completely."""
    lock = background.FileLock(data_dir / background.ENGINE_LOCK)
    changing = "--after-update" in sys.argv[1:]  # the engine before this one is still closing
    if not lock.acquire() and not (changing and background._wait(lock.acquire, 60)):
        log.info("The background engine is already running")
        return 0
    if changing:
        background._wait(lambda: not port_in_use(port) and _can_listen(port), 30)
    elif _settles_as_goldseeker(port, 3):
        return 0
    port = free_port(port)
    configure_environment(data_dir, port, web_dir())
    migrate(os.environ["GOLDSEEKER_DATABASE_URL"])

    from app.api.system import APP_VERSION
    from app.services import notifications

    engine = background.Engine(data_dir)
    background.current = engine
    background.stop_on_sign_out(engine)
    server, thread = run_server_in_background(port)
    tray = None
    try:
        if not wait_until_ready(port):
            raise RuntimeError("The local server did not start within 60 seconds")
        engine.announce(port, APP_VERSION)
        parts.confirm(data_dir)
        config = background.read_config(data_dir)
        background.sync_autostart(config)
        log.info("GoldSeeker %s works in the background on port %s (data: %s)", APP_VERSION, port, data_dir)
        tray = background.make_tray(resource_dir() / "icons" / "goldseeker.png", _open_from_tray, engine.stop)
        if tray is not None:
            notifications.on_new.append(lambda title: _tell_by_the_clock(data_dir, tray, title))
            if not config["told"]:
                told = background.TOLD if sys.platform == "win32" else background.TOLD_NO_ICON
                if tray.message("Το GoldSeeker δουλεύει στο παρασκήνιο", told):
                    background.write_config(data_dir, told=True)
        while not engine.stopping.wait(5):
            if not thread.is_alive():
                raise RuntimeError("The local server stopped by itself")
    finally:
        if engine.again:
            parts.mark_restart(data_dir)
        engine.retract()
        if tray is not None:
            tray.close()
        server.should_exit = True
        thread.join(timeout=10)
        log.info("The background engine stopped")
    if thread.is_alive() or threading.active_count() > 1:
        # A research cycle can take minutes. Cutting it is safe: nothing half-done is kept in the
        # database, and the next start counts it as failed and tries again.
        flush_database(data_dir / DB_FILE)
        if engine.again:
            _hand_over(data_dir, port)
        logging.shutdown()
        os._exit(0)
    lock.release()
    if engine.again:
        _hand_over(data_dir, port)
    return 0


def _hand_over(data_dir: Path, port: int) -> None:
    """The engine of the other version, on the same port, so that open pages find it. It gets the surroundings
    this program was started with, not what it has set for itself since (the encryption key among them)."""
    env = {**background.BORN_WITH, "GOLDSEEKER_PORT": str(port)}
    deadline = time.monotonic() + 20
    while True:
        try:
            background.start_engine(data_dir, "--after-update", env=env)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def try_out(data_dir: Path) -> int:
    """`--check`: this version opens on a copy of the database, beside the one that runs, and answers. It
    sends nothing, runs no job, and leaves nothing behind."""
    import asyncio
    import importlib
    import pkgutil

    import app as package
    from app import upgrade
    from app.api.system import APP_VERSION

    work = data_dir / parts.FOLDER / parts.TRIAL
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, mode=0o700)
    try:
        os.environ["GOLDSEEKER_ENCRYPTION_KEYS"] = ensure_key(data_dir)
        os.environ["GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED"] = "false"
        if (data_dir / DB_FILE).exists():
            upgrade._copy(data_dir / DB_FILE, work / DB_FILE)
        configure_environment(work, DEFAULT_PORT, web_dir())
        migrate(os.environ["GOLDSEEKER_DATABASE_URL"])
        for m in pkgutil.walk_packages(package.__path__, "app."):
            importlib.import_module(m.name)
        asyncio.run(_answers_inside(APP_VERSION))
    finally:
        from app.core.db import get_engine

        with contextlib.suppress(Exception):  # it never got that far
            get_engine().dispose()
        shutil.rmtree(work, ignore_errors=True)
    log.info("Version %s opens on this computer", APP_VERSION)
    return 0


async def _answers_inside(version: str) -> None:
    """The questions of desktop/smoke_test.py, asked without a port and without starting any job."""
    import httpx

    from app.main import app

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=True)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://{HOST}:{DEFAULT_PORT}") as http:
        health = (await http.get("/api/health")).json()
        if health["version"] != version or health["database"] != "ok":
            raise RuntimeError(f"health: {health}")
        for path in ("/", "/login"):
            page = await http.get(path)
            if page.status_code != 200 or "GoldSeeker" not in page.text:
                raise RuntimeError(f"{path}: {page.status_code}")


def _open_from_tray() -> None:
    subprocess.Popen(  # noqa: S603 - this same program
        background.self_command(), env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, close_fds=True)


STUCK = ("Ένα GoldSeeker που άνοιξε νωρίτερα έχει κολλήσει και δεν κλείνει. "
         "Κάνε επανεκκίνηση του υπολογιστή και άνοιξε ξανά το GoldSeeker. Τα δεδομένα σου είναι εντάξει.")


TOO_SLOW = ("Το GoldSeeker άργησε πολύ να ανοίξει. Αν το antivirus το ελέγχει ακόμα, άφησέ το να τελειώσει "
            "και άνοιξέ το ξανά.")
OPENING = ("Το GoldSeeker ανοίγει. Την πρώτη φορά μπορεί να πάρει λίγα λεπτά, γιατί το antivirus ελέγχει "
           "τα αρχεία του.\n\nΔεν χρειάζεται να το ξαναπατήσεις.")


_opened = threading.Event()


def _say_if_slow(after_s: float = 15.0) -> None:
    """Nothing on the screen looks like "it does not open". The message goes away by itself."""
    _opened.clear()

    def say() -> None:
        if _opened.wait(after_s):
            return
        log.info("Still opening")
        if sys.platform == "win32":
            import ctypes

            with contextlib.suppress(Exception):
                ctypes.windll.user32.MessageBoxTimeoutW(None, OPENING, "GoldSeeker", 0x40, 0, 30_000)

    if background.supported():
        threading.Thread(target=say, name="goldseeker-slow", daemon=True).start()


def _show_open_window(data_dir: Path, window_lock: background.FileLock, patience_s: float = 90.0) -> bool:
    """True when the window that is already open came to the front. One that never appears is given up: every
    later click on the icon would do nothing at all. Then the lock is this window's."""
    deadline = time.monotonic() + patience_s
    while True:
        if background.focus_window(data_dir):
            log.info("The window is already open: showing it")
            return True
        if window_lock.acquire():
            return False
        if time.monotonic() > deadline:
            log.warning("A window that never appeared is in the way")
            background.end_stuck_engine(data_dir)
            if window_lock.acquire():
                return False
            raise StartError(STUCK)
        time.sleep(1)


def _is_older(version: object, than: str) -> bool:
    """«0.27.0» is older than «0.35.1». Anything unreadable counts as older."""
    def parts(v: object) -> tuple[int, ...]:
        try:
            return tuple(int(x) for x in str(v).split("."))
        except ValueError:
            return ()

    return parts(version) < parts(than)


def _start_engine(data_dir: Path, patience_s: float = 10.0) -> subprocess.Popen[bytes] | None:
    """None when Windows answers "access denied": an antivirus that has never seen this version still reads
    the program, although it already let this window open."""
    deadline = time.monotonic() + patience_s
    while True:
        try:
            return background.start_engine(data_dir)
        except PermissionError:
            if time.monotonic() > deadline:
                log.warning("The background engine is not allowed to start yet: working in this window",
                            exc_info=True)
                return None
            time.sleep(1)


def run_window(data_dir: Path, port: int, url: str, webview) -> int:  # type: ignore[no-untyped-def]
    """The window (or the browser) onto the background engine, which is started if needed."""
    from app.api.system import APP_VERSION

    window_lock = background.FileLock(data_dir / background.WINDOW_LOCK)
    if webview is not None and not window_lock.acquire():
        control = background.read_control(data_dir)
        if control is None or not _is_older(control.get("version"), APP_VERSION):
            if _show_open_window(data_dir, window_lock):
                return 0
            control = None  # that one is gone, and this window takes its place
        # Showing it would leave the owner looking at the old version after an update.
        if control is not None:
            log.info("The window of version %s is open: replacing it", control.get("version"))
            background.quit_all(data_dir)
            if not window_lock.acquire():
                background.end_stuck_engine(data_dir)
        if not window_lock.held and not window_lock.acquire():
            raise StartError(
                "Μια παλιότερη έκδοση του GoldSeeker είναι ακόμα ανοιχτή και δεν έκλεισε. "
                "Κλείσε το παράθυρό της, πάτα δεξί κλικ στο εικονίδιό της δίπλα στο ρολόι, "
                "«Κλείσιμο εντελώς», και άνοιξε ξανά το GoldSeeker."
            )
    with contextlib.suppress(OSError):  # only helps to find this window again
        patiently(lambda: (data_dir / background.WINDOW_PID).write_text(str(os.getpid()), encoding="ascii"))

    _say_if_slow()
    control = background.read_control(data_dir)
    if (control is not None and control.get("version") != APP_VERSION and not background.stop_engine(data_dir)
            and not background.end_stuck_engine(data_dir)):
        raise StartError(STUCK)
    running = background.read_control(data_dir)
    if (running is not None and running["port"] != port and running.get("version") == APP_VERSION
            and is_goldseeker(running["port"])):
        # It started with the computer, where this window's GOLDSEEKER_PORT is not known.
        log.info("The engine already works on port %s", running["port"])
        port = running["port"]
        url = f"http://{HOST}:{port}/"
    ours = not background.lock_is_free(data_dir / background.ENGINE_LOCK)
    if not _settles_as_goldseeker(port, 15 if ours else 3):
        if port_in_use(port) and not background.lock_is_free(data_dir / background.ENGINE_LOCK):
            # Our own engine, and it does not answer: a second one would only leave again.
            if not background.end_stuck_engine(data_dir):
                raise StartError(STUCK)
        engine = _start_engine(data_dir)
        if engine is None:
            _opened.set()
            return run_here(data_dir, port, webview,
                            note=" · Κράτα το ανοιχτό: το antivirus ελέγχει ακόμα το κομμάτι του παρασκηνίου")
        deadline = time.monotonic() + SLOW_START_S + 20
        while True:
            started = background.read_control(data_dir)
            here = started["port"] if started is not None and started.get("version") == APP_VERSION else port
            if is_goldseeker(here):
                port, url = here, f"http://{HOST}:{here}/"
                break
            if engine.poll():  # it has already shown the reason
                return 1
            if engine.poll() == 0 and background.lock_is_free(data_dir / background.ENGINE_LOCK):
                log.info("GoldSeeker was closed while it was opening")
                return 0
            if time.monotonic() > deadline:
                raise StartError(TOO_SLOW)
            time.sleep(0.3)

    _opened.set()
    background.add_to_menu(resource_dir() / "icons" / "goldseeker.png")
    if webview is None:
        print(f"Το GoldSeeker δουλεύει στο παρασκήνιο: {url}")
        open_browser(url)
        return 0
    try:
        open_window(webview, url, data_dir / "window", engine_port=port)
    except Exception:  # noqa: BLE001 - e.g. Edge WebView2 missing: use the browser
        log.warning("Native window failed; falling back to the browser", exc_info=True)
        open_browser(url)
        return 0
    if not background.read_config(data_dir)["background"]:
        background.stop_engine(data_dir)
    log.info("Window closed")
    return 0


def _run(data_dir: Path) -> int:
    port = int(os.environ.get("GOLDSEEKER_PORT", DEFAULT_PORT))
    url = f"http://{HOST}:{port}/"
    if "--quit" in sys.argv[1:]:
        return background.quit_all(data_dir)
    if "--check" in sys.argv[1:]:
        return try_out(data_dir)
    if "--background" in sys.argv[1:]:
        return run_engine(data_dir, port)
    # Server only, no window (tests, or running it as a background service).
    headless = os.environ.get("GOLDSEEKER_NO_BROWSER") == "1"
    webview = None if headless else _load_webview()
    # Linux has no window of its own, so nothing whose closing could stop the engine: always the
    # engine, closed from System Health. Elsewhere the browser is only a fallback, with a dialog.
    in_background = (webview is not None or sys.platform == "linux"
                     or background.read_config(data_dir)["background"])
    if background.supported() and not headless and in_background:
        return run_window(data_dir, port, url, webview)

    if _settles_as_goldseeker(port, 10):  # already running: just show it again
        log.info("GoldSeeker is already running on %s", url)
        if webview is not None:
            open_window(webview, url, data_dir / "window")
        elif not headless:
            open_browser(url)
        return 0

    if not headless:
        return run_here(data_dir, port, webview)

    port = free_port(port)
    url = f"http://{HOST}:{port}/"
    configure_environment(data_dir, port, web_dir())
    migrate(os.environ["GOLDSEEKER_DATABASE_URL"])
    log.info("Starting GoldSeeker on %s (data: %s)", url, data_dir)
    import uvicorn

    from app.main import app

    print(f"GoldSeeker: {url}  (δεδομένα: {data_dir})")
    uvicorn.run(app, host=HOST, port=port, log_config=None, log_level="warning", access_log=False)
    return 0


def run_here(data_dir: Path, port: int, webview, note: str = "") -> int:  # type: ignore[no-untyped-def]
    """Everything in this one process: it works for as long as the window is open."""
    port = free_port(port)
    url = f"http://{HOST}:{port}/"
    configure_environment(data_dir, port, web_dir())
    migrate(os.environ["GOLDSEEKER_DATABASE_URL"])
    log.info("Starting GoldSeeker on %s (data: %s)", url, data_dir)
    server, thread = run_server_in_background(port)
    if not wait_until_ready(port):
        raise RuntimeError("The local server did not start within 60 seconds")
    try:
        if webview is not None:
            try:
                open_window(webview, url, data_dir / "window", note=note)
            except Exception:  # noqa: BLE001 - e.g. Edge WebView2 missing: use the browser
                log.warning("Native window failed; falling back to the browser", exc_info=True)
                _browser_session(url)
        else:
            _browser_session(url)
    finally:
        server.should_exit = True
        thread.join(timeout=15)
    log.info("GoldSeeker closed")
    return 0


def _browser_session(url: str) -> None:
    """Fallback without a native window: the browser shows the app; a dialog keeps it running."""
    open_browser(url)
    if sys.platform in ("win32", "darwin"):
        show_message(
            f"Το GoldSeeker τρέχει στον browser: {url}\n\n"
            "Πάτα OK μόνο όταν θέλεις να το κλείσεις (η έρευνα τρέχει όσο είναι ανοιχτό)."
        )
        return
    print(f"GoldSeeker: {url}  —  Ctrl+C για κλείσιμο")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
