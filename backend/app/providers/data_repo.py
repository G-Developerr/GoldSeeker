# ruff: noqa: E501  (Greek messages)
"""The owner's own private GitHub repository that carries the locked copy between computer and phone. Free.

One branch for each writer (`pc`, `phone-<number>`), with one file in it and no history: every write replaces the
branch, so the repository does not grow. GitHub sees only locked bytes. The app refuses a repository that is not
private. Everything goes to api.github.com and redirects are not followed, so the key cannot reach another address.
"""

from __future__ import annotations

import base64
import re
from typing import Any

import httpx

API = "https://api.github.com"
TOKEN_RE = re.compile(r"^github_pat_[A-Za-z0-9_]{20,250}$")
FILE = "data.bin"
NOBODY = {"name": "GoldSeeker", "email": "app@goldseeker.invalid"}  # not the name and address of the account


class DataRepoError(Exception):
    """Greek, safe to show."""


class NoAnswer(DataRepoError):
    """It passes by itself: tried again later."""


class Refused(DataRepoError):
    """The key is not accepted for this."""


class DataRepo:
    def __init__(self, repo: str, token: str, transport: httpx.BaseTransport | None = None) -> None:
        self.repo = repo
        self.http = httpx.Client(base_url=API, timeout=60, transport=transport, follow_redirects=False, headers={
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "GoldSeeker", "Authorization": f"Bearer {token}"})

    def close(self) -> None:
        self.http.close()

    def _call(self, method: str, path: str, missing: bool = False, **kw: Any) -> httpx.Response | None:
        try:
            r = self.http.request(method, f"/repos/{self.repo}{path}", **kw)
        except httpx.HTTPError as e:
            raise NoAnswer("Το GitHub δεν απάντησε. Έλεγξε τη σύνδεση· θα ξαναδοκιμάσω μόνο μου.") from e
        if r.status_code >= 500 or r.status_code == 429 or (r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
            raise NoAnswer("Το GitHub είναι απασχολημένο τώρα. Θα ξαναδοκιμάσω μόνο μου.")
        if r.status_code == 401:
            raise Refused("Το κλειδί του GitHub δεν ισχύει ή έληξε. Βάλε καινούριο.")
        if missing and r.status_code in (404, 422):  # 422: a branch to delete that is not there
            return None
        if r.status_code in (301, 302, 307, 308, 403, 404):
            raise Refused(f"Το κλειδί δεν έχει πρόσβαση στο {self.repo}. Θέλει αυτό το αποθετήριο και δικαίωμα Contents: Read and write.")
        if r.status_code not in (200, 201, 204):
            raise DataRepoError(f"Το GitHub δεν το δέχτηκε (σφάλμα {r.status_code}).")
        return r

    def _json(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        r = self._call(method, path, **kw)
        try:
            d = r.json() if r is not None else None
        except ValueError as e:
            raise NoAnswer("Το GitHub έδωσε απάντηση που δεν διαβάζεται.") from e
        if not isinstance(d, dict):
            raise NoAnswer("Το GitHub έδωσε απάντηση που δεν διαβάζεται.")
        return d

    def check(self) -> None:
        """Private, and the key may write."""
        if self._json("GET", "").get("private") is not True:
            raise Refused(f"Το {self.repo} δεν είναι ιδιωτικό, και δεν στέλνω τίποτα εκεί. Κάν' το πρώτα Private.")

    def heads(self) -> dict[str, str]:
        """Branch -> what it holds now (a number that changes with every write)."""
        r = self._call("GET", "/git/matching-refs/heads")
        rows = r.json() if r is not None else []
        return {str(d["ref"]).removeprefix("refs/heads/"): str(d["object"]["sha"]) for d in rows if isinstance(d, dict) and isinstance(d.get("object"), dict)}

    def read(self, sha: str) -> bytes | None:
        r = self._call("GET", f"/contents/{FILE}", missing=True, params={"ref": sha}, headers={"Accept": "application/vnd.github.raw+json"})
        return r.content if r is not None else None

    def write(self, branch: str, blob: bytes, there: bool) -> str:
        b = self._json("POST", "/git/blobs", json={"content": base64.b64encode(blob).decode(), "encoding": "base64"})
        t = self._json("POST", "/git/trees", json={"tree": [{"path": FILE, "mode": "100644", "type": "blob", "sha": b["sha"]}]})
        c = self._json("POST", "/git/commits", json={"message": "GoldSeeker", "tree": t["sha"], "parents": [], "author": NOBODY, "committer": NOBODY})
        if there:
            self._json("PATCH", f"/git/refs/heads/{branch}", json={"sha": c["sha"], "force": True})
        else:
            self._json("POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": c["sha"]})
        return str(c["sha"])

    def drop(self, branch: str) -> None:
        self._call("DELETE", f"/git/refs/heads/{branch}", missing=True)
