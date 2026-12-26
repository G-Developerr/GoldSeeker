"""Starts GoldSeeker inside a phone's browser (Pyodide, in a Web Worker: phone/worker.js).

A browser gives Python one thread and no sockets. This file puts what the app expects in their place, opens the
data and answers the page's requests through the same FastAPI app that runs on the computer.
"""

from __future__ import annotations

import asyncio
import concurrent.futures as cf
import contextvars
import json
import os
import sys
import threading
import time
import traceback
import types
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import js
from pyodide.ffi import to_js

sys.path[:0] = ["/gs/src", "/gs/lib"]
DATA = Path("/data")
loop = asyncio.get_event_loop()

# ------------------------------------------------------------------ one thread

heavy: list[str] = []  # what the page must hand to a second engine, so that this one keeps answering


def _start(self: threading.Thread) -> None:
    self._started.set()  # type: ignore[attr-defined]
    context = contextvars.copy_context()

    def go() -> None:
        try:
            context.run(self.run)
        except Exception:  # noqa: BLE001 - like a thread: it ends alone
            traceback.print_exc()

    loop.call_later(0.05, go)


async def _inline(func: Any, *args: Any, **_: Any) -> Any:
    return func(*args)


async def _to_thread(func: Any, /, *args: Any, **kwargs: Any) -> Any:
    return func(*args, **kwargs)


class _Pool(cf.Executor):
    def __init__(self, *_: Any, **__: Any) -> None:
        pass

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> cf.Future:
        f: cf.Future = cf.Future()
        try:
            f.set_result(fn(*args, **kwargs))
        except BaseException as e:  # noqa: BLE001 - the caller asks for it
            f.set_exception(e)
        return f


import anyio.to_thread

threading.Thread.start = _start  # type: ignore[method-assign]
threading.Thread.join = lambda self, timeout=None: None  # type: ignore[method-assign]
anyio.to_thread.run_sync = _inline  # type: ignore[assignment]
asyncio.to_thread = _to_thread  # type: ignore[assignment]
cf.ThreadPoolExecutor = _Pool  # type: ignore[misc, assignment]

# The paid assistant is not part of the phone (Rule #1): only the names of its errors exist here.
_no_ai = types.ModuleType("anthropic")


def _name(n: str) -> type:
    if n.startswith("__"):
        raise AttributeError(n)
    return type(n, (Exception,), {})


_no_ai.__getattr__ = _name  # type: ignore[method-assign]
sys.modules["anthropic"] = _no_ai

# Nobody signs in on the phone. Making a password hash, which the app does once at its start, takes 64 MB of memory
# that a browser never gives back.
import argon2

argon2.PasswordHasher.hash = lambda self, password, **_: "!"  # type: ignore[method-assign, assignment]

# ------------------------------------------------------------------ the internet

import httpx

# Public sources that answer a page directly.
OPEN = {
    "api.coingecko.com", "data-api.binance.vision", "api.crypto.com", "api.kraken.com", "api.llama.fi",
    "api.ethplorer.io", "api.mainnet-beta.solana.com", "mempool.space", "api.github.com",
}  # fmt: skip
# The rest are read from the public copy that phone/mirror.py keeps, with the time it was made.
MIRROR = "https://raw.githubusercontent.com/G-Developerr/GoldSeeker-iPhone/mirror/"
_index: tuple[float, dict[str, Any]] = (-1e9, {})


def _ask(method: str, url: str, headers: dict[str, str], body: bytes | None, ms: int) -> tuple[int, list, bytes]:
    x = js.XMLHttpRequest.new()
    x.open(method, url, False)
    x.responseType = "arraybuffer"
    x.timeout = ms
    for k, v in headers.items():
        x.setRequestHeader(k, v)
    x.send(body.decode() if body else None)
    pairs = [tuple(line.split(": ", 1)) for line in x.getAllResponseHeaders().split("\r\n") if ": " in line]
    skip = ("content-encoding", "content-length", "transfer-encoding")
    return x.status, [p for p in pairs if p[0].lower() not in skip], x.response.to_bytes() if x.response else b""


