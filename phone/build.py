"""Builds the page that the owner opens once on the iPhone and then has as an app: the whole of GoldSeeker, without a
server. The result is plain files for a free static host (GitHub Pages). It holds the program only, never data.

    python phone/build.py <output folder> [--base /GoldSeeker-iPhone] [--pyodide <downloaded archive>]

What goes in: the same frontend and the same backend that run on the computer, and Python for browsers (Pyodide,
pinned below by its hash). Checked before anything is written: no file of the owner, no key, no address.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
PYODIDE = "314.0.8"
PYODIDE_URL = f"https://github.com/pyodide/pyodide/releases/download/{PYODIDE}/pyodide-{PYODIDE}.tar.bz2"
PYODIDE_SHA256 = "ce4ac9b450c22b1cee278ddda7c12ee5b83acb1f967d0675fff189be6739e574"
ENGINE = ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]
PACKAGES = ["fastapi", "sqlalchemy", "cryptography", "argon2-cffi", "httpx", "jiter", "markupsafe", "tzdata", "pydantic"]  # as in worker.js
PURE = ["defusedxml", "dotenv", "pydantic_settings", "pyotp", "python_multipart", "qrcode"]  # from this Python: no compiled parts
NOT_THERE = re.compile(r"(^|/)(tests?|testing|__pycache__)(/|$)|\.pyc$")
TYPES = {".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".whl": "application/zip", ".html": "text/html; charset=utf-8",
         ".txt": "text/plain; charset=utf-8", ".webmanifest": "application/manifest+json", ".py": "text/plain; charset=utf-8", ".css": "text/css", ".json": "application/json"}  # fmt: skip
CONNECT = "https://api.github.com"  # what the page itself reads; the engine has its own list (boot.py)
POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    f"img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self' {CONNECT}; worker-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'"
)


def pyodide(archive: Path | None) -> Path:
    if archive is None:
        archive = ROOT / "build" / f"pyodide-{PYODIDE}.tar.bz2"
        if not archive.is_file():
            archive.parent.mkdir(exist_ok=True)
            print("Downloading Pyodide")
            with urllib.request.urlopen(PYODIDE_URL) as r, archive.open("wb") as f:
                shutil.copyfileobj(r, f)
    h = hashlib.sha256()
    with archive.open("rb") as f:
        while part := f.read(1 << 20):
            h.update(part)
    if h.hexdigest() != PYODIDE_SHA256:
        sys.exit(f"{archive} is not the expected Pyodide")
    return archive


def unpacked(archive: Path, wanted: Callable[[str], bool]) -> Iterator[tuple[str, bytes]]:
    with tarfile.open(archive, "r|bz2") as tar:
        for m in tar:
            if m.isfile() and wanted(name := m.name.removeprefix("pyodide/")):
                yield name, tar.extractfile(m).read()  # type: ignore[union-attr]


def ready(engine: Path, archives: dict[Path, str]) -> None:
    subprocess.run(["node", str(HERE / "ready.mjs"), str(engine), *(f"{f}={root}" for f, root in archives.items())], check=True)


def engine(archive: Path | None, out: Path) -> None:
    kept = ROOT / "build" / f"pyodide-{PYODIDE}-ready"  # taken out of the big archive once
    if not (kept / "ready").is_file():
        archive = pyodide(archive)
        kept.mkdir(parents=True, exist_ok=True)
        # Read from the start to the end: going back in such an archive means unpacking it again.
        lock = json.loads(next(body for name, body in unpacked(archive, lambda name: name == "pyodide-lock.json")))
        names, todo = set(), list(PACKAGES)
        while todo:
            p = lock["packages"][todo.pop().lower().replace("_", "-")]
            if p["file_name"] not in names:
                names.add(p["file_name"])
                todo += p["depends"]
        wanted = {*ENGINE, *names}
        for name, body in unpacked(archive, wanted.__contains__):
            (kept / name).write_bytes(body)
        if missing := wanted - {f.name for f in kept.iterdir()}:
            sys.exit(f"Not in the archive: {missing}")
        lock["packages"] = {k: p for k, p in lock["packages"].items() if p["file_name"] in names}
        ready(kept, {kept / "python_stdlib.zip": "/lib/python314.zip"} | {kept / n: "/lib/python3.14/site-packages" for n in sorted(names)})
        for p in lock["packages"].values():
            p["sha256"] = hashlib.sha256((kept / p["file_name"]).read_bytes()).hexdigest()
        (kept / "pyodide-lock.json").write_text(json.dumps(lock, sort_keys=True), "utf-8")
        (kept / "ready").touch()
    for f in kept.iterdir():
        if f.name != "ready":
            shutil.copyfile(f, out / f.name)


def program() -> bytes:
    """The backend and the few pure packages Pyodide does not have. The same files give the same bytes. Only what git knows:
    the result is public, and a folder may also hold something of the owner."""
    files: dict[str, bytes] = {}
    for name in subprocess.run(["git", "ls-files", "-z", "app"], cwd=ROOT / "backend", check=True, capture_output=True, text=True).stdout.split("\0"):
        if name and not NOT_THERE.search(name):
            files[f"src/{name}"] = (ROOT / "backend" / name).read_bytes()
    for package in PURE:
        spec = importlib.util.find_spec(package)
        if spec is None or not spec.origin:
            sys.exit(f"{package} is missing: use the backend's Python")
        folder = Path(spec.origin).parent
        for f in sorted(folder.rglob("*.py")):
            name = f"{package}/{f.relative_to(folder).as_posix()}"
            if not NOT_THERE.search(name):
                files[f"lib/{name}"] = f.read_bytes()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, data in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)
    return out.getvalue()


def frontend(base: str, out: Path) -> None:
    """Built where every build goes, and moved away: the computer's pages, if they are there, stay as they were."""
    env = {**os.environ, "GOLDSEEKER_DESKTOP": "1", "NEXT_PUBLIC_GOLDSEEKER_DESKTOP": "1", "NEXT_PUBLIC_GOLDSEEKER_PHONE": "1",
           "NEXT_PUBLIC_GOLDSEEKER_BASE": base, "NEXT_TELEMETRY_DISABLED": "1"}  # fmt: skip
    made, computers = ROOT / "frontend" / "out", ROOT / "frontend" / "out.computer"
    if made.is_dir():
        made.rename(computers)
    try:
        subprocess.run(["npm", "run", "build"], cwd=ROOT / "frontend", env=env, check=True)
        shutil.move(made, out)
    finally:
        if computers.is_dir():
            shutil.rmtree(made, ignore_errors=True)
            computers.rename(made)


