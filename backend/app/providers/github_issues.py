# ruff: noqa: E501  (Greek messages)
"""The owner's requests as issues in the app's own GitHub repository. Free.

Used only for what the owner sends. The key is theirs, limited by them to this repository's issues. Answers are
third-party text: shown as text, never followed.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

API = "https://api.github.com"
TOKEN_RE = re.compile(r"^github_pat_[A-Za-z0-9_]{20,250}$")
LABEL = "from-app"


class IssuesError(Exception):
    """Greek, safe to show."""


class IssuesUnavailable(IssuesError):
    """No answer: it may or may not have arrived."""


class IssuesRefused(IssuesError):
    """The key is good, but it may not touch the issues of this repository."""


class Issues:
    def __init__(self, repo: str, token: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        self.repo = repo
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "GoldSeeker"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        # Redirects are not followed: the key goes to api.github.com only.
        self.http = httpx.Client(base_url=API, headers=headers, timeout=15, transport=transport, follow_redirects=False)

    def close(self) -> None:
        self.http.close()

    def _call(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self.http.request(method, f"/repos/{self.repo}{path}", **kw)
        except httpx.HTTPError as e:
            raise IssuesUnavailable("Το GitHub δεν απάντησε. Έλεγξε τη σύνδεση και δοκίμασε ξανά.") from e
        if r.status_code >= 500 or r.status_code == 429 or (r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
            raise IssuesUnavailable("Το GitHub είναι απασχολημένο τώρα. Δοκίμασε ξανά σε λίγο.")
        if r.status_code == 401:
            raise IssuesError("Το κλειδί του GitHub δεν ισχύει ή έληξε. Βάλε καινούριο.")
        if r.status_code in (301, 302, 307, 308, 403, 404):
            raise IssuesRefused("Το κλειδί δεν έχει πρόσβαση στα Issues του GoldSeeker. Θέλει το αποθετήριο GoldSeeker και δικαίωμα Issues: Read and write.")
        if r.status_code not in (200, 201):
            raise IssuesError(f"Το GitHub δεν το δέχτηκε (σφάλμα {r.status_code}).")
        try:
            return r.json()
        except ValueError as e:
            raise IssuesUnavailable("Το GitHub έδωσε απάντηση που δεν διαβάζεται.") from e

    def repository(self) -> dict[str, Any]:
        d = self._call("GET", "")
        return d if isinstance(d, dict) else {}

    def create(self, title: str, body: str) -> int:
        d = self._call("POST", "/issues", json={"title": title, "body": body, "labels": [LABEL]})
        if not isinstance(d, dict) or not isinstance(d.get("number"), int):
            raise IssuesUnavailable("Το GitHub έδωσε απάντηση που δεν διαβάζεται.")
        return d["number"]

    def find(self, marker: str) -> int | None:
        """The issue whose text carries this mark, among the newest."""
        rows = self._call("GET", "/issues", params={"state": "all", "per_page": 50, "sort": "created", "direction": "desc"})
        for d in rows if isinstance(rows, list) else []:
            if isinstance(d, dict) and marker in str(d.get("body") or "") and isinstance(d.get("number"), int):
                return d["number"]
        return None

    def get(self, number: int) -> dict[str, Any]:
        d = self._call("GET", f"/issues/{number}")
        return d if isinstance(d, dict) else {}

    def comments(self, number: int) -> list[dict[str, Any]]:
        rows = self._call("GET", f"/issues/{number}/comments", params={"per_page": 100})
        return [d for d in rows if isinstance(d, dict)] if isinstance(rows, list) else []
