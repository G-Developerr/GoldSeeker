# ruff: noqa: E501
"""Phase 5: daily report with diff, notifications (in-app, Telegram, email), dedup, quiet hours."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import (
    AssetAssessment,
    AuditLog,
    DailyReport,
    NewsItem,
    Notification,
    ProviderSecret,
    ResearchCycle,
    SpendRequest,
    User,
    WatchlistItem,
)
from app.schemas.finance import ExpenseItem, FinancialProfile, IncomeItem, Objectives
from app.services import automation, channels, daily_report, notifications, portfolio, profile
from app.services.venues import seed_venues

# 2026-12-21 is winter time: Athens = UTC+2.
NOON = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)  # 12:00 Athens
NIGHT = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)  # 00:00 Athens (quiet hours)
MORNING = datetime(2026, 12, 22, 7, 0, tzinfo=UTC)  # 09:00 Athens


class FakeChannel:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail = fail

    def send(self, subject: str, text: str) -> None:
        if self.fail:
            raise channels.ChannelError("Το Telegram δεν απάντησε (ConnectError)")
        self.sent.append((subject, text))


class Fakes:
    def __init__(self, fail: bool = False) -> None:
        self.ch = {"telegram": FakeChannel(fail), "email": FakeChannel()}

    def __call__(self, db: Session, channel: str) -> FakeChannel:
        return self.ch[channel]


def _user(db: Session) -> User:
    u = User(username="owner", password_hash="x", role="owner")
    db.add(u)
    db.commit()
    return u


def _cycle(db: Session, started: datetime, assets: list[dict[str, Any]], regime: str = "neutral", status: str = "completed") -> ResearchCycle:
    c = ResearchCycle(trigger="scheduled", status=status, started_at=started, finished_at=started + timedelta(minutes=5),
                      heartbeat_at=started, engine_version="3.0.0", venue_key="revolut_x",
                      market={"regime": regime, "breadth_pct": 50}, candidates=sum(a.get("stage", "candidate") == "candidate" for a in assets))
    db.add(c)
    db.flush()
    for i, a in enumerate(assets):
        cg = a["id"]
        db.add(AssetAssessment(
            cycle_id=c.id, coingecko_id=cg, symbol=a.get("symbol", cg.upper()), name=cg.title(),
            stage=a.get("stage", "candidate"), reasons=[], price_eur=a.get("price", 10.0),
            price_retrieved_at=started, venue_available=True, technical_score=a.get("tech", 75),
            technical={"invalidation_eur": a.get("inv", 8.0), "support_eur": 9.0, "resistance_eur": 12.0},
            status=a.get("status", "WAIT FOR CONFIRMATION"), composite_score=a.get("score", 70),
            evaluation={"vetoes": a.get("vetoes", []), "warnings": [], "coverage": 1.0}, rank_in_cycle=i + 1,
        ))
    db.commit()
    return c


def _enable(db: Session, u: User, **kinds: bool) -> None:
    notifications.set_prefs(db, u, {"channels": {"telegram": True, "email": True}, "kinds": kinds})


# ---------------------------------------------------------------- quiet hours & dedup


def test_quiet_hours_wrap_midnight_and_can_be_off(db: Session) -> None:
    u = _user(db)
    p = notifications.get_prefs(db, u)  # default 23:00-08:00 Athens
    assert notifications.in_quiet_hours(p, NIGHT) and not notifications.in_quiet_hours(p, NOON)
    assert notifications.in_quiet_hours(p, datetime(2026, 12, 22, 5, 59, tzinfo=UTC))  # 07:59
    assert not notifications.in_quiet_hours(p, datetime(2026, 12, 22, 6, 0, tzinfo=UTC))  # 08:00
    p = notifications.set_prefs(db, u, {"quiet": {"start": "13:00", "end": "15:00"}})
    assert notifications.in_quiet_hours(p, datetime(2026, 12, 21, 11, 30, tzinfo=UTC))
    p = notifications.set_prefs(db, u, {"quiet": {"enabled": False}})
    assert not notifications.in_quiet_hours(p, NIGHT)
    with pytest.raises(notifications.PrefsError):
        notifications.set_prefs(db, u, {"quiet": {"start": "25:00"}})


def test_dedup_within_window(db: Session) -> None:
    u = _user(db)
    f = Fakes()
    a = notifications.notify(db, u, "watchlist", "k1", "T", "B", factory=f, now=NOON)
    assert a is not None and a.deliveries == {"push": "off", "telegram": "off", "email": "off"}  # channels off by default
    assert notifications.notify(db, u, "watchlist", "k1", "T", "B", factory=f, now=NOON + timedelta(hours=5)) is None
    assert notifications.notify(db, u, "watchlist", "k1", "T", "B", factory=f, now=NOON + timedelta(hours=25)) is not None
    assert notifications.unread_count(db, u) == 2
    assert f.ch["telegram"].sent == []


def test_delivery_respects_channels_kinds_and_failures(db: Session) -> None:
    u = _user(db)
    _enable(db, u, system=False)
    f = Fakes()
    n = notifications.notify(db, u, "opportunity", "o1", "Πιθανή ευκαιρία: SOL", "κείμενο", factory=f, now=NOON)
    assert n is not None and n.deliveries == {"push": "off", "telegram": "sent", "email": "sent"}
    assert f.ch["telegram"].sent == [("Πιθανή ευκαιρία: SOL", "κείμενο")]
    off = notifications.notify(db, u, "system", "s1", "T", "B", factory=f, now=NOON)
    assert off is not None and off.deliveries["telegram"] == "off"  # kind not sent outside the app
    bad = Fakes(fail=True)
    n2 = notifications.notify(db, u, "news", "n1", "T", "B", factory=bad, now=NOON)
    assert n2 is not None and n2.deliveries == {"push": "off", "telegram": "held", "email": "sent"}  # tried again later
    assert n2.delivery_error and "Telegram" in n2.delivery_error
    assert db.get(Notification, n2.id) is not None  # in-app kept even when a channel fails


def test_quiet_hours_hold_then_one_digest(db: Session) -> None:
    u = _user(db)
    _enable(db, u)
    f = Fakes()
    for i in range(3):
        n = notifications.notify(db, u, "watchlist", f"w{i}", f"Ειδοποίηση {i}", "B", factory=f, now=NIGHT)
        assert n is not None and n.deliveries["telegram"] == "held"
    crit = notifications.notify(db, u, "news", "c1", "Hack", "B", severity="critical", factory=f, now=NIGHT)
    assert crit is not None and crit.deliveries["telegram"] == "held"  # quiet is quiet by default
    assert notifications.flush_held(db, u, f, now=NIGHT + timedelta(hours=1)) == 0
    assert f.ch["telegram"].sent == []
    assert notifications.flush_held(db, u, f, now=MORNING) == 8  # 4 items x 2 channels
    subject, text = f.ch["telegram"].sent[0]
    assert len(f.ch["telegram"].sent) == 1 and ": 4" in subject and "Ειδοποίηση 2" in text
    assert notifications.flush_held(db, u, f, now=MORNING) == 0  # nothing sent twice
    notifications.set_prefs(db, u, {"critical_during_quiet": True})
    c2 = notifications.notify(db, u, "news", "c2", "Hack 2", "B", severity="critical", factory=f, now=NIGHT + timedelta(days=1))
    assert c2 is not None and c2.deliveries["telegram"] == "sent"


def test_mark_read_and_prune(db: Session) -> None:
    u = _user(db)
    for i in range(3):
        notifications.notify(db, u, "daily", f"d{i}", "T", "B", now=NOON - timedelta(days=200 * (i == 0)))
    first = notifications.items(db, u)[0]
    notifications.mark_read(db, u, first.id)
    assert notifications.unread_count(db, u) == 2
    assert notifications.mark_all_read(db, u) == 2
    notifications.prune(db, now=NOON)
    assert len(notifications.items(db, u)) == 2  # the 200-day-old read one is gone
    with pytest.raises(LookupError):
        notifications.mark_read(db, u, 9999)


# ---------------------------------------------------------------- daily report


def test_daily_report_diff(db: Session) -> None:
    _cycle(db, NOON - timedelta(hours=3), [
        {"id": "sol", "score": 70, "inv": 8.0},
        {"id": "ada", "score": 64, "status": "POTENTIAL OPPORTUNITY"},
        {"id": "xrp", "score": 66, "inv": 0.5, "price": 0.6},
    ], regime="neutral")
    r1 = daily_report.build(db, NOON)
    assert r1 is not None and r1.diff == {"first": True}
    assert r1.data["candidates"][0]["symbol"] == "SOL" and "Πρώτη σύνοψη" in " ".join(r1.data["headlines"])
    assert daily_report.build(db, NOON + timedelta(hours=1)).id == r1.id  # one per Athens day

    _cycle(db, MORNING - timedelta(hours=1), [
        {"id": "sol", "score": 78, "status": "POTENTIAL OPPORTUNITY", "price": 12.0},
        {"id": "ada", "score": 64, "status": "POTENTIAL OPPORTUNITY"},
        {"id": "dot", "score": 69},
        {"id": "xrp", "stage": "analysed", "status": "AVOID", "price": 0.4},
    ], regime="risk_off")
    r2 = daily_report.build(db, MORNING)
    assert r2 is not None and r2.previous_id == r1.id
    d = r2.diff
    assert [x["symbol"] for x in d["new"]] == ["DOT"]
    assert d["dropped"] == [{"symbol": "XRP", "coingecko_id": "xrp", "last_status": "WAIT FOR CONFIRMATION", "now_stage": "analysed", "now_status": "AVOID"}]
    assert d["status_changes"] == [{"symbol": "SOL", "coingecko_id": "sol", "from": "WAIT FOR CONFIRMATION", "to": "POTENTIAL OPPORTUNITY"}]
    assert d["score_changes"][0] == {"symbol": "SOL", "coingecko_id": "sol", "from": 70, "to": 78, "delta": 8}
    assert {"symbol": "SOL", "coingecko_id": "sol", "from": 10.0, "to": 12.0, "pct": 20.0} in d["price_moves"]
    assert [x["symbol"] for x in d["invalidated"]] == ["XRP"]  # 0.4 <= 0.5
    assert d["regime"] == {"from": "neutral", "to": "risk_off"}
    text = " ".join(r2.data["headlines"])
    assert "Νέοι: DOT" in text and "Έφυγαν: XRP" in text and "αρνητικό" in text
    assert [x.isoformat() for x in daily_report.days(db)] == ["2026-12-22", "2026-12-21"]
    out = daily_report.out(r2)
    assert "prices" not in out and "stage_of" not in out


def test_daily_report_timing_and_no_cycle(db: Session) -> None:
    assert daily_report.build(db, NOON) is None
    early = datetime(2026, 12, 22, 5, 0, tzinfo=UTC)  # 07:00 Athens
    assert not daily_report.is_due(db, early) and daily_report.is_due(db, MORNING)
    assert daily_report.next_due_at(db, early) == datetime(2026, 12, 22, 6, 0, tzinfo=UTC)
    daily_report.set_report_hour(db, 6)
    assert daily_report.is_due(db, early)
    with pytest.raises(ValueError):
        daily_report.set_report_hour(db, 24)


def test_report_flags_stale_cycle_and_failures(db: Session) -> None:
    _cycle(db, NOON - timedelta(days=2), [{"id": "sol"}])
    _cycle(db, NOON - timedelta(hours=2), [], status="failed")
    r = daily_report.build(db, NOON)
    assert r is not None and r.data["cycle"]["stale"] is True
    assert r.data["cycles_24h"] == {"total": 1, "completed": 0, "partial": 0, "failed": 1}
    assert "26 ώρες" in r.data["headlines"][0]


# ---------------------------------------------------------------- automation


def _profile(db: Session, u: User) -> None:
    p = FinancialProfile(income=[IncomeItem(label="Work", monthly_amount=D("2000"))],
                         expenses=[ExpenseItem(label="Living", monthly_amount=D("1000"), essential=True)],
                         emergency_savings=D("5000"), objectives=Objectives())
    d = profile.save_draft(db, u, p)
    db.commit()
    profile.approve_draft(db, u, d.version, profile.content_hash(d.data))


def test_after_cycle_notifies_once_per_event(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _enable(db, u)
    now = utcnow()
    _cycle(db, now - timedelta(hours=3), [{"id": "ethereum", "symbol": "ETH", "stage": "analysed", "price": 9.0, "inv": 8.0}])
    c = _cycle(db, now - timedelta(minutes=10), [
        {"id": "solana", "symbol": "SOL", "score": 80, "status": "POTENTIAL OPPORTUNITY"},
        {"id": "cardano", "symbol": "ADA", "stage": "analysed", "price": 7.0, "inv": 6.0},
        {"id": "ethereum", "symbol": "ETH", "stage": "analysed", "price": 5.0, "inv": 4.0},
    ])
    db.add(WatchlistItem(user_id=u.id, coingecko_id="cardano", symbol="ADA", name="Cardano", alert_below_eur=7.5))
    db.add(NewsItem(source="coindesk", url="https://x/1", title="Exchange hack drains SOL bridge", fetched_at=now,
                    published_at=now, symbols=["SOL"], flags=["hack"]))
    db.add(SpendRequest(provider_key="claude", monthly_amount_eur=D("5"), reason="x", expires_at=now + timedelta(days=7)))
    db.commit()
    portfolio.add_transaction(db, u, kind="buy", symbol="ETH", quantity=D("1"), price_eur=D("300"), fee_eur=D("0"),
                              executed_at=now - timedelta(hours=1), coingecko_id="ethereum")
    portfolio.add_transaction(db, u, kind="sell", symbol="ETH", quantity=D("0.5"), price_eur=D("200"), fee_eur=D("0"),
                              executed_at=now - timedelta(minutes=30), coingecko_id="ethereum")  # -50 realised > 30 limit
    f = Fakes()
    automation.after_cycle(db, c.id, factory=f)
    got = {(n.kind, n.title) for n in notifications.items(db, u)}
    assert ("opportunity", "Πιθανή ευκαιρία: SOL") in got
    assert any(k == "watchlist" and t.startswith("ADA:") for k, t in got)
    assert ("holding", "ETH: έσπασε το κάτω όριό του") in got
    assert ("news", "SOL: Hack / κλοπή") in got or any(k == "news" and t.startswith("SOL:") for k, t in got)
    assert ("risk", "Η μηνιαία ζημιά έφτασε το όριο") in got
    assert ("spend", "Κανόνας #1: αίτημα έγκρισης εξόδου") in got
    count = len(notifications.items(db, u))
    automation.after_cycle(db, c.id, factory=f)
    assert len(notifications.items(db, u)) == count  # deduplicated
    # External messages never carry the owner's amounts
    for subject, text in f.ch["telegram"].sent:
        for secret in ("2000", "1000", "5000", "300", "0.5"):
            assert secret not in subject and secret not in text.replace("5,00 €", "")


def test_failed_cycle_and_daily_notification(db: Session) -> None:
    u = _user(db)
    f = Fakes()
    failed = _cycle(db, NOON - timedelta(hours=1), [], status="failed")
    automation.after_cycle(db, failed.id, factory=f)
    assert [n.kind for n in notifications.items(db, u)] == ["system"]
    _cycle(db, NOON - timedelta(minutes=30), [{"id": "sol"}])
    automation.ensure_daily_report(db, NOON, factory=f)
    automation.ensure_daily_report(db, NOON + timedelta(minutes=5), factory=f)
    daily = [n for n in notifications.items(db, u) if n.kind == "daily"]
    assert len(daily) == 1 and daily[0].link == "/intelligence" and "ξεχώρισ" in daily[0].body
    assert db.scalars(select(DailyReport)).one().day.isoformat() == "2026-12-21"


def test_notification_text_is_encrypted_at_rest(db: Session) -> None:
    from sqlalchemy import text

    u = _user(db)
    notifications.notify(db, u, "holding", "h", "ETH: έσπασε το κάτω όριό του", "μυστικό-κείμενο", now=NOON)
    raw = db.execute(text("SELECT title, body FROM notifications")).one()
    assert "ETH:" not in raw[0] and "έσπασε" not in raw[0] and "μυστικό" not in raw[1]


# ---------------------------------------------------------------- channels


def test_channel_validation_and_masking(db: Session) -> None:
    with pytest.raises(channels.ChannelError):
        channels.save_telegram(db, channels.TelegramConfig("nope", "123456"))
    with pytest.raises(channels.ChannelError):
        channels.save_telegram(db, channels.TelegramConfig("123456:" + "A" * 35, "not a chat"))
    channels.save_telegram(db, channels.TelegramConfig("123456:" + "A" * 35, "987654321"))
    em = channels.EmailConfig("smtp.example.com", 587, "starttls", "me", "pw", "me@example.com", "owner@example.com")
    channels.save_email(db, em)
    db.commit()
    st = channels.public_state(db)
    assert st == {"push": {"configured": False, "devices": 0}, "telegram": {"configured": True, "chat": "…321"},
                  "email": {"configured": True, "to": "ow…@example.com", "host": "smtp.example.com"}}
    raw = db.get(ProviderSecret, channels.TELEGRAM_KEY)
    assert raw is not None and "AAAA" in raw.secret  # decrypted by the ORM, encrypted in the database
    with pytest.raises(channels.ChannelError):
        channels.validate_email(channels.EmailConfig("smtp.example.com", 587, "starttls", "me", "pw", "bad", "x@y.com"))


def test_telegram_and_email_senders() -> None:
    import httpx

    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200 if len(seen) == 1 else 401, json={"ok": True})

    cfg = channels.TelegramConfig("123456:" + "A" * 35, "42")
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        ch = channels.TelegramChannel(cfg, client=c)
        ch.send("Τίτλος", "Κείμενο")
        assert seen[0].url.path.endswith("/sendMessage") and b'"chat_id":"42"' in seen[0].content
        with pytest.raises(channels.ChannelError, match="token"):
            ch.send("x", "y")

    class FakeSMTP:
        sent: list[Any] = []

        def __init__(self, host: str, port: int) -> None:
            self.host = host

        def __enter__(self) -> FakeSMTP:
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def login(self, u: str, p: str) -> None:
            assert (u, p) == ("me", "pw")

        def send_message(self, msg: Any) -> None:
            FakeSMTP.sent.append(msg)

    em = channels.EmailConfig("smtp.example.com", 587, "starttls", "me", "pw", "me@example.com", "owner@example.com")
    channels.EmailChannel(em, smtp_factory=FakeSMTP).send("Θέμα", "Κείμενο")
    assert FakeSMTP.sent[0]["Subject"] == "GoldSeeker · Θέμα" and FakeSMTP.sent[0]["To"] == "owner@example.com"


# ---------------------------------------------------------------- API


def test_phase5_api(owner_client: TestClient, db: Session) -> None:
    from app.api import automation as api_automation
    from app.main import create_app  # noqa: F401 - app already created by the fixture

    f = Fakes()
    owner_client.app.dependency_overrides[api_automation.get_channel_factory] = lambda: f  # type: ignore[attr-defined]

    r = owner_client.get("/api/intelligence/daily")
    assert r.status_code == 200 and r.json()["report"] is None and r.json()["personal"] is None
    assert owner_client.post("/api/intelligence/daily").status_code == 409
    _cycle(db, utcnow() - timedelta(minutes=20), [{"id": "sol"}])
    made = owner_client.post("/api/intelligence/daily")
    assert made.status_code == 200 and made.json()["candidates"][0]["symbol"] == "SOL"
    got = owner_client.get("/api/intelligence/daily").json()
    assert got["report"]["id"] == made.json()["id"] and got["days"] == [got["today"]]
    assert owner_client.get("/api/intelligence/daily?day=2020-01-01").status_code == 404

    s = owner_client.get("/api/notifications/settings").json()
    assert s["channel_state"]["telegram"]["configured"] is False and s["kinds"]["opportunity"] is True
    bad = owner_client.put("/api/notifications/settings", json={"quiet": {"start": "7pm"}})
    assert bad.status_code == 422
    s = owner_client.put("/api/notifications/settings", json={"quiet": {"start": "22:30"}, "kinds": {"daily": False}, "daily_report_hour": 7}).json()
    assert s["quiet"]["start"] == "22:30" and s["kinds"]["daily"] is False and s["daily_report_hour"] == 7

    token = "123456:" + "B" * 35
    assert owner_client.put("/api/notifications/channels/telegram", json={"bot_token": "x" * 20, "chat_id": "123"}).status_code == 422
    s = owner_client.put("/api/notifications/channels/telegram", json={"bot_token": token, "chat_id": "555123"}).json()
    assert s["channels"]["telegram"] is True and s["channel_state"]["telegram"]["configured"] is True
    assert token not in owner_client.get("/api/notifications/settings").text
    assert owner_client.post("/api/notifications/channels/telegram/test").json() == {"ok": True}
    assert f.ch["telegram"].sent[0][0] == "Δοκιμαστικό μήνυμα"
    f.ch["email"].fail = True
    assert owner_client.post("/api/notifications/channels/email/test").status_code == 502
    assert owner_client.post("/api/notifications/channels/sms/test").status_code == 404
    s = owner_client.delete("/api/notifications/channels/telegram").json()
    assert s["channel_state"]["telegram"]["configured"] is False and s["channels"]["telegram"] is False

    u = db.scalars(select(User)).one()
    notifications.notify(db, u, "opportunity", "x1", "Πιθανή ευκαιρία: SOL", "B")
    notifications.notify(db, u, "watchlist", "x2", "ADA: όριο", "B")
    lst = owner_client.get("/api/notifications").json()
    assert lst["unread"] == 2 and lst["items"][0]["title"] == "ADA: όριο" and lst["items"][0]["kind_el"]
    assert owner_client.post(f"/api/notifications/{lst['items'][0]['id']}/read").status_code == 200
    assert owner_client.get("/api/notifications/unread-count").json()["unread"] == 1
    assert owner_client.post("/api/notifications/read-all").json() == {"marked": 1}
    assert owner_client.post("/api/notifications/9999/read").status_code == 404
    actions = {a.action for a in db.scalars(select(AuditLog)).all()}
    assert {"notifications.channel_saved", "notifications.settings_changed", "notifications.test_sent", "daily_report.built"} <= actions
    for a in db.scalars(select(AuditLog)).all():
        assert token not in str(a.detail)


def test_phase5_requires_login(client: TestClient) -> None:
    for path in ("/api/intelligence/daily", "/api/notifications", "/api/notifications/settings"):
        assert client.get(path).status_code == 401


def test_greek_amounts_in_messages() -> None:
    from app.core.format import eur

    assert eur(41834) == "41.834,00 €" and eur(0.0001234) == "0,0001234 €" and eur(None) == "άγνωστη"


def test_a_month_without_real_money_is_not_a_used_up_budget(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import risk

    u = _user(db)
    check = {"code": "monthly_budget", "state": "blocked", "used": 0.0, "limit": 0.0}
    monkeypatch.setattr(risk, "overview", lambda *_: {"checks": [check]})
    automation.check_risk(db, u, channels.default_factory)
    assert db.scalars(select(Notification).where(Notification.kind == "risk")).all() == []
    check |= {"used": 150.0, "limit": 150.0}
    automation.check_risk(db, u, channels.default_factory)
    assert [n.title for n in db.scalars(select(Notification).where(Notification.kind == "risk"))] == ["Ο μηνιαίος προϋπολογισμός κρυπτό εξαντλήθηκε"]
