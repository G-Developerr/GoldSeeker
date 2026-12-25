# ruff: noqa: E501
"""Regression tests for the problems found by the backend audit."""

from __future__ import annotations

import json
import random
import re
import smtplib
import sqlite3
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import anthropic
import httpx
import httpx2
import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import desktop
from app.ai import claude as claude_ai
from app.core import security
from app.core.config import get_settings
from app.core.crypto import Cipher, generate_key, reset_cipher
from app.core.db import Base, configure_engine, session_factory, sqlite_file, sqlite_url, utcnow
from app.models import (
    AssetAssessment,
    AssetFundamentals,
    AssetPriceHistory,
    BackupRun,
    ProviderStatus,
    ResearchCycle,
    SignalLedgerEntry,
    SignalOutcome,
    SpendLedgerEntry,
    WatchlistItem,
)
from app.providers import rss
from app.providers.base import ProviderUnavailable
from app.providers.coingecko import CoinGecko
from app.providers.defillama import DefiLlama
from app.providers.github import GitHub
from app.services import (
    agent,
    app_settings,
    automation,
    backtest,
    backups,
    channels,
    correlation,
    daily_report,
    fundamentals,
    health,
    listings,
    news,
    notifications,
    outcomes,
    portfolio,
    research,
    scheduler,
    scoring,
    spend_guard,
    watchlist,
)
from app.services.venues import seed_venues
from tests.conftest import OWNER
from tests.market_fakes import FakeMarket, default_coins, supply_chart
from tests.test_phase3 import KW, RSS, _llama_handler
from tests.test_phase5 import Fakes, _enable, _user
from tests.test_phase5 import _cycle as _cycle5
from tests.test_phase6 import T0, _signal, fake_source, linear

NIGHT = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)  # 00:00 Athens (quiet hours)
MORNING = datetime(2026, 12, 22, 7, 0, tzinfo=UTC)  # 09:00 Athens
CLAUDE_KEY = "sk-ant-" + "x" * 40


def _bare_cycle(db: Session, **kw) -> ResearchCycle:  # type: ignore[no-untyped-def]
    at = kw.pop("at", utcnow())
    c = ResearchCycle(**{"trigger": "manual", "status": "completed", "started_at": at, "finished_at": at,
                         "heartbeat_at": at, "engine_version": "t", "market": {}, **kw})
    db.add(c)
    db.flush()
    return c


# ---------------------------------------------------------------- 1, 8, 10: backups


@pytest.fixture
def file_db(tmp_path: Path):  # type: ignore[no-untyped-def]
    """A real database file: the in-memory test database has a single shared connection."""
    url = get_settings().database_url
    if url.startswith("sqlite"):
        engine = configure_engine(f"sqlite:///{(tmp_path / 'snap.db').as_posix()}")
        Base.metadata.create_all(engine)
    with session_factory()() as s:
        yield s
    if url.startswith("sqlite"):
        engine.dispose()
        configure_engine(url)


