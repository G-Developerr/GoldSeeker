# ruff: noqa: E501  (Greek messages)
"""The owner's own private GitHub repository that carries the locked copy between computer and phone. Free.

One branch for each writer (`pc`, `phone-<number>`) without history: every write replaces the branch, and a file that did
not change is not sent again, so the repository grows very little. GitHub sees only locked bytes, as text (base64). The app refuses
a repository that is not private. Everything goes to api.github.com and redirects are not followed, so the key cannot
reach another address.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import time
from collections.abc import Iterable
from typing import Any

import httpx

API = "https://api.github.com"
TOKEN_RE = re.compile(r"^github_pat_[A-Za-z0-9_]{20,250}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
FILE = "data.bin"
NOBODY = {"name": "GoldSeeker", "email": "app@goldseeker.invalid"}  # not the name and address of the account
LONGEST = 120.0  # seconds for one answer, however slowly it comes
MOST_BYTES = 110 * 1024 * 1024
AT_ONCE = 4 * 1024 * 1024  # new files in one request


class DataRepoError(Exception):
    """Greek, safe to show."""


class NoAnswer(DataRepoError):
    """It passes by itself: tried again later."""


class Refused(DataRepoError):
    """The key is not accepted for this."""


class NotThere(DataRepoError):
    """A file that was sent once is not in the repository any more."""


def as_text(blob: bytes) -> str:
    return base64.b64encode(blob).decode()


class DataRepo:
    def __init__(self, repo: str, token: str, transport: httpx.BaseTransport | None = None) -> None:
        self.repo = repo
        self.http = httpx.Client(base_url=API, timeout=httpx.Timeout(30, connect=10), transport=transport, follow_redirects=False, headers={
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "GoldSeeker", "Authorization": f"Bearer {token}"})

    def close(self) -> None:
        self.http.close()

    def _call(self, method: str, path: str, missing: bool = False, **kw: Any) -> bytes | None:
        end, body = time.monotonic() + LONGEST, bytearray()
        try:
            with self.http.stream(method, f"/repos/{self.repo}{path}", **kw) as r:
                for part in r.iter_bytes():
                    body += part
                    if len(body) > MOST_BYTES or time.monotonic() > end:
                        raise NoAnswer("Το GitHub απαντά πολύ αργά. Θα ξαναδοκιμάσω μόνο μου.")
        except httpx.HTTPError as e:
            raise NoAnswer("Το GitHub δεν απάντησε. Έλεγξε τη σύνδεση· θα ξαναδοκιμάσω μόνο μου.") from e
        slower = r.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in r.headers or b"rate limit" in bytes(body[:2000]).lower()
        if r.status_code >= 500 or r.status_code == 429 or (r.status_code == 403 and slower):
            raise NoAnswer("Το GitHub είναι απασχολημένο τώρα. Θα ξαναδοκιμάσω μόνο μου.")
        if r.status_code == 401:
            raise Refused("Το κλειδί του GitHub δεν ισχύει ή έληξε. Βάλε καινούριο.")
        if missing and r.status_code in (404, 422):  # 422: a branch to delete that is not there
            return None
        if r.status_code in (301, 302, 307, 308, 403, 404):
            raise Refused(f"Το κλειδί δεν έχει πρόσβαση στο {self.repo}. Θέλει αυτό το αποθετήριο και δικαίωμα Contents: Read and write.")
        if r.status_code == 422 and path == "/git/trees":
            raise NotThere("Το GitHub δεν βρίσκει ένα από τα αρχεία που είχε.")
        if r.status_code not in (200, 201, 204):
            raise DataRepoError(f"Το GitHub δεν το δέχτηκε (σφάλμα {r.status_code}).")
        return bytes(body)

    def _json(self, method: str, path: str, shape: type = dict, **kw: Any) -> Any:
        try:
            d = json.loads(self._call(method, path, **kw) or b"")
        except (ValueError, RecursionError) as e:
            raise NoAnswer("Το GitHub έδωσε απάντηση που δεν διαβάζεται.") from e
        if not isinstance(d, shape):
            raise NoAnswer("Το GitHub έδωσε απάντηση που δεν διαβάζεται.")
        return d

    def check(self) -> None:
        """Private, and the key may write."""
        if self._json("GET", "").get("private") is not True:
            raise Refused(f"Το {self.repo} δεν είναι ιδιωτικό, και δεν στέλνω τίποτα εκεί. Κάν' το πρώτα Private.")

    def heads(self) -> dict[str, str]:
        """Branch -> what it holds now (a number that changes with every write)."""
        rows = self._json("GET", "/git/matching-refs/heads", list)
        return {str(d["ref"]).removeprefix("refs/heads/"): str(d["object"]["sha"]) for d in rows
                if isinstance(d, dict) and isinstance(d.get("ref"), str) and isinstance(d.get("object"), dict) and "sha" in d["object"]}

    def read(self, sha: str) -> bytes | None:
        raw = self._call("GET", f"/contents/{FILE}", missing=True, params={"ref": sha}, headers={"Accept": "application/vnd.github.raw+json"})
        try:
            return base64.b64decode(raw, validate=False) if raw is not None else None
        except binascii.Error:
            return b""  # nothing that this app wrote

    def file(self, sha: str) -> bytes | None:
        """One of the files next to the main one."""
        raw = self._call("GET", f"/git/blobs/{sha}", missing=True, headers={"Accept": "application/vnd.github.raw+json"})
        try:
            return base64.b64decode(raw, validate=False) if raw is not None else None
        except binascii.Error:
            return b""

    # ---- writing: first the files, which no branch shows yet, and then the branch in one step

    def _tree(self, files: list[dict[str, str]]) -> dict[str, Any]:
        return self._json("POST", "/git/trees", json={"tree": [{"mode": "100644", "type": "blob", **f} for f in files]})

    def keep(self, texts: list[str]) -> list[str]:
        """New files. Returns the number that GitHub gave to each: from then on that is enough."""
        out, some = [], []
        for n, text in enumerate(texts):
            some.append({"path": str(n), "content": text})
            if n == len(texts) - 1 or sum(len(x["content"]) for x in some) > AT_ONCE:
                made = {str(e.get("path")): e.get("sha") for e in self._tree(some).get("tree") or [] if isinstance(e, dict)}
                out += [made.get(x["path"]) for x in some]
                some = []
        if not all(isinstance(sha, str) and SHA_RE.match(sha) for sha in out):
            raise NoAnswer("Το GitHub έδωσε απάντηση που δεν διαβάζεται.")
        return out

    def put(self, text: str, others: Iterable[str] = ()) -> str:
        """The number of a new state of a branch: `text` as its main file, next to files that the repository already has."""
        t = self._tree([{"path": FILE, "content": text}, *({"path": sha, "sha": sha} for sha in others)])
        c = self._json("POST", "/git/commits", json={"message": "GoldSeeker", "tree": t.get("sha"), "parents": [], "author": NOBODY, "committer": NOBODY})
        if not isinstance(c.get("sha"), str):
            raise NoAnswer("Το GitHub έδωσε απάντηση που δεν διαβάζεται.")
        return c["sha"]

    def show(self, branch: str, commit: str, there: bool) -> None:
        if there:
            self._json("PATCH", f"/git/refs/heads/{branch}", json={"sha": commit, "force": True})
        else:
            self._json("POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": commit})

    def drop(self, branch: str) -> None:
        self._call("DELETE", f"/git/refs/heads/{branch}", missing=True)