def pages(site: Path, base: str) -> None:
    for f in site.rglob("*.html"):
        text = f.read_text("utf-8")
        f.write_text(text.replace("<head>", f'<head><meta http-equiv="Content-Security-Policy" content="{POLICY}">', 1), "utf-8")
    m = json.loads((site / "manifest.webmanifest").read_text("utf-8"))
    m.update(id=f"{base}/", start_url=f"{base}/", scope=f"{base}/", description="Έρευνα κρυπτονομισμάτων και τα οικονομικά σου, στο κινητό σου")
    for icon in m["icons"]:
        icon["src"] = base + icon["src"]
    for s in m["shortcuts"]:
        s["url"] = base + s["url"]
    (site / "manifest.webmanifest").write_text(json.dumps(m, ensure_ascii=False, indent=2), "utf-8")
    for name in ("offline.html", "sw.js"):
        (site / name).unlink(missing_ok=True)
    (site / ".nojekyll").touch()


def hosts() -> str:
    """Every address that boot.py asks. The engine can reach no other."""
    boot = (HERE / "boot.py").read_text("utf-8")
    listed = re.search(r"^OPEN = \{(.*?)^\}", boot, re.MULTILINE | re.DOTALL)
    mirror = re.search(r'^MIRROR = "(https://[^/"]+)/', boot, re.MULTILINE)
    assert listed and mirror
    return " ".join([*(f"https://{h}" for h in re.findall(r'"([\w.-]+)"', listed[1])), mirror[1]])


def finish(site: Path, version: str) -> None:
    files = {}
    for f in sorted(site.rglob("*")):
        name = f.relative_to(site).as_posix()
        if f.is_file() and name not in (".nojekyll", "files.json", "sw.js"):
            body = f.read_bytes()
            kind = TYPES.get(f.suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"
            files[name] = {"size": len(body), "hash": hashlib.sha256(body).hexdigest(), "type": kind}
    mark = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:10]
    whole = f"{version}-{mark}"
    (site / "files.json").write_text(json.dumps({"version": whole, "files": files}, separators=(",", ":")), "utf-8")
    (site / "sw.js").write_text((HERE / "sw.js").read_text("utf-8").replace("__VERSION__", whole).replace("__HOSTS__", hosts()), "utf-8")
    print(f"{whole}: {len(files)} files, {sum(f['size'] for f in files.values()) / 1e6:.1f} MB")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--base", default="/GoldSeeker-iPhone")
    p.add_argument("--pyodide", type=Path)
    a = p.parse_args()
    if a.out.exists():
        sys.exit(f"{a.out} exists already")
    version = re.search(r'^APP_VERSION = "([\d.]+)"', (ROOT / "backend/app/api/system.py").read_text("utf-8"), re.MULTILINE)[1]  # type: ignore[index]
    frontend(a.base, a.out)
    pages(a.out, a.base)
    inside = a.out / "engine"
    inside.mkdir()
    engine(a.pyodide, inside)
    (inside / "goldseeker.zip").write_bytes(program())
    ready(inside, {inside / "goldseeker.zip": "/gs"})
    for name in ("boot.py", "worker.js"):
        shutil.copyfile(HERE / name, inside / name)
    finish(a.out, version)


if __name__ == "__main__":
    main()
