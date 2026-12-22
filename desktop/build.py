"""Build the GoldSeeker desktop app for the current operating system.

Usage (from the repository root, with the backend requirements and
desktop/requirements.txt installed, and `npm ci` done in frontend/):

    python desktop/build.py

Result:
  Windows  dist/GoldSeeker-Setup-<version>.exe (installer, needs Inno Setup 6) and a portable zip
  macOS    dist/GoldSeeker.app zipped as dist/GoldSeeker-<version>-macos-<arch>.zip
  Linux    dist/GoldSeeker/ packed as dist/GoldSeeker-<version>-linux-<arch>.tar.gz

Windows and macOS builds open their own window (no console, no browser tab);
the Linux build opens the browser and works in the background.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
DIST = ROOT / "dist"
WINDOWED = sys.platform in ("win32", "darwin")


def app_version() -> str:
    text = (BACKEND / "app" / "api" / "system.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("APP_VERSION not found in backend/app/api/system.py")
    return m.group(1)


def os_label() -> str:
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        machine, machine
    )
    return f"{system}-{arch}"


def build_frontend() -> Path:
    out = FRONTEND / "out"
    shutil.rmtree(out, ignore_errors=True)
    env = {
        **os.environ,
        "GOLDSEEKER_DESKTOP": "1",
        "NEXT_PUBLIC_GOLDSEEKER_DESKTOP": "1",
        "NEXT_TELEMETRY_DISABLED": "1",
    }
    npx = "npx.cmd" if sys.platform == "win32" else "npx"
    subprocess.run([npx, "next", "build"], cwd=FRONTEND, env=env, check=True)
    if not (out / "index.html").is_file():
        raise SystemExit(
            "Static dashboard build did not produce frontend/out/index.html"
        )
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
        "--windowed" if WINDOWED else "--console",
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
        "--add-data",
        f"{BACKEND / 'app' / 'services' / 'agent_nlu_model.json'}{sep}app/services",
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
    icons = ROOT / "desktop" / "icons"
    if sys.platform == "win32":
        args += ["--icon", str(icons / "goldseeker.ico")]
    if sys.platform == "darwin":
        args += ["--icon", str(icons / "goldseeker.icns"), "--osx-bundle-identifier", "app.goldseeker.desktop"]
    args += ["--add-data", f"{icons / 'goldseeker.png'}{sep}icons"]
    args.append(str(ROOT / "desktop" / "launcher.py"))
    subprocess.run(args, cwd=ROOT, check=True)
    app_dir = DIST / "GoldSeeker"
    readme = ROOT / "desktop" / "README-desktop.txt"
    if sys.platform == "darwin":
        shutil.copy(readme, DIST / "ΔΙΑΒΑΣΕ-ΜΕ.txt")
        return DIST / "GoldSeeker.app"
    shutil.copy(readme, app_dir / "ΔΙΑΒΑΣΕ-ΜΕ.txt")
    return app_dir


def find_iscc() -> str | None:
    found = shutil.which("iscc") or shutil.which("ISCC")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base and (Path(base) / "Inno Setup 6" / "ISCC.exe").is_file():
            return str(Path(base) / "Inno Setup 6" / "ISCC.exe")
    return None


def build_installer(version: str, app_dir: Path) -> Path | None:
    iscc = find_iscc()
    if not iscc:
        print(
            "Inno Setup 6 not found: skipping the Windows installer (portable zip only)."
        )
        return None
    subprocess.run(
        [
            iscc,
            f"/DAppVersion={version}",
            f"/DSourceDir={app_dir}",
            f"/DOutputDir={DIST}",
            str(ROOT / "desktop" / "installer.iss"),
        ],
        check=True,
    )
    return DIST / f"GoldSeeker-Setup-{version}.exe"


def main() -> None:
    version = app_version()
    web = build_frontend()
    app_dir = build_app(web)
    kind = "tar.gz" if sys.platform == "linux" else "zip"
    name = DIST / f"GoldSeeker-{version}-{os_label()}.{kind}"
    name.unlink(missing_ok=True)
    if sys.platform == "darwin":
        # ditto keeps symlinks and code signatures inside the .app intact.
        subprocess.run(
            ["ditto", "-c", "-k", "--keepParent", str(app_dir), str(name)], check=True
        )
    elif sys.platform == "linux":
        # Every file manager keeps the "may run" permission of a tar; some lose it from a zip.
        with tarfile.open(name, "w:gz") as tar:
            tar.add(app_dir, app_dir.name)
    else:
        shutil.make_archive(str(name.with_suffix("")), "zip", DIST, app_dir.name)
    print(f"Built {app_dir}\nArchive {name}")
    if sys.platform == "win32":
        setup = build_installer(version, app_dir)
        if setup:
            print(f"Installer {setup}")


if __name__ == "__main__":
    main()
