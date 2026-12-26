# ruff: noqa: E501
"""GitHub as the link between computer and phone sees it: the few calls it makes, kept in memory."""

from __future__ import annotations

import base64
import hashlib
import json
import re

import httpx

TOKEN = "github_pat_" + "A1b2C3d4" * 6  # noqa: S105 - made up
REPO = "G-Developerr/GoldSeeker-Data"


class FakeGitHub:
    def __init__(self, private: bool = True) -> None:
        self.private, self.token, self.down = private, TOKEN, False
        self.things: dict[str, dict] = {}  # number -> blob, tree or commit
        self.refs: dict[str, str] = {"main": "0" * 40}
        self.seen: list[tuple[str, str]] = []

    def _put(self, d: dict) -> str:
        sha = hashlib.sha1(json.dumps(d, sort_keys=True).encode() + str(len(self.things)).encode()).hexdigest()  # noqa: S324
        self.things[sha] = d
        return sha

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
            c = self.things.get(self.refs.get(query.get("ref", ""), query.get("ref", "")))
            if not c or "tree" not in c:
                return js(404, {})
            return 200, base64.b64decode(self.things[self.things[c["tree"]]["blob"]]["content"])
        if method == "POST" and rest == "/git/blobs":
            return js(201, {"sha": self._put({"content": d["content"]})})
        if method == "POST" and rest == "/git/trees":
            return js(201, {"sha": self._put({"blob": d["tree"][0]["sha"]})})
        if method == "POST" and rest == "/git/commits":
            assert d["parents"] == [] and "@" in d["author"]["email"]
            return js(201, {"sha": self._put({"tree": d["tree"], "by": d["author"]})})
        if method == "POST" and rest == "/git/refs":
            b = d["ref"].removeprefix("refs/heads/")
            if b in self.refs:
                return js(422, {})
            self.refs[b] = d["sha"]
            return js(201, {})
        if m := re.match(r"^/git/refs/heads/([\w-]+)$", rest):
            if m[1] not in self.refs:
                return js(422, {"message": "Reference does not exist"})
            if method == "PATCH":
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
