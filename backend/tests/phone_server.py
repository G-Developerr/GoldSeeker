# ruff: noqa: E402, E501
"""Both sides for the tests of the phone's program, with made-up data and no network: the computer (tests/ui_server.py),
and the free host with the page (phone/build.py), a GitHub kept in memory and the public sources.

    python tests/phone_server.py 8797 8798 <folder of the page>     (from backend/)

The browser of the test sends what the phone asks of api.github.com and of the sources to `/test/…` here.
"""

from __future__ import annotations

import json
import sys
import threading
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
OPEN = {"access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*"}


async def page(request: Request) -> Response:
    """As GitHub Pages does it: `/devices` is `devices.html`, what does not exist is `404.html`."""
    path = request.url.path.removeprefix(BASE)
    for name in (path or "index.html", f"{path}.html"):
        f = (SITE / name).resolve()
        if f.is_file() and f.is_relative_to(SITE):
            return FileResponse(f, media_type=KINDS.get(f.suffix))
    return FileResponse(SITE / "404.html", status_code=404)


async def outside(request: Request) -> Response:
    """What the phone asked of the world."""
    if request.method == "OPTIONS":
        return Response(headers=OPEN)
    url, body = request.headers["x-test-url"], await request.body()
    at = urlsplit(url)
    if at.hostname == "api.github.com" and at.path.startswith(f"/repos/{REPO}"):
        code, answer = HUB.answer(request.method, at.path, dict(httpx.URL(url).params), request.headers.get("authorization"), body)
        return Response(answer, code, headers=OPEN)
    if at.hostname == "raw.githubusercontent.com":
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "phone"))
        import mirror

        from app.core.db import utcnow

        name = at.path.removeprefix(MIRROR)
        if name == "index.json":
            files = {u: {"file": str(i), "at": utcnow().isoformat(), "hours": h, "type": "application/octet-stream"} for i, (u, h) in enumerate(mirror.SOURCES.items())}
            return Response(json.dumps({"files": files}), headers=OPEN)
        url = list(mirror.SOURCES)[int(name)]
    r = ui_server._market(httpx.Request(request.method, url, content=body))
    kept = {k: v for k, v in r.headers.items() if k.lower() == "content-type"}
    return Response(r.content, r.status_code, headers=kept | OPEN)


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
    """`down=1`: GitHub does not answer. Always says who wrote there."""
    if "down" in request.query_params:
        HUB.down = request.query_params["down"] == "1"
    return Response(json.dumps({"branches": sorted(HUB.refs)}))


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
        Route("/test/out", outside, methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"]), Route("/test/code", code), Route("/test/github", github),
        Route(BASE + "{path:path}", page),
    ])  # fmt: skip
    threading.Thread(target=lambda: uvicorn.run(host, host="127.0.0.1", port=PORT, log_level="warning"), daemon=True).start()
    print(f"Computer http://127.0.0.1:{ui_server.PORT}, phone http://127.0.0.1:{PORT}{BASE}", flush=True)
    uvicorn.run(computer, host="127.0.0.1", port=ui_server.PORT, log_level="warning")


if __name__ == "__main__":
    main()
