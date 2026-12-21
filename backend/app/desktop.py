"""GoldSeeker desktop app: one program, everything on this computer.

Starts the API and the dashboard on http://127.0.0.1 (never reachable from other
machines), keeps the data in the user's application-data folder (SQLite) and opens
the browser. The research cycle runs every few hours while the program is open.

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
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

DEFAULT_PORT = 8765
HOST = "127.0.0.1"
KEY_FILE = "encryption.key"
DB_FILE = "goldseeker.db"

log = logging.getLogger("goldseeker.desktop")


def resource_dir() -> Path:
    """Folder with the bundled files (PyInstaller) or the repository's backend folder."""
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return Path(bundled)
    return Path(__file__).resolve().parent.parent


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


def ensure_key(data_dir: Path) -> str:
    """Read the encryption key, creating it (owner-only permissions) on first start."""
    path = data_dir / KEY_FILE
    if path.exists():
        key = path.read_text(encoding="ascii").strip()
        if not key:
            raise RuntimeError(f"{path} is empty. Restore it from your backup.")
        return key
    key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(key + "\n")
    return key


def configure_environment(data_dir: Path, port: int, web_dir: Path) -> None:
    """Settings for a local single-user install (read by app.core.config)."""
    os.environ["GOLDSEEKER_ENV"] = "production"
    os.environ["GOLDSEEKER_DATABASE_URL"] = f"sqlite:///{(data_dir / DB_FILE).as_posix()}"
    os.environ.setdefault("GOLDSEEKER_ENCRYPTION_KEYS", ensure_key(data_dir))
    # Plain http is fine here: the server only listens on 127.0.0.1.
    os.environ["GOLDSEEKER_COOKIE_SECURE"] = "false"
    os.environ["GOLDSEEKER_CORS_ORIGINS"] = f"http://{HOST}:{port}"
    os.environ["GOLDSEEKER_FRONTEND_DIR"] = str(web_dir)


def migrate(db_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    # No ini file: alembic's logging config would otherwise replace ours.
    cfg = Config()
    cfg.set_main_option("script_location", str(resource_dir() / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((HOST, port)) == 0


def is_goldseeker(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/health", timeout=2) as r:
            return "research_engine" in json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return False


def open_when_ready(url: str, port: int, timeout_s: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_goldseeker(port):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def _console_utf8() -> None:
    if sys.platform == "win32":
        import contextlib
        import ctypes

        with contextlib.suppress(Exception):  # cosmetic only
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)  # type: ignore[attr-defined]
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def _wait_before_exit() -> None:
    # Keep the window open long enough to read the message when started by double-click.
    if sys.stdin and sys.stdin.isatty():
        try:
            input("Πάτησε Enter για κλείσιμο / Press Enter to close...")
        except EOFError:
            pass


def main() -> int:
    _console_utf8()
    data_dir = default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        data_dir.chmod(0o700)  # owner only (Windows: the user profile folder is already private)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(data_dir / "goldseeker.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )
    for noisy in ("alembic", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    port = int(os.environ.get("GOLDSEEKER_PORT", DEFAULT_PORT))
    url = f"http://{HOST}:{port}/"
    no_browser = os.environ.get("GOLDSEEKER_NO_BROWSER") == "1"

    if port_in_use(port):
        if is_goldseeker(port):
            print(f"Το GoldSeeker τρέχει ήδη: {url}")
            if not no_browser:
                webbrowser.open(url)
            return 0
        print(f"Η θύρα {port} χρησιμοποιείται από άλλο πρόγραμμα. Όρισε άλλη με GOLDSEEKER_PORT.")
        _wait_before_exit()
        return 1

    web_dir = resource_dir() / "web"
    configure_environment(data_dir, port, web_dir)
    try:
        migrate(os.environ["GOLDSEEKER_DATABASE_URL"])
    except Exception:
        log.exception("Database upgrade failed")
        print("Η ενημέρωση της βάσης απέτυχε. Δες το goldseeker.log στον φάκελο:", data_dir)
        _wait_before_exit()
        return 1

    import uvicorn

    from app.main import app
    print()
    print("  GoldSeeker")
    print(f"  Άνοιξε στον browser: {url}")
    print(f"  Δεδομένα: {data_dir}")
    print("  Κράτα αυτό το παράθυρο ανοιχτό όσο το χρησιμοποιείς (η έρευνα τρέχει κάθε 3 ώρες).")
    print("  Κλείσιμο: Ctrl+C ή κλείσε το παράθυρο.")
    print()
    if not no_browser:
        threading.Thread(target=open_when_ready, args=(url, port), daemon=True).start()
    uvicorn.run(app, host=HOST, port=port, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
