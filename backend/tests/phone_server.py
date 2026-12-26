# ruff: noqa: E402, E501
"""Both sides for the tests of the phone's program, with made-up data and no network: the computer (tests/ui_server.py),
and the free host with the page (phone/build.py), a GitHub kept in memory and the public sources.

    python tests/phone_server.py 8797 8798 <folder of the page>     (from backend/)

The browser of the test goes out through a proxy, on the port before the computer's, that answers for every other
address: so the browser's own rules for such requests are tested too.
"""

from __future__ import annotations

import json
import ssl
import sys
import tempfile
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
import pyotp
import uvicorn
from sqlalchemy import delete, select
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Route

from tests import ui_server
from tests.fake_github import REPO, FakeGitHub

BASE = "/GoldSeeker-iPhone/"
PORT, SITE = int(sys.argv[2]), Path(sys.argv[3]).resolve()
SECRET = pyotp.random_base32()
HUB = FakeGitHub()
KINDS = {".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".webmanifest": "application/manifest+json", ".txt": "text/plain"}
MIRROR = "/G-Developerr/GoldSeeker-iPhone/mirror/"
# What the real ones allow a page of another address to send. `Authorization` must be named: `*` does not cover it.
GITHUB_ALLOWS = {
    "access-control-allow-methods": "GET, POST, PATCH, PUT, DELETE", "access-control-max-age": "86400",
    "access-control-allow-headers": "Authorization, Content-Type, If-Match, If-Modified-Since, If-None-Match, If-Unmodified-Since, "
    "Accept-Encoding, X-GitHub-OTP, X-Requested-With, User-Agent, GraphQL-Features, X-Github-Next-Global-ID, X-GitHub-Api-Version, X-Fetch-Nonce",
}  # fmt: skip
SOURCE_ALLOWS = {"access-control-allow-methods": "GET, POST", "access-control-allow-headers": "content-type"}


# What a test may do to the world. host: the free host does not answer. sources: the public ones do not. wait: seconds until
# they do. cut: files of GitHub come down in half.
WORLD: dict[str, float] = {"host": 1, "sources": 1, "wait": 0, "cut": 0}
ASKED: set[str] = set()


async def page(request: Request) -> Response:
    """As GitHub Pages does it: `/devices` is `devices.html`, what does not exist is `404.html`."""
    if not WORLD["host"]:
        return Response(status_code=503)
    path = request.url.path.removeprefix(BASE)
    for name in (path or "index.html", f"{path}.html"):
        f = (SITE / name).resolve()
        if f.is_file() and f.is_relative_to(SITE):
            return FileResponse(f, media_type=KINDS.get(f.suffix))
    return FileResponse(SITE / "404.html", status_code=404)


# ------------------------------------------------------------------ the rest of the world


def outside(method: str, url: str, auth: str | None, body: bytes) -> tuple[int, dict[str, str], bytes]:
    """What the phone asked of the world."""
    at = urlsplit(url)
    own = at.hostname == "api.github.com" and at.path.startswith(f"/repos/{REPO}")
    ASKED.add(at.hostname or "")
    if method == "OPTIONS":
        return 204, GITHUB_ALLOWS if own else SOURCE_ALLOWS, b""
    if own:
        code, answer = HUB.answer(method, at.path, dict(httpx.URL(url).params), auth, body)
        if WORLD["cut"] and "/git/blobs/" in at.path:
            answer = answer[: len(answer) // 2]
        return code, {"content-type": "application/json"}, answer
    time.sleep(WORLD["wait"])
    if not WORLD["sources"]:
        return 503, {}, b""
    if at.hostname == "raw.githubusercontent.com":
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "phone"))
        import mirror

        from app.core.db import utcnow

        name = at.path.removeprefix(MIRROR)
        if name == "index.json":
            files = {u: {"file": str(i), "at": utcnow().isoformat(), "hours": h, "type": "application/octet-stream"} for i, (u, h) in enumerate(mirror.SOURCES.items())}
            return 200, {}, json.dumps({"files": files}).encode()
        url = list(mirror.SOURCES)[int(name)]
        return 200, {}, mirror.shape(url, ui_server._market(httpx.Request(method, url)).content)
    r = ui_server._market(httpx.Request(method, url, content=body))
    return r.status_code, {k: v for k, v in r.headers.items() if k.lower() == "content-type"}, r.content