def test_backup_is_one_snapshot_while_the_app_writes(file_db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    db = file_db
    _user(db)
    real, written = backups._raw_table, []

    def raw_table(t, md):  # type: ignore[no-untyped-def]
        if t.name == "asset_assessments" and not written:
            written.append(1)
            with session_factory()() as other:  # a research cycle saves its results mid-backup
                c = _bare_cycle(other)
                other.add(AssetAssessment(cycle_id=c.id, coingecko_id="sol", symbol="SOL", name="Solana", stage="analysed"))
                other.commit()
        return real(t, md)

    monkeypatch.setattr(backups, "_raw_table", raw_table)
    data = backups.dump(db)
    db.rollback()
    assert written and data["counts"]["research_cycles"] == 0 and data["counts"]["asset_assessments"] == 0
    assert db.scalar(select(func.count()).select_from(AssetAssessment)) == 1  # the write itself went through


def _repack(blob: bytes, change) -> bytes:  # type: ignore[no-untyped-def]
    import gzip

    data = json.loads(gzip.decompress(backups.decrypt_blob(blob)))
    change(data)
    return backups.encrypt_blob(gzip.compress(json.dumps(data).encode()))


def test_drill_refuses_a_backup_that_restore_would_refuse(db: Session) -> None:
    c = _bare_cycle(db)
    db.add(AssetAssessment(cycle_id=c.id, coingecko_id="sol", symbol="SOL", name="Solana", stage="analysed"))
    db.commit()
    run = backups.create(db)
    path = backups.file_path(db, run.file_name or "")

    def orphan(data: dict) -> None:
        data["tables"]["research_cycles"]["rows"] = []
        data["counts"]["research_cycles"] = 0

    blob = _repack(path.read_bytes(), orphan)
    with pytest.raises(backups.BackupError, match="asset_assessments"):
        backups.verify(blob)


def test_interrupted_backup_and_drill_are_failures(db: Session) -> None:
    _user(db)
    now = utcnow()
    backups.save_config(db, schedule="weekly", keep=3, folder=None)
    backups.create(db, "manual", now - timedelta(hours=7))
    db.add(BackupRun(kind="backup", trigger="scheduled", started_at=now - timedelta(hours=7), status="running", detail={}))
    db.add(BackupRun(kind="drill", trigger="scheduled", started_at=now - timedelta(hours=7), status="running", detail={}))
    db.commit()
    assert backups.is_due(db, now) and backups.drill_due(db, now)  # not in a week
    drill = next(c for c in health.check_backups(db, now) if c["key"] == "drill")
    assert drill["status"] == "unknown" and "Πέτυχε" not in drill["detail"]
    assert backups.release_interrupted(db) == 2  # what the app does when it starts
    runs = db.scalars(select(BackupRun).where(BackupRun.trigger == "scheduled")).all()
    assert {r.status for r in runs} == {"failed"} and all(r.error == backups.INTERRUPTED for r in runs)
    drill = next(c for c in health.check_backups(db, now) if c["key"] == "drill")
    assert drill["status"] == "critical"


def test_startup_releases_interrupted_backups(client: TestClient) -> None:
    from app.main import create_app

    with session_factory()() as s:
        s.add(BackupRun(kind="backup", trigger="scheduled", started_at=utcnow(), status="running", detail={}))
        s.commit()
    with TestClient(create_app()):
        pass
    with session_factory()() as s:
        assert s.scalar(select(BackupRun.status)) == "failed"


def test_database_error_during_backup_is_recorded(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import text

    def broken(session: Session) -> dict:
        session.execute(text("SELECT * FROM no_such_table"))  # leaves a PostgreSQL transaction aborted
        return {}

    monkeypatch.setattr(backups, "pack", broken)
    with pytest.raises(backups.BackupError):
        backups.create(db)
    run = db.scalars(select(BackupRun)).one()
    assert run.status == "failed" and run.finished_at is not None


def test_unreadable_file_is_a_failed_drill(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    name = backups.create(db).file_name

    def denied(self: Path) -> bytes:
        raise PermissionError(13, "secret path")

    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(backups.BackupError, match="PermissionError"):
        backups.drill(db)
    run = db.scalars(select(BackupRun).where(BackupRun.kind == "drill")).one()
    assert run.status == "failed" and run.error == "PermissionError" and run.file_name == name


def test_retention_never_deletes_the_new_file_or_the_restore_source(db: Session) -> None:
    _user(db)
    backups.save_config(db, schedule="daily", keep=3, folder=None)
    t0 = utcnow()
    names = [backups.create(db, "manual", t0 + timedelta(days=i)).file_name for i in range(3)]
    # The clock was wrong: every existing file is "from the future".
    late = backups.create(db, "manual", t0 - timedelta(days=30))
    files = {f["name"] for f in backups.list_files(db)}
    assert late.status == "ok" and late.file_name in files and len(files) == 3
    assert names[0] not in files

    oldest = min(files)
    blob = backups.file_path(db, oldest).read_bytes()
    backups.restore(db, blob, "manual", now=t0 + timedelta(days=9), file_name=oldest)
    after = {f["name"] for f in backups.list_files(db)}
    assert files < after and len(after) == 4  # the safety copy was added, nothing was removed


# ---------------------------------------------------------------- 9: recovery key


def test_recovery_key_holds_every_key_after_a_rotation(owner_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    old_blob = backups.file_path(db, backups.create(db).file_name or "").read_bytes()
    monkeypatch.setenv("GOLDSEEKER_ENCRYPTION_KEYS", f"{generate_key()},{get_settings().encryption_keys}")
    get_settings.cache_clear()
    reset_cipher()
    r = owner_client.post("/api/system/recovery-key", json={"password": OWNER["password"]}).json()
    assert r["keys"] == 2 and r["key"] == get_settings().encryption_keys
    assert len(Cipher.from_config(r["key"]).keys) == 2
    # On another computer, with only the recovery text, the older backup still opens.
    monkeypatch.setenv("GOLDSEEKER_ENCRYPTION_KEYS", r["key"])
    get_settings.cache_clear()
    reset_cipher()
    assert backups.verify(old_blob)[1].rows > 0


# ---------------------------------------------------------------- 2: fundamentals


def _phase3(cg_fail: bool = False, llama_fail: bool = False, gh_fail: bool = False, archived: bool = False,
            calls: list[str] | None = None) -> fundamentals.Phase3Factory:
    detail = {
        "id": "sol", "links": {"homepage": [], "repos_url": {"github": ["https://github.com/sol/core"]}},
        "market_data": {"circulating_supply": 100.0, "market_cap": {"eur": 1000.0}, "fully_diluted_valuation": {"eur": 1000.0}},
    }

    def cg(r: httpx.Request) -> httpx.Response:
        if cg_fail:
            return httpx.Response(429)
        return httpx.Response(200, json=supply_chart() if r.url.path.endswith("/market_chart") else detail)

    def gh(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request.url.path)
        if gh_fail:
            return httpx.Response(503)
        if "stats" in request.url.path:
            return httpx.Response(200, json={"all": [1] * 52})
        return httpx.Response(200, json={"full_name": "sol/core", "archived": archived,
                                         "pushed_at": utcnow().isoformat().replace("+00:00", "Z")})

    def llama(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if llama_fail else _llama_handler(request)

    fundamentals.clear_cache()
    return lambda: fundamentals.Phase3Providers(
        CoinGecko(transport=httpx.MockTransport(cg), **KW),
        DefiLlama(transport=httpx.MockTransport(llama), **KW),
        GitHub(transport=httpx.MockTransport(gh), **KW),
    )


def _expire(db: Session) -> None:
    row = db.get(AssetFundamentals, "sol")
    assert row is not None
    row.retrieved_at = utcnow() - timedelta(hours=25)
    row.data = {**row.data, "attempted_at": (utcnow() - timedelta(hours=25)).isoformat()}
    db.commit()


def test_code_veto_survives_a_coingecko_outage(db: Session) -> None:
    flags, _ = research._fundamental_flags(db, "sol", _phase3(archived=True))
    assert "code_archived" in {f["code"] for f in flags or []}
    _expire(db)
    calls: list[str] = []
    flags, errors = research._fundamental_flags(db, "sol", _phase3(cg_fail=True, archived=True, calls=calls))
    assert calls and errors == ["CoinGecko"]  # GitHub was still asked, with the known link
    assert "code_archived" in {f["code"] for f in flags or []}
    _expire(db)
    flags, errors = research._fundamental_flags(db, "sol", _phase3(cg_fail=True, gh_fail=True))
    assert errors == ["CoinGecko", "GitHub"] and "code_archived" in {f["code"] for f in flags or []}


def test_a_source_that_never_answered_makes_fundamentals_unknown(db: Session) -> None:
    flags, errors = research._fundamental_flags(db, "sol", _phase3(llama_fail=True))
    assert flags is None and errors == ["DeFiLlama"]  # not "no red flags": 100/100
    _expire(db)
    flags, errors = research._fundamental_flags(db, "sol", _phase3(llama_fail=True))
    assert flags is None  # still never answered
    _expire(db)
    flags, errors = research._fundamental_flags(db, "sol", _phase3())
    assert flags == [] and errors == []
    _expire(db)
    # It once said "no DeFi activity": a later outage does not turn that into unknown.
    flags, errors = research._fundamental_flags(db, "sol", _phase3(llama_fail=True))
    assert flags == [] and errors == ["DeFiLlama"]


def test_known_veto_applies_even_when_another_source_is_unknown(db: Session) -> None:
    flags, _ = research._fundamental_flags(db, "sol", _phase3(llama_fail=True, archived=True))
    score, vetoes, _ = scoring.fundamentals_score(flags)
    assert vetoes == ["code_archived"] and score == 0
    db.query(AssetFundamentals).delete()
    db.commit()
    assert research._fundamental_flags(db, "sol", _phase3(gh_fail=True)) == (None, ["GitHub"])


# ---------------------------------------------------------------- 3, 7: invalidation alerts


def _level_cycles(db: Session, prices: list[tuple[float, float]], start: datetime | None = None) -> list[ResearchCycle]:
    """Cycles 3 hours apart; each has a price and the level computed from that price (always below it)."""
    t = start or utcnow() - timedelta(hours=3 * len(prices))
    out = []
    for i, (price, inv) in enumerate(prices):
        assert inv < price
        out.append(_cycle5(db, t + timedelta(hours=3 * i), [{"id": "ethereum", "symbol": "ETH", "stage": "analysed", "price": price, "inv": inv}]))
    return out


def test_broken_invalidation_alerts_for_held_and_watched_assets(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    db.add(WatchlistItem(user_id=u.id, coingecko_id="ethereum", symbol="ETH", name="Ethereum"))
    db.commit()
    _level_cycles(db, [(336.0, 325.0)])
    portfolio.add_transaction(db, u, kind="buy", symbol="ETH", quantity=D("1"), price_eur=D("336"), fee_eur=D("0"),
                              executed_at=utcnow() - timedelta(hours=2), coingecko_id="ethereum")
    f = Fakes()
    automation.check_holdings(db, u, f)
    automation.check_watchlist(db, u, f)
    assert notifications.items(db, u) == []  # one cycle: there is no earlier level to break
    _level_cycles(db, [(208.0, 180.0)], utcnow())
    automation.check_holdings(db, u, f)
    automation.check_watchlist(db, u, f)
    assert {n.kind for n in notifications.items(db, u)} == {"holding"}  # one message, though it is also watched
    it = watchlist.items(db, u)[0]
    assert [a["code"] for a in it["alerts"]] == ["invalidated"] and "325,00 €" in it["alerts"][0]["label"]
    assert it["invalidation_reference_eur"] == 325.0 and it["invalidation_eur"] == 180.0


def test_reference_level_is_never_from_the_same_cycle_and_includes_the_signal(db: Session) -> None:
    cycles = _level_cycles(db, [(336.0, 300.0), (330.0, 290.0), (320.0, 280.0)])
    last = cycles[-1]
    assert watchlist.fixed_invalidation(db, "ethereum", cycles[0].id, cycles[0].started_at) is None
    assert watchlist.fixed_invalidation(db, "ethereum", last.id, last.started_at) == 290.0

    def signal(c: ResearchCycle, inv: float) -> None:
        db.add(SignalLedgerEntry(cycle_id=c.id, created_at=c.started_at, symbol="ETH", coingecko_id="ethereum", status="x",
                                 price_eur_at_publication=336.0, price_retrieved_at=c.started_at, technical_score=70,
                                 invalidation=inv, thesis={}, engine_version="t"))
        db.commit()

    signal(last, 319.0)
    assert watchlist.fixed_invalidation(db, "ethereum", last.id, last.started_at) == 290.0  # its own signal does not count
    signal(cycles[0], 325.0)
    assert watchlist.fixed_invalidation(db, "ethereum", last.id, last.started_at) == 325.0


def test_near_invalidation_is_one_notification_not_one_per_cycle(db: Session) -> None:
    u = _user(db)
    db.add(WatchlistItem(user_id=u.id, coingecko_id="ethereum", symbol="ETH", name="Ethereum"))
    db.commit()
    start = utcnow() - timedelta(hours=4)
    for i in range(5):  # the level moves by a few cents every cycle
        _level_cycles(db, [(100.0 + i / 100, 98.0 + i / 100)], start + timedelta(minutes=45 * i))
        automation.check_watchlist(db, u, Fakes())
    assert len([n for n in notifications.items(db, u) if n.kind == "watchlist"]) == 1


# ---------------------------------------------------------------- 4: RSS


BAD_ITEMS = b"""<item><title>Bad link</title><link>https://[bad/x</link></item>
<item><title>Bad date</title><link>https://news.example/bad-date</link><pubDate>Fri, 31 Dec 9999 23:59:59 -1200</pubDate></item>"""


def _with_bad_items() -> bytes:
    return re.sub(rb"<item>", BAD_ITEMS + b"<item>", RSS, count=1)


def test_one_malformed_item_does_not_lose_the_feed() -> None:
    good = {h.url for h in rss.parse_feed("x", RSS)}
    got = rss.parse_feed("x", _with_bad_items())
    assert good and {h.url for h in got} == good | {"https://news.example/bad-date"}
    assert next(h for h in got if h.url.endswith("bad-date")).published_at is None


def test_one_broken_feed_does_not_stop_the_others(db: Session) -> None:
    news.reset_state()

    class Broken:
        feed = rss.FEEDS[1]

        def headlines(self) -> list[rss.Headline]:
            raise RuntimeError("surprise")

        def close(self) -> None:
            pass

    def feeds() -> list:
        ok = rss.RssFeed(rss.FEEDS[0], transport=httpx.MockTransport(lambda r: httpx.Response(200, content=RSS)), **KW)
        return [Broken(), ok]

    assert news.refresh(db, feeds) == 2
    state = news.feed_state()
    assert state[rss.FEEDS[1].key]["ok"] is False and "RuntimeError" in str(state[rss.FEEDS[1].key]["error"])
    assert state[rss.FEEDS[0].key]["ok"] is True


# ---------------------------------------------------------------- 5: outcomes


FLAT = linear({"SOLUSDT": (100.0, 0.1), "BTCUSDT": (50_000.0, 0.0), "ETHUSDT": (100.0, 0.0), "EURUSDT": (1.0, 0.0)})


def _failing_source(down: set[str] | None):  # type: ignore[no-untyped-def]
    """`down` = pairs whose request fails; None = the whole of Binance."""
    real = fake_source(FLAT)

    def src(pair: str, interval: str, start: datetime, end: datetime):  # type: ignore[no-untyped-def]
        if down is None or pair in down:
            raise ProviderUnavailable("binance: network error")
        return real(pair, interval, start, end)

    return src


def test_offline_computer_never_writes_an_outcome(db: Session) -> None:
    _signal(db)
    for days in (2, 6, 20):  # long after the due date, always offline
        assert outcomes.evaluate_due(db, _failing_source(None), T0 + timedelta(days=days)) == 0
    assert outcomes.evaluate_due(db, fake_source(FLAT), T0 + timedelta(days=20, minutes=15)) == 2
    assert {o.status for o in db.scalars(select(SignalOutcome))} == {"done"}


@pytest.mark.parametrize("pair", ["EURUSDT", "BTCUSDT", "ETHUSDT"])
def test_failed_reference_pair_is_retried_not_stored_as_missing(db: Session, pair: str) -> None:
    _signal(db)
    now = T0 + timedelta(days=2)
    assert outcomes.evaluate_due(db, _failing_source({pair}), now) == 0
    assert outcomes.evaluate_due(db, fake_source(FLAT), now + timedelta(minutes=15)) == 1
    o = db.scalars(select(SignalOutcome)).one()
    assert o.return_eur_pct is not None and o.btc_return_eur_pct is not None and o.eth_return_eur_pct is not None
    assert not app_settings.get_setting(db, outcomes.FAILING_KEY)


def test_a_pair_that_keeps_failing_is_given_up_after_three_days(db: Session) -> None:
    _signal(db)
    src, now = _failing_source({"SOLUSDT"}), T0 + timedelta(days=5)
    assert outcomes.evaluate_due(db, src, now) == 0
    assert outcomes.evaluate_due(db, src, now + timedelta(days=2)) == 0
    assert outcomes.evaluate_due(db, src, now + timedelta(days=3)) == 1
    o = db.scalars(select(SignalOutcome)).one()
    assert (o.horizon_days, o.status, o.reason, o.return_pct) == (1, "unavailable", "provider_error", None)


# ---------------------------------------------------------------- 6: held messages


def test_held_messages_wait_for_the_connection(db: Session) -> None:
    u = _user(db)
    _enable(db, u)
    notifications.notify(db, u, "watchlist", "w", "Ειδοποίηση", "B", factory=Fakes(), now=NIGHT)
    offline = Fakes(fail=True)  # Telegram fails, email works
    assert notifications.flush_held(db, u, offline, now=MORNING) == 1
    n = notifications.items(db, u)[0]
    assert n.deliveries == {"push": "off", "telegram": "held", "email": "sent"} and n.delivery_error
    assert health.check_notifications(db, MORNING)["status"] == "warning"
    online = Fakes()
    assert notifications.flush_held(db, u, online, now=MORNING + timedelta(minutes=1)) == 0  # no storm of attempts
    assert notifications.flush_held(db, u, online, now=MORNING + timedelta(minutes=6)) == 1
    db.refresh(n)
    assert n.deliveries == {"push": "off", "telegram": "sent", "email": "sent"} and n.delivery_error is None
    assert len(online.ch["telegram"].sent) == 1 and online.ch["email"].sent == []


def test_held_message_is_sent_even_when_the_app_was_closed_for_days(db: Session) -> None:
    u = _user(db)
    _enable(db, u)
    notifications.notify(db, u, "watchlist", "w", "Ειδοποίηση", "B", factory=Fakes(), now=NIGHT)
    assert notifications.flush_held(db, u, Fakes(), now=MORNING + timedelta(days=5)) == 2


def test_a_dead_channel_is_given_up_in_the_end(db: Session) -> None:
    u = _user(db)
    _enable(db, u)
    notifications.set_prefs(db, u, {"channels": {"email": False}, "quiet": {"start": "00:00", "end": "00:01"}})
    notifications.notify(db, u, "watchlist", "w", "Ειδοποίηση", "B", factory=Fakes(), now=NIGHT)
    now, bad = MORNING, Fakes(fail=True)
    for _ in range(24 * 4):
        notifications.flush_held(db, u, bad, now=now)
        now += timedelta(hours=1, seconds=1)
    assert notifications.items(db, u)[0].deliveries["telegram"] == "failed"


# ---------------------------------------------------------------- 11: password guessing, 2FA replay


def test_password_prompts_are_rate_limited(owner_client: TestClient) -> None:
    for path, body in (
        ("/api/auth/password", {"current_password": "wrong", "new_password": "New-Strong-Pass-42"}),
        ("/api/auth/totp/disable", {"password": "wrong", "code": "000000"}),
        ("/api/privacy/delete-financial-data", {"password": "wrong", "confirm": "DELETE"}),
    ):
        codes = [owner_client.post(path, json=body).status_code for _ in range(7)]
        assert codes == [400] * 5 + [429] * 2, path


def _enable_totp(c: TestClient) -> str:
    secret = pyotp.parse_uri(c.post("/api/auth/totp/begin").json()["otpauth_uri"]).secret
    assert secret
    assert c.post("/api/auth/totp/confirm", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    return secret


def test_a_2fa_code_works_once(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    c, t0 = owner_client, time.time()
    monkeypatch.setattr(security.time, "time", lambda: t0)
    secret = _enable_totp(c)
    code = pyotp.TOTP(secret).at(int(t0))
    assert c.post("/api/auth/login", json={**OWNER, "totp_code": code}).status_code == 200
    r = c.post("/api/auth/login", json={**OWNER, "totp_code": code})
    assert r.status_code == 401 and "χρησιμοποιήθηκε" in r.json()["detail"]
    older = pyotp.TOTP(secret).at(int(t0) - 30)
    assert c.post("/api/auth/login", json={**OWNER, "totp_code": older}).status_code == 401
    monkeypatch.setattr(security.time, "time", lambda: t0 + 30)
    assert c.post("/api/auth/login", json={**OWNER, "totp_code": pyotp.TOTP(secret).at(int(t0) + 30)}).status_code == 200


def test_disabling_2fa_never_says_which_part_was_wrong(owner_client: TestClient) -> None:
    secret = _enable_totp(owner_client)
    code = pyotp.TOTP(secret).now()
    wrong = "000000" if code != "000000" else "111111"
    a = owner_client.post("/api/auth/totp/disable", json={"password": "wrong", "code": code})
    b = owner_client.post("/api/auth/totp/disable", json={"password": OWNER["password"], "code": wrong})
    assert a.status_code == b.status_code == 400 and a.json() == b.json()
    ok = owner_client.post("/api/auth/totp/disable", json={"password": OWNER["password"], "code": pyotp.TOTP(secret).now()})
    assert ok.status_code == 200


# ---------------------------------------------------------------- 12: Rule #1 and timeouts


def _claude(handler, sent: list[int]) -> claude_ai.ClaudeChat:  # type: ignore[no-untyped-def]
    def h(request: httpx2.Request) -> httpx2.Response:
        sent.append(1)
        return handler(request)

    chat = claude_ai.ClaudeChat(CLAUDE_KEY)
    assert chat._client.max_retries == 0
    chat._client = anthropic.Anthropic(api_key=CLAUDE_KEY, max_retries=chat._client.max_retries,
                                       http_client=httpx2.Client(transport=httpx2.MockTransport(h)))
    return chat


def _raise(exc_type):  # type: ignore[no-untyped-def]
    def h(request: httpx2.Request) -> httpx2.Response:
        raise exc_type("x", request=request)

    return h


def _ask_claude(db: Session, monkeypatch: pytest.MonkeyPatch, handler) -> tuple[int, list[SpendLedgerEntry], D]:  # type: ignore[no-untyped-def]
    u = _user(db)
    spend_guard.set_budget(db, "anthropic", D("5"), u.id)
    monkeypatch.setattr(agent, "get_claude_key", lambda _db: CLAUDE_KEY)
    sent: list[int] = []
    with pytest.raises(LookupError):
        agent._try_claude(db, "Τζίνι", "Τι κάνει το BTC;", {"a": 1}, lambda _k: _claude(handler, sent))
    reserve = claude_ai.max_cost_eur(agent.system_prompt("Τζίνι"), agent._llm_messages(db, "Τι κάνει το BTC;", {"a": 1}))
    return len(sent), list(db.scalars(select(SpendLedgerEntry))), reserve


@pytest.mark.parametrize("handler", [
    _raise(httpx2.ReadTimeout), _raise(httpx2.RemoteProtocolError), lambda _r: httpx2.Response(504, json={}),
])
def test_paid_call_without_an_answer_is_recorded_at_the_reserve_and_not_retried(db: Session, monkeypatch: pytest.MonkeyPatch, handler) -> None:  # type: ignore[no-untyped-def]
    sent, ledger, reserve = _ask_claude(db, monkeypatch, handler)
    assert sent == 1 and len(ledger) == 1
    assert ledger[0].amount_eur == reserve and "ανώτατο" in ledger[0].description


@pytest.mark.parametrize("handler", [
    _raise(httpx2.ConnectError), _raise(httpx2.ConnectTimeout), lambda _r: httpx2.Response(429, json={}),
])
def test_a_call_that_was_never_accepted_costs_nothing(db: Session, monkeypatch: pytest.MonkeyPatch, handler) -> None:  # type: ignore[no-untyped-def]
    sent, ledger, _ = _ask_claude(db, monkeypatch, handler)
    assert sent == 1 and ledger == []


# ---------------------------------------------------------------- 13: daily report notification


def test_report_opened_early_is_still_announced_once(db: Session) -> None:
    u = _user(db)
    early = datetime(2026, 12, 21, 22, 30, tzinfo=UTC)  # 00:30 Athens
    _cycle5(db, early - timedelta(hours=1), [{"id": "sol"}])
    assert daily_report.build(db, early) is not None  # opened from the app
    skipped = automation.jobs.SKIPPED
    assert automation.ensure_daily_report(db, early, Fakes()) is skipped  # not before the chosen hour
    assert notifications.items(db, u) == []
    assert automation.ensure_daily_report(db, MORNING, Fakes()) is not skipped
    assert automation.ensure_daily_report(db, MORNING + timedelta(minutes=1), Fakes()) is skipped
    assert [n.dedup_key for n in notifications.items(db, u)] == ["daily:2026-12-22"]


# ---------------------------------------------------------------- 14: a killed cycle


def test_scheduler_retries_a_killed_cycle_after_thirty_minutes(db: Session) -> None:
    seed_venues(db)
    beat = utcnow() - timedelta(minutes=31)
    dead = _bare_cycle(db, status="running", at=beat, finished_at=None)
    db.commit()
    fm = FakeMarket(default_coins())
    new_id = scheduler.run_if_due(fm.factory(), lambda: None)
    assert new_id is not None and new_id != dead.id
    db.expire_all()
    dead = db.get(ResearchCycle, dead.id)  # type: ignore[assignment]
    assert dead.status == "failed" and dead.finished_at == dead.heartbeat_at and "Διακόπηκε" in (dead.error or "")


def test_scheduler_leaves_a_live_cycle_alone(db: Session) -> None:
    c = _bare_cycle(db, status="running", at=utcnow() - timedelta(minutes=29), finished_at=None)
    db.commit()
    assert scheduler.run_if_due(FakeMarket(default_coins()).factory(), lambda: None) is None
    db.refresh(c)
    assert c.status == "running"


# ---------------------------------------------------------------- 15 and paths: desktop


def test_missing_key_next_to_a_database_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = desktop.ensure_key(tmp_path)
    (tmp_path / desktop.DB_FILE).write_bytes(b"existing data")
    (tmp_path / desktop.KEY_FILE).unlink()
    with pytest.raises(desktop.KeyFileError, match="κλειδί ανάκτησης"):
        desktop.ensure_key(tmp_path)
    assert not (tmp_path / desktop.KEY_FILE).exists()
    (tmp_path / desktop.KEY_FILE).write_text(f"{key},{generate_key()}\n")  # what the recovery page gives
    assert len(Cipher.from_config(desktop.ensure_key(tmp_path)).keys) == 2


def test_migrations_run_in_a_folder_with_a_percent_sign(tmp_path: Path) -> None:
    folder = tmp_path / "100% mine %20"
    folder.mkdir()
    url = sqlite_url(folder / "x.db")
    desktop.migrate(url)
    with sqlite3.connect(folder / "x.db") as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()
    assert sqlite_file(url) == folder / "x.db"  # backups go next to it, health measures it
    assert sqlite_file("sqlite://") is None and sqlite_file("sqlite:///:memory:") is None
    assert sqlite_file("postgresql+psycopg://u@h/x") is None


# ---------------------------------------------------------------- smaller issues


def test_health_does_not_blame_sources_nobody_asked(db: Session) -> None:
    now = utcnow()
    db.add(ProviderStatus(provider_key="defillama", last_success_at=now - timedelta(days=5), total_calls=5, total_failures=0, consecutive_failures=0))
    db.commit()
    assert health.check_providers(db, now)["status"] == "ok"
    db.add(ProviderStatus(provider_key="github_public", last_success_at=now - timedelta(days=5), last_failure_at=now,
                          total_calls=5, total_failures=1, consecutive_failures=1))
    db.commit()
    c = health.check_providers(db, now)
    assert c["status"] == "warning" and "github_public" in c["detail"] and "defillama" not in c["detail"]


def test_health_text_in_greek_form(tmp_path: Path) -> None:
    now = utcnow()
    assert health._ago(now, now - timedelta(minutes=95)) == "πριν από 1 ώρα"
    assert health._ago(now, now - timedelta(minutes=2)) == "πριν από 2 λεπτά"
    assert health._ago(now, now - timedelta(hours=5)) == "πριν από 5 ώρες"
    assert health._size(130_150) == "127,1 KB" and health._size(12) == "12 B"
    assert re.match(r"^\d+,\d GB ελεύθερα", health.check_disk(str(tmp_path))["detail"])


def test_email_password_with_greek_letters_gives_a_clear_error() -> None:
    secret = "κωδικός-μυστικός"

    class Server:
        def __enter__(self) -> Server:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def login(self, user: str, password: str) -> None:
            smtplib.SMTP.auth_plain(self)  # type: ignore[arg-type]
            password.encode("ascii")

        user, password = "me", secret

    ch = channels.EmailChannel(channels.EmailConfig("h", 587, "starttls", "me", secret, "a@example.com", "a@example.com"),
                               smtp_factory=lambda _h, _p: Server())
    with pytest.raises(channels.ChannelError) as e:
        ch.send("T", "B")
    assert "ελληνικά" in str(e.value) and secret not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_missing_candle_does_not_shift_correlations(db: Session) -> None:
    rnd, closes = random.Random(1), [100.0]  # noqa: S311
    for _ in range(149):
        closes.append(closes[-1] * (1 + rnd.gauss(0, 0.03)))
    last = date(2026, 12, 20)
    days = [(last - timedelta(days=149 - i), c) for i, c in enumerate(closes)]
    gap = correlation.contiguous_closes(days[:60] + days[61:])
    assert gap == closes[61:]  # only what comes after the gap
    assert correlation.contiguous_closes(days) == closes and correlation.contiguous_closes([]) == []
    a, b = correlation._returns_by_day(last, closes), correlation._returns_by_day(last, gap)
    assert correlation.correlation(a, b) == 1.0
    recent_gap = correlation._returns_by_day(last, correlation.contiguous_closes(days[:120] + days[121:]))
    assert correlation.correlation(a, recent_gap) is None  # too few days left: unknown


def test_research_stores_only_the_unbroken_days(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.providers.binance import Binance

    seed_venues(db)
    real = Binance.klines

    def with_gap(self, symbol: str, interval: str, limit: int, **kw):  # type: ignore[no-untyped-def]
        out = real(self, symbol, interval, limit, **kw)
        return [c for i, c in enumerate(out) if i != len(out) - 41] if interval == "1d" else out

    monkeypatch.setattr(Binance, "klines", with_gap)
    research.run_cycle(db, FakeMarket(default_coins()).providers())
    rows = db.scalars(select(AssetPriceHistory)).all()
    assert rows and all(len(r.closes) == 39 for r in rows)


# ---------------------------------------------------------------- Greek texts


def test_errors_the_owner_sees_are_greek(client: TestClient, db: Session) -> None:
    greek = re.compile(r"[α-ωΑ-Ω]")
    for pw in ("short", "alllowercaseletters"):
        d = client.post("/api/auth/setup", json={"username": "owner", "password": pw}).json()["detail"]
        assert greek.search(d) and "Password" not in d
    client.post("/api/auth/setup", json=OWNER)
    d = client.post("/api/privacy/delete-financial-data", json={"password": "x", "confirm": "DELETE"}).json()["detail"]
    assert "Χρειάζονται" in d
    with pytest.raises(listings.ListingError, match="Μη έγκυρα"):
        listings.set_owner_listings(db, "revolut_app", "BTC $$$", 1)
    with pytest.raises(backtest.BacktestError, match=r"^Χρέωση ανά κίνηση \(%\): βάλε τιμή από 0 έως 2$"):
        backtest.validate({"symbols": ["BTC"], "fee_pct": 9})
    assert set(backtest.LIMIT_EL) == set(backtest.LIMITS)

