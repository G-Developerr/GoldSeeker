"""GoldSeeker API entrypoint."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import auth, finance, research, spend, system, venues
from app.core.config import get_settings
from app.core.crypto import get_cipher
from app.core.db import session_factory
from app.services.scheduler import scheduler_loop
from app.services.venues import seed_venues

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "x-goldseeker-csrf"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_cipher()  # fail fast if the encryption key is missing or invalid
    with session_factory()() as db:
        seed_venues(db)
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

    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["content-type", CSRF_HEADER],
    )

    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        # Cookies are SameSite=Strict; additionally every state-changing request must
        # carry a custom header, which cross-site forms cannot send.
        if request.method not in SAFE_METHODS and request.url.path.startswith("/api/"):
            if request.headers.get(CSRF_HEADER) != "1":
                return JSONResponse({"detail": "Missing CSRF header"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    for r in (auth.router, finance.router, venues.router, spend.router, research.router, system.router):
        app.include_router(r)
    return app


app = create_app()