def _certificate() -> ssl.SSLContext:
    """Made now, for every name: the browser of the test is told to accept it."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from app.core.db import utcnow

    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "the rest of the world")])
    made = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
    made = made.not_valid_before(utcnow() - timedelta(days=1)).not_valid_after(utcnow() + timedelta(days=30))
    made = made.add_extension(x509.SubjectAlternativeName([x509.DNSName("api.github.com"), x509.DNSName("raw.githubusercontent.com")]), False)
    pem = made.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
    pem += key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "both.pem").write_bytes(pem)
        tls.load_cert_chain(Path(d) / "both.pem")
    return tls


class Way(BaseHTTPRequestHandler):
    """The way out of the phone's browser."""

    protocol_version, tls, host = "HTTP/1.1", _certificate(), ""

    def do_CONNECT(self) -> None:
        self.host = self.path.rsplit(":", 1)[0]
        self.send_response(200)
        self.end_headers()
        try:
            self.connection = self.tls.wrap_socket(self.connection, server_side=True)
        except OSError:  # Chromium first refuses the certificate, then asks again
            self.close_connection = True
            return
        self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb", 0)  # type: ignore[assignment]
        self.close_connection = False

    def answer(self) -> None:
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        code, headers, answer = outside(self.command, f"https://{self.host}{self.path}", self.headers.get("authorization"), body)
        self.send_response(code)
        for k, v in (headers | {"access-control-allow-origin": "*"} | ({} if code == 204 else {"content-length": str(len(answer))})).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST = do_PATCH = do_DELETE = do_OPTIONS = answer

    def log_message(self, *_: object) -> None:
        pass


# ------------------------------------------------------------------ what the tests ask


async def code(_: Request) -> Response:
    """What the owner's authenticator shows now. Each code works once: the last use is forgotten, so that the tests need
    not wait half a minute for the next one."""
    from app.core.db import session_factory
    from app.models import AppSetting

    with session_factory()() as db:
        db.execute(delete(AppSetting).where(AppSetting.key.like("auth.totp_step:%")))
        db.commit()
    return PlainTextResponse(pyotp.TOTP(SECRET).now())


async def github(request: Request) -> Response:
    """`down=1`: GitHub does not answer. `key=...`: the owner's key is another one now. `lose=1`: nothing of the phone is there
    any more. Always says who wrote there."""
    q = request.query_params
    if "down" in q:
        HUB.down = q["down"] == "1"
    if "key" in q:
        HUB.token = q["key"]
    if "lose" in q:
        HUB.refs = {b: sha for b, sha in HUB.refs.items() if not b.startswith("phone-")}
        HUB.lose()
    return Response(json.dumps({"branches": sorted(HUB.refs)}))


async def world(request: Request) -> Response:
    """Changes WORLD, and says which addresses the phone asked since the last time."""
    WORLD.update({k: float(v) for k, v in request.query_params.items()})
    asked = sorted(ASKED)
    ASKED.clear()
    return Response(json.dumps({"asked": asked}))


def main() -> None:
    from app.api.phone import get_repo
    from app.core.db import session_factory
    from app.models import User
    from app.providers.data_repo import DataRepo

    computer = ui_server.prepare()
    computer.dependency_overrides[get_repo] = lambda: lambda token: DataRepo(REPO, token, HUB.transport())
    with session_factory()() as db:
        user = db.scalars(select(User)).one()
        user.totp_secret, user.totp_enabled = SECRET, True
        db.commit()
    host = Starlette(routes=[
        Route("/test/code", code), Route("/test/github", github), Route("/test/world", world), Route(BASE + "{path:path}", page),
    ])  # fmt: skip
    threading.Thread(target=lambda: uvicorn.run(host, host="127.0.0.1", port=PORT, log_level="warning"), daemon=True).start()
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", ui_server.PORT - 1), Way).serve_forever, daemon=True).start()
    print(f"Computer http://127.0.0.1:{ui_server.PORT}, phone http://127.0.0.1:{PORT}{BASE}", flush=True)
    uvicorn.run(computer, host="127.0.0.1", port=ui_server.PORT, log_level="warning")


if __name__ == "__main__":
    main()
