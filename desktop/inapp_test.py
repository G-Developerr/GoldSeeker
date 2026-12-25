"""The built app updates itself while it stays open: no installer, the same window, the same port, the same sign-in.

    python desktop/inapp_test.py [--window] [path to the GoldSeeker executable]

A shelf on this computer plays the part of the repository with the finished versions. The versions on it are the one
that was just built, with another number, and with faults put in: one that does not pass its check, and one that
passes and then does not open. Uses a temporary data folder. --window (Windows, macOS) keeps the real window open.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

from smoke_test import default_exe

ROOT = Path(__file__).resolve().parent.parent
PORT, SHELF = 8797, 8796
OWNER = {"username": "owner", "password": "Correct-Horse-9-Battery"}
NUMBER = re.compile(r'APP_VERSION = "[^"]+"')
MIGRATION = '''"""A new layout."""
import sqlalchemy as sa
from alembic import op

revision = "zz_inapp_test"
down_revision = "{head}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("inapp_test", sa.Column("id", sa.Integer, primary_key=True))
'''
shelf: dict[str, bytes] = {}
asked: list[str] = []


class Shelf(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        name = self.path.rsplit("/", 1)[1]
        asked.append(name)
        body = shelf.get(name)
        self.send_response(200 if body is not None else 404)
        self.send_header("content-length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *_: object) -> None:
        pass


def wait(what: str, condition: Callable[[], Any], timeout_s: float = 90) -> Any:
    started = time.monotonic()
    while not (found := condition()):
        assert time.monotonic() - started < timeout_s, f"timed out: {what}"
        time.sleep(0.25)
    print(f"ok: {what} ({time.monotonic() - started:.1f} s)", flush=True)
    return found


def the_built_parts() -> Path:
    return next((ROOT / "dist" / "app").glob("GoldSeeker-App-*.zip"))


def show(version: str, data: bytes, base: str) -> None:
    shelf.clear()
    shelf[f"GoldSeeker-App-{version}.zip"] = data
    shelf["latest.json"] = json.dumps({
        "version": "0.36.4", "sha256": "0" * 64, "size": 1, "notes": [],
        "app": {"version": version, "notes": ["Δοκιμή"], "base": base,
                "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}}).encode()


def put_on_shelf(version: str, change: Callable[[str, bytes], bytes] | None = None, more: dict[str, bytes] | None = None) -> None:
    built = the_built_parts()
    made = Path(tempfile.mkdtemp()) / "made.zip"
    with zipfile.ZipFile(built) as old, zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as new:
        base = old.comment.decode()
        for i in old.infolist():
            data = old.read(i)
            if i.filename == "app/api/system.py":
                data, times = NUMBER.subn(f'APP_VERSION = "{version}"', data.decode())[0].encode(), 1
                assert times == 1 and version.encode() in data
            new.writestr(i.filename, change(i.filename, data) if change else data)
        for name, data in (more or {}).items():
            new.writestr(name, data)
    show(version, made.read_bytes(), base)


def broken_import(name: str, data: bytes) -> bytes:
    return data + b"\nimport a_library_that_is_not_here\n" if name == "app/services/digest.py" else data


def does_not_open(name: str, data: bytes) -> bytes:
    """Only the real engine meets this, so the check before it passes."""
    if name != "app/background.py":
        return data
    return data.replace(b"def announce(self,", b"def announce(self, *_: object) -> None:\n        raise RuntimeError('not today')\n\n    def announce_no(self,")


def title_of(pid: int) -> str:
    import ctypes
    from ctypes import wintypes

    user32, found = ctypes.windll.user32, []  # type: ignore[attr-defined]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
    def visit(hwnd: int, _: int) -> bool:
        owner, text = wintypes.DWORD(), ctypes.create_unicode_buffer(200)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        user32.GetWindowTextW(wintypes.HWND(hwnd), text, 200)
        if owner.value == pid and user32.IsWindowVisible(wintypes.HWND(hwnd)) and text.value.startswith("GoldSeeker"):
            found.append(text.value)
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else ""


def main() -> int:
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]  # the log has Greek in it
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    exe = Path(args[0]) if args else default_exe()
    window_too = "--window" in sys.argv
    data = Path(tempfile.mkdtemp(prefix="gs-inapp-"))
    env = {
        **os.environ, "GOLDSEEKER_DATA_DIR": str(data), "GOLDSEEKER_PORT": str(PORT),
        "GOLDSEEKER_AUTOSTART_NAME": "GoldSeekerTest", "GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED": "false",
        "GOLDSEEKER_UPDATES_API": f"http://127.0.0.1:{SHELF}"}
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", SHELF), Shelf).serve_forever, daemon=True).start()
    http = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", headers={"x-goldseeker-csrf": "1"}, timeout=20, trust_env=False)
    window: subprocess.Popen[bytes] | None = None

    def start_engine() -> None:
        engine = subprocess.Popen([str(exe), "--background"], env=env)
        threading.Thread(target=engine.wait, daemon=True).start()  # or macOS lists it for ever as our ended child

    def version() -> str | None:
        try:
            return str(http.get("/api/health").json()["version"])
        except (httpx.HTTPError, ValueError, KeyError):
            return None

    def engine_pid() -> int:
        """0 while the engine is only just ready."""
        try:
            return int(json.loads((data / "control.json").read_text(encoding="utf-8"))["pid"])
        except (OSError, ValueError):
            return 0

    def view() -> dict[str, Any]:
        r = http.get("/api/updates")
        assert r.status_code == 200, f"signed out by the update: {r.status_code}"
        return dict(r.json())

    def press(expect: str) -> float:
        seen = http.post("/api/updates/check").json()
        assert seen["new"]["version"] == expect and seen["in_app"] and seen["can_install"], seen
        r = http.post("/api/updates/install")
        assert r.status_code == 200, r.text
        return time.monotonic()

    def nothing_closed(what: str) -> None:
        if window is not None:
            assert window.poll() is None, f"the window closed: {what}"

    def goes_in(new: str) -> None:
        old, started = engine_pid(), press(new)
        away = 0.0
        while (now := version()) != new:
            assert time.monotonic() - started < 240, view()
            if now is None and not away:
                away = time.monotonic()
            nothing_closed(new)
            time.sleep(0.1)
        gone = time.monotonic() - away if away else 0.0
        print(f"ok: {new} went in after {time.monotonic() - started:.1f} s; the app did not answer for {gone:.1f} s", flush=True)
        wait("another engine has taken over", lambda: engine_pid() not in (0, old), 30)
        assert http.get("/api/auth/me").json()["username"] == "owner"
        page = http.get("/")
        assert page.status_code == 200 and "GoldSeeker" in page.text
        now_view = view()
        assert now_view["current"] == new and now_view["new"] is None and now_view["work"]["stage"] == "idle"
        assert (data / "app" / new / "files.json").is_file() and not (data / "app" / "trial").exists()
        if window is not None and sys.platform == "win32":
            wait("the same window shows the new version", lambda: title_of(window.pid) == f"GoldSeeker {new}", 30)
        time.sleep(6)
        nothing_closed(new)

    try:
        if window_too:
            window = subprocess.Popen([str(exe)], env=env)
        else:
            start_engine()
        first = wait("the built app answers", version, 180)
        wait("its engine is ready", (data / "control.json").is_file)
        assert http.post("/api/auth/setup", json=OWNER).status_code in (200, 201)
        time.sleep(3)

        ready = the_built_parts()
        number = ready.stem.removeprefix("GoldSeeker-App-")
        if number != first:  # parts of a later version, for a program that is already out: the very file, unchanged
            with zipfile.ZipFile(ready) as z:
                show(number, ready.read_bytes(), z.comment.decode())
            goes_in(number)

        put_on_shelf("0.99.1")
        goes_in("0.99.1")

        put_on_shelf("0.99.2", broken_import)
        pid = engine_pid()
        press("0.99.2")
        wait("a version with a fault is not put in", lambda: view()["work"]["stage"] == "failed", 240)
        assert version() == "0.99.1" and engine_pid() == pid and not (data / "app" / "0.99.2").exists()

        with contextlib.closing(sqlite3.connect(data / "goldseeker.db")) as con:  # Windows: open files stay
            head = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        layout = {"alembic/versions/zz_inapp_test.py": MIGRATION.format(head=head).encode()}
        put_on_shelf("0.99.3", does_not_open, layout)
        press("0.99.3")
        wait("the version that does not open starts", lambda: version() != "0.99.1", 240)
        wait("the version before it came back by itself", lambda: version() == "0.99.1" and view()["refused"] == "0.99.3", 240)
        nothing_closed("the return")
        with contextlib.closing(sqlite3.connect(data / "goldseeker.db")) as con:  # Windows: open files stay
            assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == head
        assert http.post("/api/updates/install").status_code == 409  # it is not offered again

        put_on_shelf("0.99.4", None, layout)
        goes_in("0.99.4")
        assert view()["refused"] is None
        left = sorted(p.name for p in (data / "app").iterdir() if p.is_dir())
        assert left == ["0.99.1", "0.99.4"], left
        assert not any(n.endswith(".exe") for n in asked), "an installer was downloaded"

        if window is not None:
            window.terminate()
        assert subprocess.run([str(exe), "--quit"], env=env, timeout=90, check=False).returncode == 0
        assert version() is None
        start_engine()
        wait("closed and opened again, it is still the new version", lambda: version() == "0.99.4", 120)
        assert subprocess.run([str(exe), "--quit"], env=env, timeout=90, check=False).returncode == 0
        (data / "app" / "0.99.4" / "web" / "404.html").unlink()  # a program that tidies up took a file
        start_engine()
        wait("a version that lost a file repairs itself", lambda: version() == "0.99.4", 120)
        assert http.get("/").status_code == 200
        print("in-app update test passed")
        return 0
    finally:
        if window is not None and window.poll() is None:
            window.terminate()
        subprocess.run([str(exe), "--quit"], env=env, timeout=90, check=False)
        for name in ("goldseeker.log", "app/launcher.log"):
            if (data / name).is_file():
                print(f"--- {name}\n" + (data / name).read_text(encoding="utf-8", errors="replace")[-9000:])
        from smoke_test import startup_entry

        startup_entry("GoldSeekerTest", delete=True)


if __name__ == "__main__":
    raise SystemExit(main())
