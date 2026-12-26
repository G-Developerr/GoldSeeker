# ruff: noqa: E501
"""0.20.0: the app tries itself, odd row numbers, and pages that do not hang when a source is silent."""

from __future__ import annotations

import sys
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.db import session_factory
from app.models import AppSetting, ImprovementRequest, User
from app.providers import base
from app.providers.base import ProviderUnavailable, in_a_hurry
from app.providers.binance import Binance
from app.services import agent_nlu as nlu
from app.services import selftest


def outside(price: float = 50000, other: float = 50100, clock: float = 0.0, dead: tuple[str, ...] = ()) -> httpx.MockTransport:
    def answer(r: httpx.Request) -> httpx.Response:
        if any(d in r.url.host for d in dead):
            raise httpx.ConnectError("offline", request=r)
        if r.url.path.endswith("/ticker/price"):
            return httpx.Response(200, json={"symbol": "BTCUSDT", "price": str(price)})
        if r.url.path.endswith("/api/v3/time"):
            return httpx.Response(200, json={"serverTime": int((time.time() - clock) * 1000)})
        if r.url.path.endswith("/simple/price"):
            return httpx.Response(200, json={"bitcoin": {"usd": other}})
        return httpx.Response(200, json={})

    return httpx.MockTransport(answer)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(base.time, "sleep", lambda _: None)
    base._silent_until.clear()
    yield
    base._silent_until.clear()


def run(transport: httpx.MockTransport) -> dict:
    with session_factory()() as db:
        return selftest.run(db, db.scalar(select(User)), transport)


def rows(r: dict) -> dict[str, dict]:
    return {i["key"]: i for g in r["groups"] for i in g["items"]}


def test_everything_works(owner_client: TestClient) -> None:
    r = run(outside())
    got = rows(r)
    bad = {k: v for k, v in got.items() if v["status"] in ("critical",)}
    assert not bad
    for key in ("database", "encryption", "rules", "records", "assistant", "pages", "clock", "prices", "binance", "coingecko", "kraken", "cryptocom", "defillama", "github", "news_decrypt"):
        assert got[key]["status"] == "ok", got[key]
    assert "0,2%" in got["prices"]["detail"]
    assert got["messages"]["status"] == "unknown"  # nothing connected is not a fault
    with session_factory()() as db:  # and nothing was left behind
        assert not db.scalar(select(func.count()).select_from(AppSetting).where(AppSetting.key.like("selftest:%")))


def test_no_internet_is_said_once(owner_client: TestClient) -> None:
    got = rows(run(outside(dead=("",))))
    assert got["internet"]["status"] == "critical" and "δεν έχει internet" in got["internet"]["detail"]
    assert "binance" not in got and "clock" not in got
    assert got["database"]["status"] == "ok"


def test_one_silent_source_wrong_clock_and_prices(owner_client: TestClient) -> None:
    got = rows(run(outside(price=50000, other=60000, clock=-300, dead=("kraken",))))
    assert got["kraken"]["status"] == "warning" and got["binance"]["status"] == "ok"
    assert got["clock"]["status"] == "warning" and "5 λεπτά πίσω" in got["clock"]["detail"]
    assert got["prices"]["status"] == "warning"


def test_a_broken_part_is_found_and_written_down(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("1234,56 €")

    monkeypatch.setattr(selftest.port, "summary", broken)
    r = run(outside())
    got = rows(r)
    assert r["status"] == "critical" and got["records"]["status"] == "critical"
    assert got["database"]["status"] == got["assistant"]["status"] == "ok"  # the rest is still tried
    assert "1234" not in str(r) and "1234" not in caplog.text
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(ImprovementRequest)) == 1


