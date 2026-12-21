"""Build the GoldSeeker desktop app for the current operating system.

Usage (from the repository root, with the backend requirements and
desktop/requirements.txt installed, and `npm ci` done in frontend/):

    python desktop/build.py

Result: dist/GoldSeeker/ (the app folder) and dist/GoldSeeker-<version>-<os>.zip
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
DIST = ROOT / "dist"


def app_version() -> str:
    text = (BACKEND / "app" / "api" / "system.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("APP_VERSION not found in backend/app/api/system.py")
    return m.group(1)


def os_label() -> str:
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine, machine)
    return f"{system}-{arch}"


def build_frontend() -> Path:
    out = FRONTEND / "out"
    shutil.rmtree(out, ignore_errors=True)
    env = {**os.environ, "GOLDSEEKER_DESKTOP": "1", "NEXT_TELEMETRY_DISABLED": "1"}
    npx = "npx.cmd" if sys.platform == "win32" else "npx"
    subprocess.run([npx, "next", "build"], cwd=FRONTEND, env=env, check=True)
    if not (out / "index.html").is_file():
        raise SystemExit("Static dashboard build did not produce frontend/out/index.html")
    return out


def build_app(web: Path) -> Path:
    sep = os.pathsep
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--console",
        "--name",
        "GoldSeeker",
        "--distpath",
        str(DIST),
        "--workpath",
        str(ROOT / "build" / "pyinstaller"),
        "--specpath",
        str(ROOT / "build"),
        "--paths",
        str(BACKEND),
        "--add-data",
        f"{web}{sep}web",
        "--add-data",
        f"{BACKEND / 'alembic'}{sep}alembic",
        "--collect-submodules",
        "app",
        "--collect-submodules",
        "uvicorn",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "tkinter",
        # The desktop app uses SQLite; the PostgreSQL driver is only for the server install.
        "--exclude-module",
        "psycopg",
        "--exclude-module",
        "psycopg_binary",
    ]
    icon = FRONTEND / "src" / "app" / "favicon.ico"
    if sys.platform == "win32" and icon.is_file():
        args += ["--icon", str(icon)]
    args.append(str(ROOT / "desktop" / "launcher.py"))
    subprocess.run(args, cwd=ROOT, check=True)
    app_dir = DIST / "GoldSeeker"
    shutil.copy(ROOT / "desktop" / "README-desktop.txt", app_dir / "ΔΙΑΒΑΣΕ-ΜΕ.txt")
    return app_dir


def main() -> None:
    version = app_version()
    web = build_frontend()
    app_dir = build_app(web)
    name = DIST / f"GoldSeeker-{version}-{os_label()}.zip"
    name.unlink(missing_ok=True)
    if sys.platform == "darwin":
        # ditto keeps symlinks and code signatures inside the bundle intact.
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app_dir), str(name)], check=True)
        archive = str(name)
    else:
        archive = shutil.make_archive(str(name.with_suffix("")), "zip", DIST, app_dir.name)
    print(f"Built {app_dir}\nArchive {archive}")


if __name__ == "__main__":
    main()
