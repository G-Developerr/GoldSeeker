# ruff: noqa: E501
"""Put a finished Windows installer where the app looks for updates (the GoldSeeker-Updates repository).

    python3 tools/publish_update.py GoldSeeker-Setup-1.2.3.exe ../goldseeker-updates

Only an installer that GitHub built and tested, after its pull request was merged. Writes the files; look at them,
then commit and push there. Nothing of the source code or of the owner goes in.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = """# GoldSeeker: έτοιμες εκδόσεις

Από εδώ παίρνει η εφαρμογή τις ενημερώσεις της, όταν πατάς «Ενημέρωση». Εδώ υπάρχει μόνο το αρχείο εγκατάστασης της
πιο νέας έκδοσης για Windows και το `latest.json`, που λέει ποια είναι και ποιο είναι το αποτύπωμά της (SHA-256).
"""


def what_is_new() -> tuple[str, list[str]]:
    """The version of the top section of the release notes, and its headlines."""
    top = (ROOT / "desktop" / "RELEASE_NOTES.md").read_text(encoding="utf-8").split("\n## ")[0]
    version = re.search(r"\((\d+\.\d+\.\d+)\)", top.splitlines()[0])
    if version is None:
        raise SystemExit("no version in the first line of the release notes")
    return version[1], [t.rstrip(".:") for t in re.findall(r"^- \*\*(.+?)\*\*", top, re.MULTILINE)]


def main() -> int:
    setup, target = Path(sys.argv[1]), Path(sys.argv[2])
    name = re.fullmatch(r"GoldSeeker-Setup-(\d+\.\d+\.\d+)\.exe", setup.name)
    version, notes = what_is_new()
    if name is None or name[1] != version:
        raise SystemExit(f"{setup.name} is not the version of the release notes ({version})")
    if not (target / ".git").exists():
        raise SystemExit(f"{target} is not a checkout")
    data = setup.read_bytes()
    if data[:2] != b"MZ" or len(data) > 100 * 1024 * 1024:
        raise SystemExit("not a Windows program, or more than GitHub gives in one piece")
    for old in target.glob("GoldSeeker-Setup-*.exe"):
        old.unlink()
    shutil.copyfile(setup, target / setup.name)
    latest = {"version": version, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "notes": notes}
    (target / "latest.json").write_text(json.dumps(latest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "README.md").write_text(README, encoding="utf-8")
    print(json.dumps(latest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