def _mirrored(url: str, ms: int) -> tuple[int, list, bytes]:
    global _index
    if time.monotonic() - _index[0] > 300:
        code, _, raw = _ask("GET", f"{MIRROR}index.json", {}, None, ms)
        _index = (time.monotonic(), json.loads(raw)["files"] if code == 200 else {})
    kept = _index[1].get(url)
    if not kept:
        raise LookupError("not in the copy")
    at = datetime.fromisoformat(kept["at"])
    if datetime.now(at.tzinfo) - at > timedelta(hours=kept["hours"]):
        raise LookupError("the copy is too old")
    code, _, raw = _ask("GET", f"{MIRROR}{kept['file']}", {}, None, ms)
    return code, [("content-type", kept["type"]), ("x-goldseeker-read-at", kept["at"])], raw


class Browser(httpx.BaseTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url, limits = str(request.url), request.extensions.get("timeout") or {}
        ms = int(1000 * (limits.get("read") or 20))
        kept = {k: v for k, v in request.headers.items() if k.lower() in ("accept", "content-type", "authorization")}
        try:
            if request.method == "GET" and urlsplit(url).hostname not in OPEN:
                code, headers, body = _mirrored(url, ms)
            elif urlsplit(url).hostname in OPEN:
                code, headers, body = _ask(request.method, url, kept, request.content, ms)
            else:
                raise LookupError("not from a phone")
        except Exception as e:
            raise httpx.ConnectError(type(e).__name__, request=request) from e
        if code == 0:
            raise httpx.ConnectError("no answer", request=request)
        return httpx.Response(code, headers=headers, content=body, request=request)


httpx.Client._init_transport = lambda self, *a, transport=None, **k: transport or Browser()  # type: ignore[method-assign]

# ------------------------------------------------------------------ the app

DATA.mkdir(exist_ok=True)
from app import desktop

desktop.configure_environment(DATA, 8765, Path("/web"))
os.environ["GOLDSEEKER_FRONTEND_DIR"] = ""
os.environ["GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED"] = "false"

from sqlalchemy import text

from app.core.db import get_engine, session_factory
from app.services import (
    guard,
    landscape,
    live_prices,
    phone_app,
    phone_data,
    phone_numbers,
    research,
    scheduler,
)

phone = phone_app.Phone(DATA)
_app: Any = None
_life: Any = None


def _scan_there(cycle_id: int, *_: Any) -> None:
    heavy.append(f"scan:{cycle_id}")


def _pictures_there(force: bool = False, *_: Any) -> None:
    if landscape._running.acquire(blocking=False):  # the page shows that they are on their way
        heavy.append("force" if force else "pictures")


def _version() -> str:
    from app.api.system import APP_VERSION  # brings the whole API, which the second engine does without

    return APP_VERSION


def _let_go() -> None:
    """The files of what Python has already read: a phone keeps them in memory too."""
    for m in list(sys.modules.values()):
        file = getattr(m, "__file__", None) or ""
        if file.endswith((".pyc", ".so")) and file.startswith(("/gs/", "/lib/python3.14/site-packages/")):
            Path(file).unlink(missing_ok=True)


async def start() -> str:
    """The app that answers the page."""
    global _app, _life
    phone.open()
    # Work of minutes goes to the second engine.
    scheduler.run_started_cycle = _scan_there
    landscape.refresh_in_background = _pictures_there  # type: ignore[assignment]
    from app.main import app as _app

    _life = _app.router.lifespan_context(_app)
    await _life.__aenter__()
    _let_go()
    return _version()


async def call(method: str, path: str, query: str, headers: str, body: Any) -> Any:
    """One request of the page, start to finish. phone/worker.js never lets two of them run together."""
    given = [(k.lower().encode(), v.encode()) for k, v in json.loads(headers).items()]
    given += [(b"host", b"127.0.0.1:8765"), (b"origin", b"http://127.0.0.1:8765")]
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
        "raw_path": path.encode(), "query_string": query.encode(), "headers": given, "scheme": "http",
        "server": ("127.0.0.1", 8765), "client": ("127.0.0.1", 5), "root_path": "",
    }  # fmt: skip
    sent, out = False, {"status": 500, "headers": [], "body": b""}

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            await asyncio.sleep(3600)
        sent = True
        return {"type": "http.request", "body": body.to_bytes() if body else b"", "more_body": False}

    async def send(m: Any) -> None:
        if m["type"] == "http.response.start":
            out["status"], out["headers"] = m["status"], m["headers"]
        elif m["type"] == "http.response.body":
            out["body"] += m.get("body", b"")

    writes = method not in ("GET", "HEAD") and phone.ready
    before = phone.before() if writes else None
    try:
        await _app(scope, receive, send)
    except Exception:  # noqa: BLE001 - the page gets the 500 that is already in `out`
        traceback.print_exc()
    changed = phone.after(before) if before is not None else False
    skip = (b"set-cookie", b"content-length")
    kept = {k.decode().lower(): v.decode("latin1") for k, v in out["headers"] if k.lower() not in skip}
    return to_js([out["status"], json.dumps(kept), out["body"], changed])


