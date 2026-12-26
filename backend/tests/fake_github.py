# ruff: noqa: E501
"""GitHub as the link between computer and phone sees it: the few calls it makes, kept in memory."""

from __future__ import annotations

import hashlib
import json
import re

import httpx

TOKEN = "github_pat_" + "A1b2C3d4" * 6  # noqa: S105 - made up
REPO = "G-Developerr/GoldSeeker-Data"


class FakeGitHub:
    def __init__(self, private: bool = True) -> None:
        self.private, self.token, self.down = private, TOKEN, False
        self.blobs: dict[str, bytes] = {}
        self.trees: dict[str, dict[str, str]] = {}  # number -> path -> number of the blob
        self.commits: dict[str, dict] = {}
        self.refs: dict[str, str] = {"main": "0" * 40}
        self.seen: list[tuple[str, str]] = []
        self.sent = 0  # bytes of files that came in

    @staticmethod
    def number(kind: str, raw: bytes) -> str:
        return hashlib.sha1(f"{kind} {len(raw)}\0".encode() + raw).hexdigest()  # noqa: S324 - git's own rule

    def files(self, branch: str) -> dict[str, str]:
        return self.trees[self.commits[self.refs[branch]]["tree"]]

    def lose(self) -> None:
        """What no branch shows is thrown away, as GitHub does after some time."""
        shown = {b for r in self.refs.values() if r in self.commits for b in self.trees[self.commits[r]["tree"]].values()}
        self.blobs = {k: v for k, v in self.blobs.items() if k in shown}

    def answer(self, method: str, path: str, query: dict[str, str], auth: str | None, body: bytes) -> tuple[int, bytes]:
        def js(code: int, d: object) -> tuple[int, bytes]:
            return code, json.dumps(d).encode()

        self.seen.append((method, path))
        if self.down:
            return 503, b""
        if auth != f"Bearer {self.token}":
            return js(401, {"message": "Bad credentials"})
        m = re.match(rf"^/repos/{REPO}(/.*)?$", path)
        if not m:
            return js(404, {})
        rest, d = m[1] or "", json.loads(body) if body else {}
        if method == "GET" and rest == "":
            return js(200, {"private": self.private})
        if method == "GET" and rest == "/git/matching-refs/heads":
            return js(200, [{"ref": f"refs/heads/{b}", "object": {"sha": s}} for b, s in self.refs.items()])
        if method == "GET" and (m := re.match(r"^/git/ref/heads/([\w-]+)$", rest)):
            return js(200, {"object": {"sha": self.refs[m[1]]}}) if m[1] in self.refs else js(404, {})
        if method == "GET" and rest == "/contents/data.bin":
            c = self.commits.get(self.refs.get(query.get("ref", ""), query.get("ref", "")))
            return (200, self.blobs[self.trees[c["tree"]]["data.bin"]]) if c else js(404, {})
        if method == "GET" and (m := re.match(r"^/git/blobs/([0-9a-f]{40})$", rest)):
            return (200, self.blobs[m[1]]) if m[1] in self.blobs else js(404, {})
        if method == "POST" and rest == "/git/trees":
            made: dict[str, str] = {}
            for f in d["tree"]:
                assert (f["mode"], f["type"]) == ("100644", "blob") and ("sha" in f) != ("content" in f)
                if "content" in f:
                    raw = f["content"].encode()
                    self.blobs[self.number("blob", raw)] = raw
                    self.sent += len(raw)
                elif f["sha"] not in self.blobs:
                    return js(422, {"message": "GitRPC::BadObjectState"})
                made[f["path"]] = f.get("sha") or self.number("blob", raw)
            sha = self.number("tree", json.dumps(made, sort_keys=True).encode())
            self.trees[sha] = made
            return js(201, {"sha": sha, "tree": [{"path": p, "sha": s, "type": "blob"} for p, s in sorted(made.items())]})
        if method == "POST" and rest == "/git/commits":
            assert d["parents"] == [] and "@" in d["author"]["email"] and d["tree"] in self.trees
            sha = self.number("commit", json.dumps([d, len(self.commits)]).encode())
            self.commits[sha] = {"tree": d["tree"], "by": d["author"]}
            return js(201, {"sha": sha})
        if method == "POST" and rest == "/git/refs":
            b = d["ref"].removeprefix("refs/heads/")
            if b in self.refs or d["sha"] not in self.commits:
                return js(422, {})
            self.refs[b] = d["sha"]
            return js(201, {})
        if m := re.match(r"^/git/refs/heads/([\w-]+)$", rest):
            if m[1] not in self.refs:
                return js(422, {"message": "Reference does not exist"})
            if method == "PATCH":
                assert d["sha"] in self.commits
                self.refs[m[1]] = d["sha"]
                return js(200, {})
            if method == "DELETE":
                del self.refs[m[1]]
                return 204, b""
        return js(404, {})

    def transport(self) -> httpx.MockTransport:
        def handle(r: httpx.Request) -> httpx.Response:
            code, body = self.answer(r.method, r.url.path, dict(r.url.params), r.headers.get("authorization"), r.content)
            return httpx.Response(code, content=body)

        return httpx.MockTransport(handle)
