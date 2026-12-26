"""Puts a tested page of the phone (phone/build.py) in the public repository that serves it.

    python tools/publish_phone.py <folder of the page> <local copy of GoldSeeker-iPhone>

Writes two branches there without history: `gh-pages` (the app) and `main` (what the app is, and the copy of the
public sources). Pushing is a separate step, printed at the end. Refuses a page with anything that is not the program.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WHO = ["-c", "user.name=GoldSeeker", "-c", "user.email=app@goldseeker.invalid"]
KNOWN = {".html", ".txt", ".js", ".mjs", ".css", ".png", ".ico", ".svg", ".woff2", ".webmanifest", ".json", ".wasm", ".whl", ".zip", ".py"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def check(site: Path) -> str:
    listed = json.loads((site / "files.json").read_text("utf-8"))
    found = {f.relative_to(site).as_posix() for f in site.rglob("*") if f.is_file()} - {"files.json", "sw.js", ".nojekyll"}
    if found != set(listed["files"]):
        sys.exit(f"The list and the folder differ: {sorted(found ^ set(listed['files']))[:5]}")
    for name, f in listed["files"].items():
        body = (site / name).read_bytes()
        if hashlib.sha256(body).hexdigest() != f["hash"]:
            sys.exit(f"{name} was changed after it was built")
        if Path(name).suffix not in KNOWN:
            sys.exit(f"{name}: what is this?")
        if re.search(rb"github_pat_[A-Za-z0-9]{10}|ghp_[A-Za-z0-9]{20}|sk-ant-[a-z0-9]{5}", body):
            sys.exit(f"{name} has a key in it")
    if listed["version"] not in (site / "sw.js").read_text("utf-8"):
        sys.exit("sw.js is of another version")
    return listed["version"]


def branch(repo: Path, name: str, message: str, fill) -> None:
    """The files of `fill` as the only commit of `name`. The folder is made only for this."""
    work = repo.with_name(f"{repo.name}-{name}")
    if work.exists():
        sys.exit(f"{work} is in the way")
    work.mkdir()
    try:
        fill(work)
        git(repo, f"--work-tree={work}", "read-tree", "--empty")
        git(repo, f"--work-tree={work}", "add", "-A", "-f")
        tree = git(repo, "write-tree")
        sha = git(repo, *WHO, "commit-tree", tree, "-m", message)
        git(repo, "update-ref", f"refs/heads/publish/{name}", sha)
        git(repo, "read-tree", "--empty")
    finally:
        shutil.rmtree(work)
    print(f"git -C {repo} push -f origin publish/{name}:refs/heads/{name}")


def about(work: Path) -> None:
    here = ROOT / "phone"
    shutil.copyfile(here / "site" / "README.md", work / "README.md")
    shutil.copyfile(here / "mirror.py", work / "mirror.py")
    (work / ".github" / "workflows").mkdir(parents=True)
    shutil.copyfile(here / "site" / "mirror.yml", work / ".github" / "workflows" / "mirror.yml")


def main() -> None:
    site, repo = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    version = check(site)
    branch(repo, "main", "GoldSeeker για iPhone", about)  # first: in an empty repository the first branch becomes the default one, whose workflow runs
    branch(repo, "gh-pages", f"GoldSeeker {version}", lambda work: shutil.copytree(site, work, dirs_exist_ok=True))


if __name__ == "__main__":
    main()
