"""Start the built desktop app and check that the API and the dashboard answer.

Usage: python desktop/smoke_test.py [--window] [path to the GoldSeeker executable]
Uses a temporary data folder and port, never the real ones.
--window opens the real app window (Windows/macOS), checks that the dashboard
loaded in it, and lets the app close it. It then checks the background engine: still
working with the window closed, only one of them, start-up entry, --quit. On macOS it
also opens the app a second time the way Finder does, while the engine is running.
--background checks the engine alone (Linux, without a window).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"


def default_exe() -> Path:
    if sys.platform == "darwin":
        return ROOT / "dist" / "GoldSeeker.app" / "Contents" / "MacOS" / "GoldSeeker"
    name = "GoldSeeker.exe" if sys.platform == "win32" else "GoldSeeker"
    return ROOT / "dist" / "GoldSeeker" / name


def get(path: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(BASE + path, timeout=5) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def window_test(exe: Path) -> int:
    data = Path(tempfile.mkdtemp(prefix="gs-window-"))
    env = {
        **os.environ,
        "GOLDSEEKER_DATA_DIR": str(data),
        "GOLDSEEKER_PORT": str(PORT),
        "GOLDSEEKER_WINDOW_SELFTEST": "1",
        "GOLDSEEKER_AUTOSTART_NAME": "GoldSeekerTest",
        "GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED": "false",
    }
    proc = subprocess.run(
        [str(exe)], env=env, stdin=subprocess.DEVNULL, timeout=180, check=False
    )
    log = (data / "goldseeker.log").read_text(encoding="utf-8", errors="replace")
    print(log[-3000:])
    assert proc.returncode == 0, f"app exited with code {proc.returncode}"
    assert "Window self-test: loaded=True title=GoldSeeker" in log, (
        "the window did not load the dashboard"
    )
    assert "falling back to the browser" not in log
    engine_checks(exe, data, env)
    print("window test passed")
    return 0


def answers() -> bool:
    try:
        return get("/api/health")[0] == 200
    except (urllib.error.URLError, OSError):
        return False


def startup_entry(name: str, delete: bool = False) -> str | None:
    if sys.platform != "win32":
        if sys.platform == "darwin":
            file = (
                Path.home() / "Library/LaunchAgents" / f"app.{name.lower()}.engine.plist"
            )
        else:
            config = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
            file = Path(config) / "autostart" / f"{name.lower()}.desktop"
        text = file.read_text(encoding="utf-8") if file.is_file() else None
        if delete:
            file.unlink(missing_ok=True)
        return text
    import winreg

    path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    access = winreg.KEY_READ | winreg.KEY_SET_VALUE
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, access) as key:
        try:
            value = winreg.QueryValueEx(key, name)[0]
        except FileNotFoundError:
            return None
        if delete:
            winreg.DeleteValue(key, name)
        return value


def open_from_finder(exe: Path, data: Path, env: dict[str, str]) -> None:
    """The engine is the same program as the app: macOS must still open a window for the owner."""
    log = data / "goldseeker.log"
    shown = "Window self-test: loaded=True"
    before = log.read_text(encoding="utf-8", errors="replace").count(shown)
    ours = [f"{k}={v}" for k, v in env.items() if k.startswith("GOLDSEEKER_")]
    args = [part for value in ours for part in ("--env", value)]
    subprocess.run(["open", *args, str(exe.parents[2])], timeout=60, check=True)
    deadline = time.monotonic() + 90
    while log.read_text(encoding="utf-8", errors="replace").count(shown) <= before:
        assert time.monotonic() < deadline, "no window when opened again from Finder"
        time.sleep(1)
    time.sleep(5)  # it closes itself
    print("opened again from Finder")


def engine_checks(exe: Path, data: Path, env: dict[str, str]) -> None:
    """The window is closed: the engine must still answer, alone, until --quit."""
    log = data / "goldseeker.log"
    try:
        time.sleep(3)
        assert answers(), "the engine stopped together with the window"
        control = json.loads((data / "control.json").read_text(encoding="utf-8"))
        again = subprocess.run([str(exe), "--background"], env=env, timeout=60, check=False)
        assert again.returncode == 0 and answers()
        now = json.loads((data / "control.json").read_text(encoding="utf-8"))
        assert now["pid"] == control["pid"], "a second engine started"
        text = log.read_text(encoding="utf-8", errors="replace")
        entry = startup_entry(env["GOLDSEEKER_AUTOSTART_NAME"], delete=True)
        assert entry and exe.name in entry and "--background" in entry, entry
        if sys.platform == "win32":
            assert "Tray icon ready" in text, "no icon next to the clock"
        if sys.platform == "darwin":
            open_from_finder(exe, data, env)
    finally:
        started = time.monotonic()
        stop = subprocess.run([str(exe), "--quit"], env=env, timeout=90, check=False)
        print(log.read_text(encoding="utf-8", errors="replace")[-1500:])
    assert stop.returncode == 0, f"--quit: {stop.returncode}"
    assert not answers() and not (data / "control.json").exists()
    print(f"engine test passed (stopped in {time.monotonic() - started:.1f} s)")


def background_test(exe: Path) -> int:
    data = Path(tempfile.mkdtemp(prefix="gs-engine-"))
    env = {
        **os.environ,
        "GOLDSEEKER_DATA_DIR": str(data),
        "GOLDSEEKER_PORT": str(PORT),
        "GOLDSEEKER_AUTOSTART_NAME": "GoldSeekerTest",
        "GOLDSEEKER_BROWSER": "1",
        "BROWSER": "true",
        "GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED": "false",
    }
    opened = subprocess.run([str(exe)], env=env, timeout=120, check=False)
    assert opened.returncode == 0, f"app exited with code {opened.returncode}"
    engine_checks(exe, data, env)
    return 0


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    exe = Path(args[0]) if args else default_exe()
    if "--window" in sys.argv:
        return window_test(exe)
    if "--background" in sys.argv:
        return background_test(exe)
    data = Path(tempfile.mkdtemp(prefix="gs-smoke-"))
    env = {
        **os.environ,
        "GOLDSEEKER_DATA_DIR": str(data),
        "GOLDSEEKER_PORT": str(PORT),
        "GOLDSEEKER_NO_BROWSER": "1",
        "GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED": "false",
    }
    proc = subprocess.Popen([str(exe)], env=env, stdin=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 90
        health = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise SystemExit(f"app exited early with code {proc.returncode}")
            try:
                status, body = get("/api/health")
                if status == 200:
                    health = json.loads(body)
                    break
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(1)
        assert health and health["database"] == "ok", f"health: {health}"
        checks = {
            "/": (200, "GoldSeeker"),
            "/login": (200, "GoldSeeker"),
            "/research": (200, "GoldSeeker"),
            "/api/auth/status": (200, "setup_required"),
            "/does-not-exist": (404, ""),
            "/api/does-not-exist": (404, ""),
            "/..%2F..%2Fencryption.key": (404, ""),
        }
        for path, (want, text) in checks.items():
            status, body = get(path)
            assert status == want, f"{path}: HTTP {status}, expected {want}"
            assert text in body, f"{path}: expected {text!r} in the response"
        assert (data / "goldseeker.db").is_file() and (
            data / "encryption.key"
        ).is_file()
        print("smoke test passed:", health)
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
