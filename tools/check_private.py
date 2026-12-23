# ruff: noqa: E501, S603, S607  (runs git from the PATH, with fixed arguments)
"""Refuses personal details in what is published: run by CI on every pull request.

Usage: python tools/check_private.py [base commit] [head commit]
* files: a personal mailbox, a Greek phone number, the home folder of a computer
* commits after the base: an author or committer that is not a no-reply address
Prints where, never the value itself, because the log is public too.
"""

from __future__ import annotations

import re
import subprocess
import sys

MAILBOX = r"[\w.+-]+@(?:gmail|googlemail|hotmail|outlook|live|yahoo|icloud|me|proton(?:mail)?)\.(?:com|gr|me)"
PRIVATE = {
    "personal email": re.compile(MAILBOX, re.IGNORECASE | re.ASCII),
    "phone number": re.compile(r"(?<![\d.])(?:(?:\+|00)30[ -]?)?69(?:[ -]?\d){8}(?![\d.])"),
    "home folder": re.compile(r"(?:/Users/|/home/|C:\\Users\\)(?!user\b|runner\b|someone\b|<|\{|\$|you\b)[A-Za-z][\w.-]+", re.IGNORECASE),
}  # fmt: skip
NOREPLY = re.compile(r"^(?:noreply@(?:anthropic|github)\.com|.+@users\.noreply\.github\.com)$")
BINARY = (".png", ".ico", ".icns", ".woff2", ".lock", "package-lock.json")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True, encoding="utf-8").stdout


def in_text(text: str) -> list[tuple[int, str]]:
    return [(n, what) for n, line in enumerate(text.splitlines(), 1) for what, p in PRIVATE.items() if p.search(line)]


def main() -> int:
    found = []
    for name in git("ls-files", "-z").split("\0"):
        if not name or name.endswith(BINARY):
            continue
        try:
            text = open(name, encoding="utf-8").read()  # noqa: SIM115
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        found += [f"{name}:{n}: {what}" for n, what in in_text(text)]
    if len(sys.argv) > 1:
        head = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
        for row in git("log", "--format=%h%x09%ae%x09%ce", f"{sys.argv[1]}..{head}").splitlines():
            commit, *people = row.split("\t")
            if not all(NOREPLY.match(p) for p in people):
                found.append(f"commit {commit}: the author's personal email would be published")
    print("\n".join(found) or "Nothing personal found.")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
