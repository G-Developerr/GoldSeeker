# ruff: noqa: E501  (Greek messages)
"""The repository with the finished installers: `latest.json` and the file it names. Read only, free.

Everything goes through api.github.com and redirects are not followed, so the owner's key (needed only while that
repository is private) cannot reach another address.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import httpx

API = "https://api.github.com"
VERSION_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
MOST_BYTES = 100 * 1024 * 1024  # what GitHub gives in one piece
MANIFEST_BYTES = 64 * 1024


class UpdatesError(Exception):
    """Greek, safe to show."""


class NeedsKey(UpdatesError):
    """The repository is private, and there is no key or it is no longer accepted."""


@dataclass(frozen=True)
class Latest:
    version: str
    file: str
    sha256: str
    size: int
    notes: tuple[str, ...]


def read_manifest(raw: bytes) -> Latest:
    """Third-party data: every field is checked, and the name of the file follows from the version."""
    try:
        d: Any = json.loads(raw)
        version, sha, size = d["version"], d["sha256"], d["size"]
        notes = d.get("notes") or []
        ok = (isinstance(version, str) and VERSION_RE.match(version) and isinstance(sha, str) and SHA_RE.match(sha)
              and type(size) is int and 0 < size <= MOST_BYTES and isinstance(notes, list))
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise UpdatesError("Ο κατάλογος των εκδόσεων δεν διαβάζεται.") from e
    if not ok:
        raise UpdatesError("Ο κατάλογος των εκδόσεων δεν διαβάζεται.")
    lines = tuple(n.strip()[:300] for n in notes[:12] if isinstance(n, str) and n.strip())
    return Latest(version, f"GoldSeeker-Setup-{version}.exe", sha, size, lines)


class UpdatesRepo:
    def __init__(self, repo: str, token: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        self.repo, self.has_key = repo, bool(token)
        headers = {"Accept": "application/vnd.github.raw+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "GoldSeeker"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.http = httpx.Client(base_url=API, headers=headers, timeout=30, transport=transport, follow_redirects=False)

    def close(self) -> None:
        self.http.close()

    @contextmanager
    def _open(self, path: str) -> Iterator[httpx.Response]:
        try:
            with self.http.stream("GET", f"/repos/{self.repo}/contents/{path}") as r:
                self._check(r)
                yield r
        except httpx.HTTPError as e:
            raise UpdatesError("Το GitHub δεν απάντησε. Έλεγξε τη σύνδεση και δοκίμασε ξανά.") from e

    def _check(self, r: httpx.Response) -> None:
        if r.status_code == 200:
            return
        if r.status_code == 429 or r.status_code >= 500 or (r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
            raise UpdatesError("Το GitHub είναι απασχολημένο τώρα. Δοκίμασε ξανά σε λίγο.")
        if r.status_code == 401 or (self.has_key and r.status_code in (403, 404)):
            raise NeedsKey("Το κλειδί για τις ενημερώσεις δεν ισχύει, έληξε ή δεν βλέπει το GoldSeeker-Updates. Βάλε καινούριο.")
        if r.status_code in (403, 404):  # GitHub answers "not found" for what is private
            raise NeedsKey("Οι νέες εκδόσεις είναι σε ιδιωτικό χώρο. Βάλε το κλειδί ανάγνωσης για να τις βλέπω.")
        raise UpdatesError(f"Το GitHub έδωσε απάντηση που δεν περίμενα ({r.status_code}).")

    def latest(self) -> Latest:
        raw = b""
        with self._open("latest.json") as r:
            for part in r.iter_bytes():
                raw += part
                if len(raw) > MANIFEST_BYTES:
                    raise UpdatesError("Ο κατάλογος των εκδόσεων δεν διαβάζεται.")
        return read_manifest(raw)

    def download(self, found: Latest) -> Iterator[bytes]:
        with self._open(found.file) as r:
            yield from r.iter_bytes(256 * 1024)
