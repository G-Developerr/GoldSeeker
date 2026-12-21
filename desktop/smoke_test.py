"""Start the built desktop app and check that the API and the dashboard answer.

Usage: python desktop/smoke_test.py [--window] [path to the GoldSeeker executable]
Uses a temporary data folder and port, never the real ones.
--window opens the real app window (Windows/macOS), checks that the dashboard
loaded in it, and lets the app close it.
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
    print("window test passed")
    return 0


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--window"]
    exe = Path(args[0]) if args else default_exe()
    if "--window" in sys.argv:
        return window_test(exe)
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