def test_wrong_protection_limits_are_loud(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from decimal import Decimal

    monkeypatch.setattr(selftest, "position_size_for_stop", lambda *_, **__: Decimal(500))
    got = rows(run(outside()))
    assert got["rules"]["status"] == "critical" and "Μην αγοράσεις" in got["rules"]["detail"]


def test_endpoint(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    real = selftest.run
    monkeypatch.setattr(selftest, "run", lambda db, user: real(db, user, outside()))
    r = owner_client.post("/api/system/selftest")
    assert r.status_code == 200 and r.json()["ok"] <= r.json()["total"]
    with selftest.one_at_a_time:
        assert owner_client.post("/api/system/selftest").status_code == 409
    owner_client.cookies.clear()
    assert owner_client.post("/api/system/selftest").status_code == 401


@pytest.mark.parametrize("n", ["9223372036854775808", "99999999999999999999999", "-1", "0", "2147483648"])
def test_odd_row_numbers_are_refused_not_a_crash(owner_client: TestClient, n: str) -> None:
    for method, path in (
        ("DELETE", "/api/portfolio/transactions/{}"), ("DELETE", "/api/journal/{}"), ("GET", "/api/research/cycles/{}"),
        ("DELETE", "/api/watchlist/{}"), ("DELETE", "/api/improvements/{}"), ("GET", "/api/learning/backtests/{}"),
    ):  # fmt: skip
        r = owner_client.request(method, path.format(n))
        assert r.status_code == 422, (path, r.status_code)
    with session_factory()() as db:
        assert not db.scalar(select(func.count()).select_from(ImprovementRequest))


# ---------------------------------------------------------------- somebody is waiting


def silent(calls: list, code: int = 503, **headers: str) -> Binance:
    def answer(r: httpx.Request) -> httpx.Response:
        calls.append(r.extensions["timeout"]["read"])
        return httpx.Response(code, headers=headers)

    b = Binance(transport=httpx.MockTransport(answer), requests_per_second=0, sleep=lambda _: None)
    b.heeds_outages = True
    return b


def test_a_page_does_not_wait_for_a_silent_source() -> None:
    calls: list = []
    b = silent(calls)
    with in_a_hurry():
        with pytest.raises(ProviderUnavailable, match="after 2 attempts"):
            b.exchange_info()
        assert calls == [8.0, 8.0]
        with pytest.raises(ProviderUnavailable, match="a moment ago"):
            b.exchange_info()
        assert len(calls) == 2  # not asked again
    with pytest.raises(ProviderUnavailable, match="after 4 attempts"):
        b.exchange_info()  # the research cycle still asks, and insists
    assert calls[2:] == [15.0] * 4


def test_a_phone_does_one_thing_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [5.0]  # in a browser it starts from zero when the app opens
    monkeypatch.setattr(base.time, "monotonic", lambda: clock[0])
    calls: list = []

    def answer(r: httpx.Request) -> httpx.Response:
        calls.append(r.extensions["timeout"]["read"])
        clock[0] += took[0]
        raise httpx.ConnectError("no answer")

    took = [8.0]
    b = Binance(transport=httpx.MockTransport(answer), requests_per_second=0, sleep=lambda _: None)
    b.heeds_outages = True
    for system, tries in (("emscripten", 1), ("linux", 2)):
        monkeypatch.setattr(sys, "platform", system)
        base._silent_until.clear()
        calls.clear()
        with in_a_hurry(), pytest.raises(ProviderUnavailable, match=f"after {tries} attempts"):
            b.exchange_info()
        assert calls == [8.0] * tries
    monkeypatch.setattr(sys, "platform", "emscripten")
    base._silent_until.clear()
    calls.clear()
    took[0] = 0.1  # it failed at once: a line that was asleep, one more try costs nothing
    with in_a_hurry(), pytest.raises(ProviderUnavailable, match="after 2 attempts"):
        b.exchange_info()
    # What it asks by itself: four seconds, and then the source is left alone for two minutes, but not by a person.
    base._silent_until.clear()
    calls.clear()
    took[0] = 4.0
    with in_a_hurry(glance=True), pytest.raises(ProviderUnavailable, match="after 1 attempts"):
        b.exchange_info()
    clock[0] += 60
    with in_a_hurry(glance=True), pytest.raises(ProviderUnavailable, match="a moment ago"):
        b.exchange_info()
    assert calls == [4.0]
    with in_a_hurry(), pytest.raises(ProviderUnavailable, match="after 1 attempts"):
        b.exchange_info()
    clock[0] += 121
    with in_a_hurry(glance=True), pytest.raises(ProviderUnavailable, match="after 1 attempts"):
        b.exchange_info()
    assert calls == [4.0, 8.0, 4.0]


def test_a_source_that_came_back_is_asked_again() -> None:
    b = silent([])
    with in_a_hurry(), pytest.raises(ProviderUnavailable):
        b.exchange_info()
    base._silent_until[(b.key, b.base_url)] = time.monotonic() - 1
    calls: list = []
    with in_a_hurry(), pytest.raises(ProviderUnavailable, match="after 1 attempts"):
        silent(calls, 429, **{"Retry-After": "50"}).exchange_info()  # asked to wait long: not with a person waiting
    assert len(calls) == 1


def test_requests_hurry_and_the_research_does_not(owner_client: TestClient) -> None:
    from app.api import research as api

    seen: list[bool] = []

    @owner_client.app.get("/api/_hurry")  # type: ignore[attr-defined]
    def probe() -> dict:
        return {"hurry": base._hurry.get()}

    assert owner_client.get("/api/_hurry").json() == {"hurry": True}
    assert base._hurry.get() is False
    real = api.scheduler.run_started_cycle
    api.scheduler.run_started_cycle = lambda *_: seen.append(base._hurry.get())  # type: ignore[assignment]
    try:
        assert owner_client.post("/api/research/run").status_code == 200
    finally:
        api.scheduler.run_started_cycle = real  # type: ignore[assignment]
    assert seen == [False]


# ---------------------------------------------------------------- the assistant


@pytest.mark.parametrize("q", ["Δοκίμασέ τα όλα", "κάνε έλεγχο στην εφαρμογή", "τέσταρε όλες τις πηγές", "τρέξε διαγνωστικό"])
def test_the_assistant_understands(q: str) -> None:
    assert nlu.understand(q, [], {}).intents == ["health"] and nlu.wants_test(nlu.understand(q, [], {}).tokens)


@pytest.mark.parametrize("q", ["έλεγξε όλα τα νομίσματα", "τι δοκιμή έκανε το bitcoin στα 100000", "τέσταρε τη στρατηγική", "έλεγξε το χαρτοφυλάκιό μου"])
def test_not_everything_is_a_test_of_the_app(q: str) -> None:
    assert not nlu.wants_test(nlu.understand(q, [], {}).tokens)


def test_the_assistant_tries_everything(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import agent_skills as skills

    live = skills.Live(None, None, try_all=lambda db, user: selftest.run(db, user, outside(dead=("kraken",))))  # type: ignore[arg-type]
    monkeypatch.setattr(skills.Live, "close", lambda _: None, raising=False)
    with session_factory()() as db:
        user = db.scalar(select(User))
        ctx = skills.Ctx(db, user, nlu.understand("Δοκίμασέ τα όλα", [], {}), "Τζίνι", lambda: live)
        a = skills.run(ctx)
    assert "Τα δοκίμασα όλα" in a.text and "⚠ Kraken" in a.text and a.private


# ---------------------------------------------------------------- System Health says what to do


@pytest.mark.parametrize(("warnings", "link", "says"), [
    (["venue_listing_unknown:revolut_x"], "/venues", "Revolut X"),
    (["venue_listing_unknown:revolut_x", "coingecko: HTTP 429"], "/research", "μερικά δεδομένα"),
])  # fmt: skip
def test_a_partial_scan_is_explained(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch, warnings: list, link: str, says: str) -> None:
    from app.core.config import get_settings
    from app.core.db import utcnow
    from app.models import ResearchCycle
    from app.services import health

    monkeypatch.setattr(get_settings(), "research_scheduler_enabled", True)
    with session_factory()() as db:
        db.add(ResearchCycle(status="partial", trigger="manual", engine_version="test", started_at=utcnow(), finished_at=utcnow(), data_warnings=warnings))
        db.commit()
        now, week = health.check_research(db, utcnow())
    assert now["status"] == "ok" and now["link"] == link and says in now["detail"]
    assert week["detail"].startswith("1 κύκλος: 0 πλήρεις, 1 με μερικά")


def test_personal_details_are_refused_in_what_is_published() -> None:
    import importlib.util
    from pathlib import Path

    file = Path(__file__).resolve().parents[2] / "tools" / "check_private.py"
    spec = importlib.util.spec_from_file_location("check_private", file)
    assert spec and spec.loader
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    for bad in ("someone@" + "gmail.com", "+30 69" + "12345678", "/Us" + "ers/maria/x", "C:" + "\\Users\\maria"):
        assert tool.in_text(bad), bad
    for fine in ("owner@example.com", "/home/user/goldseeker", "0.6912345678", "1690000000000", "noreply@anthropic.com"):
        assert not tool.in_text(fine), fine
    assert tool.NOREPLY.match("noreply@github.com") and tool.NOREPLY.match("1+a@users.noreply.github.com")
    assert not tool.NOREPLY.match("a@example.com")
