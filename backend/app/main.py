"""GoldSeeker API entrypoint."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api import (
    agent,
    auth,
    automation,
    desktop,
    finance,
    improvements,
    journal,
    landscape,
    learning,
    news,
    opportunities,
    ops,
    patience,
    phone,
    portfolio,
    push,
    remote,
    research,
    spend,
    system,
    tax,
    today,
    updates,
    venues,
    wallets,
    watchlist,
)
from app.core.config import get_settings
from app.core.crypto import get_cipher
from app.core.db import session_factory
from app.core.device import on_phone
from app.providers.base import hurry
from app.services import agent as agent_svc
from app.services import backups, phone_app, proofs
from app.services import improvements as improvements_svc
from app.services import research as research_svc
from app.services.portfolio import PortfolioError
from app.services.remote import Refused, Remote
from app.services.scheduler import scheduler_loop
from app.services.venues import seed_venues

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "x-goldseeker-csrf"

log = logging.getLogger("goldseeker.web")

# The dashboard talks only to its own server: a page that was tampered with could not send data elsewhere.
# Next.js puts small inline scripts and styles in its static pages.
PAGE_POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'self'; "
    "form-action 'self'; frame-ancestors 'none'"
)
NOT_FROM_HERE = (
    "Το GoldSeeker δεν δέχεται συνδέσεις από εδώ. Η πρόσβαση για κινητό και τάμπλετ ανοίγει από την ίδια "
    "την εφαρμογή, στον υπολογιστή."
)
BUILD_FILES = "/_next/static/"  # their names change with their content
ICONS = "/icons/"


class CompressBuildFiles:
    """Scripts and styles travel compressed to a phone. API answers never do: the size of a compressed
    answer can give away what is in it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        build_file = scope["type"] == "http" and scope["path"].startswith(BUILD_FILES)
        await (self.gzip if build_file else self.app)(scope, receive, send)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_cipher()  # fail fast if the encryption key is missing or invalid
    with session_factory()() as db:
        seed_venues(db)
        backups.release_interrupted(db)
        research_svc.release_interrupted(db)
        agent_svc.hide_own_money(db)
    task = asyncio.create_task(scheduler_loop()) if get_settings().research_scheduler_enabled else None
    yield
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="GoldSeeker API",
        version=system.APP_VERSION,
        lifespan=lifespan,
        docs_url=None if s.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if s.is_production else "/api/openapi.json",
    )

    app.state.remote = Remote(Path(s.desktop_data_dir), s.desktop_port) if s.desktop_data_dir else None

    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["content-type", CSRF_HEADER],
    )

    @app.exception_handler(PortfolioError)
    async def inconsistent_records(_: Request, e: PortfolioError) -> JSONResponse:
        # Records that contradict each other (more sold than bought) are explained, not a bare 500;
        # the list of transactions still opens, so the owner can remove the wrong one.
        detail = f"Οι κινήσεις του χαρτοφυλακίου δεν βγάζουν νόημα: {e}"
        return JSONResponse({"detail": detail}, status_code=409)

    @app.exception_handler(proofs.NotHere)
    async def on_the_computer(_: Request, e: proofs.NotHere) -> JSONResponse:
        # Only on the phone: phone/worker.js brings what is missing and asks once more.
        lacks = {"X-GoldSeeker-Lacks": ",".join(e.missing)}
        return JSONResponse({"detail": str(e)}, status_code=409, headers=lacks)

    @app.exception_handler(Exception)
    def unexpected(request: Request, e: Exception) -> JSONResponse:
        # Logged by the server as before. A request for the fix is written, for the owner to send.
        route = getattr(request.scope.get("route"), "path", "άγνωστη διαδρομή")
        with session_factory()() as db:
            row = improvements_svc.crashed(db, f"{request.method} {route}", e)
        tail = " Έγραψα τι πρέπει να διορθωθεί στα Αιτήματα βελτίωσης." if row else " Δοκίμασε ξανά σε λίγο."
        detail = f"Κάτι χάλασε στο GoldSeeker.{tail}"
        return JSONResponse({"detail": detail}, status_code=500, headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        if app.state.remote is not None:
            try:
                request.state.remote_ip = app.state.remote.admit(request.headers)
            except Refused as e:
                log.warning("Request refused: %s", e)
                return PlainTextResponse(NOT_FROM_HERE, 403, {"Cache-Control": "no-store"})
        # Cookies are SameSite=Strict; additionally every state-changing request must
        # carry a custom header, which cross-site forms cannot send.
        if request.method not in SAFE_METHODS and request.url.path.startswith("/api/"):
            if request.headers.get(CSRF_HEADER) != "1":
                return JSONResponse({"detail": "Λείπει η κεφαλίδα ασφαλείας (CSRF)"}, status_code=403)
        if on_phone() and not phone_app.allowed(request.method, request.url.path):
            return JSONResponse({"detail": phone_app.ON_COMPUTER}, status_code=403)
        hurry()  # a person waits for this answer
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        path = request.url.path
        if response.status_code == 200 and path.startswith(BUILD_FILES):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif response.status_code == 200 and path.startswith(ICONS):
            response.headers["Cache-Control"] = "public, max-age=86400"
        else:
            response.headers["Cache-Control"] = "no-store"
        if s.frontend_dir and not path.startswith("/api/"):
            response.headers["Content-Security-Policy"] = PAGE_POLICY
        return response

    routers = (
        auth.router,
        today.router,
        agent.router,
        portfolio.router,
        watchlist.router,
        opportunities.router,
        automation.router,
        learning.router,
        journal.router,
        improvements.router,
        push.router,
        patience.router,
        tax.router,
        ops.router,
        desktop.router,
        updates.router,
        remote.router,
        phone.router,
        finance.router,
        venues.router,
        spend.router,
        research.router,
        landscape.router,
        wallets.router,
        news.router,
        system.router,
    )
    for r in routers:
        app.include_router(r)
    if s.frontend_dir:
        mount_frontend(app, Path(s.frontend_dir))
        app.add_middleware(CompressBuildFiles)
    return app


def mount_frontend(app: FastAPI, root: Path) -> None:
    """Serve the static dashboard (desktop app) on the same origin as the API.

    Registered after the API routers, so /api/* always reaches the API. Paths are
    resolved inside `root` only (no traversal), and unknown pages get the 404 page.
    """
    root = root.resolve()
    if not (root / "index.html").is_file():
        raise RuntimeError(f"Dashboard files not found in {root}")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def dashboard(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        rel = path.strip("/")
        for candidate in (root / rel, root / f"{rel}.html", root / rel / "index.html"):
            try:
                resolved = candidate.resolve()
            except (OSError, ValueError):
                continue
            if resolved.is_relative_to(root) and resolved.is_file():
                kind = "application/manifest+json" if resolved.suffix == ".webmanifest" else None
                return FileResponse(resolved, media_type=kind)
        not_found = root / "404.html"
        if not_found.is_file():
            return FileResponse(not_found, status_code=404)
        return PlainTextResponse("Not Found", status_code=404)


app = create_app()