def tick(job: str) -> None:
    try:
        phone_app.small_tick(job)
    except Exception:  # noqa: BLE001 - the next minute tries again
        traceback.print_exc()


# ------------------------------------------------------------------ what phone/worker.js asks of the phone itself


def _files(got: Any) -> dict[str, bytes]:
    return {name: body.to_bytes() for name, body in got.items()}


def _take(upto: int, base: str) -> str:
    return phone.take_scan(DATA / "scan.db", upto, base or None)


def _take_pictures(made: str | None) -> None:
    if landscape._running.locked():
        landscape._running.release()
    if made:
        phone_app.take_pictures(made)


ACTS = {
    "view": lambda: {**phone.view(), "version": _version()},
    "pair": lambda code: phone.pair(code),
    "trial": lambda _: phone.trial(),
    "wipe": lambda: phone.wipe(),
    "look": lambda blob, branch: phone.look(blob.to_bytes(), branch),
    "adopt": lambda got: {"taken": phone.adopt(_files(got))},
    "out": lambda given, again: phone.out(given.to_py() if given else None, again),
    "blobs_of": lambda prints: phone.blobs_of(prints.split(",")),
    "bring": lambda got: phone.bring(_files(got)),
    "due": lambda: phone.scan_due(),
    "take": _take,
    "take_pictures": _take_pictures,
}


def ask(what: str, *given: Any) -> str:
    """An error that the owner can do something about comes back in Greek. strange: it does not open with our key."""
    try:
        return json.dumps({"ok": ACTS[what](*given)})
    except phone_data.WrongKey:
        return json.dumps({"ok": {"strange": True}})
    except (phone_app.PairError, phone_data.DoesNotFit) as e:
        return json.dumps({"error": str(e)})


# ------------------------------------------------------------------ what stays on the device

_now: Any = None
_kept: Any = None


def _state() -> Any:
    return os.stat(phone.db_file).st_mtime, phone.saves


def checkpoint() -> None:
    """Everything into the one file, which the browser then keeps."""
    global _now
    with get_engine().connect() as c:
        c.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    _now = _state()


def kept() -> None:
    """The browser really has what the last checkpoint wrote."""
    global _kept
    _kept = _now


def dirty() -> bool:
    wal = Path(f"{phone.db_file}-wal")
    return (wal.exists() and wal.stat().st_size > 0) or _state() != _kept


def empty() -> None:
    """The browser had no room for what is here: phone/worker.js brings back what it has, and then `again`."""
    get_engine().dispose()
    phone_app._remove(phone.db_file)
    (DATA / phone_app.STATE).unlink(missing_ok=True)


def again() -> None:
    global phone
    old, phone = phone, phone_app.Phone(DATA)
    phone.numbers.follow(old.numbers)
    phone.open()
    live_prices.reset()
    guard.reset()
    with session_factory()() as db:
        research.release_interrupted(db)


# ------------------------------------------------------------------ the long work, in a second engine


def open_copy() -> None:
    """It has its own copy of the data and ends with it."""
    phone.numbers.ahead = phone_numbers.AHEAD
    phone.open()
    _let_go()


def scan(job: str) -> None:
    """`due`, or `scan:` and the number of the one that the owner asked for."""
    open_copy()
    phone_app.scan(int(job[5:]) if job.startswith("scan:") else None)
    checkpoint()


def pictures(force: bool) -> str:
    return phone_app.pictures(force)
