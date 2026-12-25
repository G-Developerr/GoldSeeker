# ruff: noqa: E501
"""Put finished files where the app looks for updates (the GoldSeeker-Updates repository).

    python3 tools/publish_update.py ../goldseeker-updates GoldSeeker-App-1.2.3.zip [GoldSeeker-Setup-1.2.3.exe]
    python3 tools/publish_update.py ../goldseeker-updates --coming 1.2.4   (its tests just started; "none" takes it back)

The zip holds the parts that change with every version and goes in while the app stays open. The installer is needed
only when the program underneath changed too (Python, a library, desktop/launcher.py): without a new one, the zip must
be made for the program of the installer that is already there.

Only files that GitHub built and tested, after their pull request was merged. Writes the files; look at them, then
commit and push there. Nothing of the owner goes in.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
MOST = 100 * 1024 * 1024  # what GitHub gives in one piece
README = """# GoldSeeker: έτοιμες εκδόσεις

Από εδώ παίρνει η εφαρμογή τις ενημερώσεις της, όταν πατάς «Reload». Το `GoldSeeker-App-….zip` είναι μόνο όσα αλλάζουν
και μπαίνει χωρίς να κλείσει τίποτα. Το `GoldSeeker-Setup-….exe` είναι ολόκληρη η εγκατάσταση για Windows. Το
`latest.json` λέει ποια είναι η πιο νέα έκδοση και το αποτύπωμα κάθε αρχείου (SHA-256).
"""


def what_is_new() -> tuple[str, list[str]]:
    """The version of the top section of the release notes, and its headlines."""
    top = (ROOT / "desktop" / "RELEASE_NOTES.md").read_text(encoding="utf-8").split("\n## ")[0]
    version = re.search(r"\((\d+\.\d+\.\d+)\)", top.splitlines()[0])
    if version is None:
        raise SystemExit("no version in the first line of the release notes")
    return version[1], [t.rstrip(".:") for t in re.findall(r"^- \*\*(.+?)\*\*", top, re.MULTILINE)]


def put(file: Path, target: Path, kind: str, version: str, notes: list[str]) -> dict[str, Any]:
    if file.name != kind.format(version):
        raise SystemExit(f"{file.name} is not the version of the release notes ({version})")
    if file.stat().st_size > MOST:
        raise SystemExit(f"{file.name}: more than GitHub gives in one piece")
    for old in target.glob(kind.format("*")):
        old.unlink()
    shutil.copyfile(file, target / file.name)
    data = file.read_bytes()
    return {"version": version, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "notes": notes}


def say_coming(target: Path, version: str) -> int:
    """Only a line for the screen: nothing new can be downloaded because of it."""
    file = target / "latest.json"
    latest = json.loads(file.read_text(encoding="utf-8"))
    latest.pop("coming", None)
    if version != "none":
        if not re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", version):
            raise SystemExit("not a version")
        latest["coming"] = {"version": version, "since": datetime.now(UTC).isoformat(timespec="seconds")}
    file.write_text(json.dumps(latest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


def main() -> int:
    if sys.argv[2] == "--coming":
        return say_coming(Path(sys.argv[1]), sys.argv[3])
    target, app = Path(sys.argv[1]), Path(sys.argv[2])
    setup = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    version, notes = what_is_new()
    if not (target / ".git").exists():
        raise SystemExit(f"{target} is not a checkout")
    with zipfile.ZipFile(app) as z:
        base = z.comment.decode("ascii")
        inside = re.search(r'^APP_VERSION = "(.+)"', z.read("app/api/system.py").decode(), re.MULTILINE)
    if not re.fullmatch(r"[0-9a-f]{64}", base) or inside is None or inside[1] != version:
        raise SystemExit(f"{app.name} was not made by desktop/build.py for {version}")
    kept: dict[str, Any] = {}
    if setup is None:
        kept = json.loads((target / "latest.json").read_text(encoding="utf-8"))
        if kept.get("app", {}).get("base") != base:
            raise SystemExit("the program underneath changed: the installer is needed too")
    elif setup.read_bytes()[:2] != b"MZ":
        raise SystemExit("not a Windows program")
    latest = put(setup, target, "GoldSeeker-Setup-{}.exe", version, notes) if setup else kept
    latest.pop("coming", None)  # it is out
    latest["app"] = {**put(app, target, "GoldSeeker-App-{}.zip", version, notes), "base": base}
    (target / "latest.json").write_text(json.dumps(latest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "README.md").write_text(README, encoding="utf-8")
    print(json.dumps(latest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
