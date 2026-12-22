# ruff: noqa: E501
"""Phase 7: job health, encrypted backups, restore drill, restore, System Health, monthly reports."""

from __future__ import annotations

import gzip
import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import generate_key, reset_cipher
from app.core.db import utcnow
from app.models import (
    BackupRun,
    JobFailure,
    JobStatus,
    Notification,
    PaperAccount,
    PaperSnapshot,
    PortfolioTransaction,
    ResearchCycle,
    SignalLedgerEntry,
    SignalOutcome,
    SpendLedgerEntry,
    User,
    UserSession,
)
from app.services import automation, backups, health, jobs, reports
from tests.conftest import OWNER

SECRET = "Σημείωση-που-δεν-πρέπει-να-φαίνεται-4242"


def _owner(db: Session) -> User:
    u = User(username="owner", password_hash="x", role="owner")
    db.add(u)
    db.commit()
    return u


def _seed(db: Session, user: User, at: datetime | None = None) -> None:
    at = at or utcnow() - timedelta(days=40)
    c = ResearchCycle(trigger="scheduled", status="completed", started_at=at, finished_at=at, heartbeat_at=at, engine_version="3.0.0", market={})
    db.add(c)
    db.flush()
    s = SignalLedgerEntry(cycle_id=c.id, created_at=at, symbol="SOL", coingecko_id="solana", status="POTENTIAL OPPORTUNITY",
                          price_eur_at_publication=100.0, price_retrieved_at=at, technical_score=70, invalidation=90.0, resistance=130.0,
                          thesis={"levels_basis": "binance:SOLUSDT", "eur_per_quote": 1.0, "composite_score": 70}, engine_version="3.0.0")
    db.add(s)
    db.flush()
    db.add(SignalOutcome(signal_id=s.id, horizon_days=30, status="done", evaluated_at=at, return_eur_pct=12.5,
                         btc_return_eur_pct=2.5, engine_version="1.0.0"))
    db.add(SignalOutcome(signal_id=s.id, horizon_days=7, status="done", evaluated_at=at, return_eur_pct=-4.0,
                         btc_return_eur_pct=1.0, engine_version="1.0.0"))
    db.add(Notification(user_id=user.id, kind="system", dedup_key="t", title=SECRET, body=SECRET, created_at=at, deliveries={}))
    db.add(SpendLedgerEntry(provider_key="x", amount_eur=Decimal("1.25"), description="δοκιμή", created_at=at))
    db.add(PortfolioTransaction(user_id=user.id, kind="buy", symbol="SOL", coingecko_id="solana", executed_at=at,
                                data={"quantity": "2", "price_eur": "100", "fee_eur": "0.20"}))
    db.add(PortfolioTransaction(user_id=user.id, kind="sell", symbol="SOL", coingecko_id="solana", executed_at=at + timedelta(hours=2),
                                data={"quantity": "1", "price_eur": "150", "fee_eur": "0.15"}))
    acc = PaperAccount(user_id=user.id, created_at=at, data={"start_eur": "1000"})
    db.add(acc)
    db.flush()
    db.add(PaperSnapshot(account_id=acc.id, day=date(at.year, at.month, at.day), data={"equity": "1100.00", "cash": "1100.00", "value": "0"}))
    db.commit()


def _counts(db: Session) -> dict[str, int]:
    return {t.name: db.scalar(select(func.count()).select_from(t)) for t in backups.tables()}


# ---------------------------------------------------------------- jobs


def test_jobs_record_success_failure_and_sensitive_errors(db: Session) -> None:
    assert jobs.run(db, "outcomes", lambda d: 5) == 5

    def boom(d: Session) -> None:
        raise ValueError("διαθέσιμα 849,86 €")

    assert jobs.run(db, "paper", boom, sensitive=True) is None
    assert jobs.run(db, "outcomes", boom) is None
    assert jobs.run(db, "backup", lambda d: jobs.SKIPPED) is None
    st = {r.job_key: r for r in db.scalars(select(JobStatus))}
    assert st["paper"].last_error == "ValueError" and st["paper"].consecutive_failures == 1  # no amount kept
    assert "849" in st["outcomes"].last_error and st["outcomes"].total_runs == 2
    assert "backup" not in st  # skipped runs are not recorded
    assert db.scalar(select(func.count()).select_from(JobFailure)) == 2
    jobs.run(db, "paper", lambda d: 1)
    db.expire_all()
    assert db.get(JobStatus, "paper").consecutive_failures == 0


# ---------------------------------------------------------------- backups


def test_backup_is_encrypted_and_keeps_ciphertext(db: Session) -> None:
    u = _owner(db)
    _seed(db, u)
    run = backups.create(db)
    assert run.status == "ok" and run.rows and run.sha256
    path = Path(backups.config(db)["dir"]) / run.file_name
    blob = path.read_bytes()
    assert blob.startswith(backups.MAGIC) and SECRET.encode() not in blob
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0  # owner-only
    data = json.loads(gzip.decompress(backups.decrypt_blob(blob)))
    notes = data["tables"]["notifications"]
    title = notes["rows"][0][notes["columns"].index("title")]
    assert title.startswith("gs1:") and SECRET not in json.dumps(data, ensure_ascii=False)  # still encrypted inside
    assert "user_sessions" not in data["tables"] and data["counts"]["signal_ledger"] == 1


def test_drill_passes_and_detects_tampering(db: Session) -> None:
    u = _owner(db)
    _seed(db, u)
    made = backups.create(db)
    d = backups.drill(db)
    assert d.status == "ok" and d.rows == made.rows and d.detail["encrypted_checked"] >= 2
    path = Path(backups.config(db)["dir"]) / made.file_name
    raw = bytearray(path.read_bytes())
    raw[-5] ^= 0xFF
    path.write_bytes(bytes(raw))
    with pytest.raises(backups.BackupError, match="checksum|αλλοιωμένο"):
        backups.drill(db)
    last = db.scalars(select(BackupRun).where(BackupRun.kind == "drill").order_by(BackupRun.id.desc())).first()
    assert last.status == "failed" and last.error
    with pytest.raises(backups.BackupError, match="αλλοιωμένο"):
        backups.verify(bytes(raw))


def test_backup_from_another_key_is_refused(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _owner(db)
    blob = Path(backups.config(db)["dir"], backups.create(db).file_name).read_bytes()
    monkeypatch.setenv("GOLDSEEKER_ENCRYPTION_KEYS", generate_key())
    get_settings.cache_clear()
    reset_cipher()
    try:
        with pytest.raises(backups.BackupError, match="άλλο κλειδί"):
            backups.verify(blob)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        reset_cipher()
    with pytest.raises(backups.BackupError, match="GoldSeeker"):
        backups.verify(b"not a backup at all, really not")


def test_restore_brings_everything_back(db: Session) -> None:
    u = _owner(db)
    _seed(db, u)
    db.add(UserSession(user_id=u.id, token_hash="h" * 64, created_at=utcnow(), expires_at=utcnow() + timedelta(hours=1), last_seen_at=utcnow()))
    db.commit()
    before = _counts(db)
    blob = Path(backups.config(db)["dir"], backups.create(db).file_name).read_bytes()

    # change the data after the backup
    db.execute(Notification.__table__.delete())
    db.add(SpendLedgerEntry(provider_key="y", amount_eur=Decimal("9.99"), description="μετά", created_at=utcnow()))
    db.commit()
    assert _counts(db) != before

    run = backups.restore(db, blob, "manual")
    assert run.status == "ok" and run.detail["safety_backup"]
    db.expire_all()
    assert _counts(db) == {**before, "spend_ledger": before["spend_ledger"] + 1}  # money spent is never forgotten
    assert db.scalar(select(Notification.title)) == SECRET  # decrypts with the same key
    assert db.scalar(select(func.count()).select_from(UserSession)) == 0  # everyone signs in again
    tx = db.scalars(select(PortfolioTransaction).order_by(PortfolioTransaction.id)).first()
    assert tx.executed_at.tzinfo is not None and tx.data["price_eur"] == "100"
    # ids keep working after the restore (PostgreSQL sequences reset)
    db.add(SpendLedgerEntry(provider_key="z", amount_eur=Decimal("0.01"), description="νέο", created_at=utcnow()))
    db.commit()
    kinds = [r.kind for r in db.scalars(select(BackupRun).order_by(BackupRun.id))]
    assert kinds == ["backup", "backup", "restore"]  # the safety backup came first


def test_retention_and_schedule(db: Session) -> None:
    _owner(db)
    backups.save_config(db, schedule="daily", keep=3, folder=None)
    t0 = datetime(2026, 5, 1, 12, tzinfo=UTC)
    assert backups.is_due(db, t0)
    for i in range(5):
        backups.create(db, "scheduled", t0 + timedelta(days=i))
    assert len(backups.list_files(db)) == 3
    assert not backups.is_due(db, t0 + timedelta(days=4, hours=5))
    assert backups.is_due(db, t0 + timedelta(days=5, minutes=1))
    backups.save_config(db, schedule="off", keep=3, folder=None)
    assert not backups.is_due(db, t0 + timedelta(days=50))
    with pytest.raises(backups.BackupError):
        backups.save_config(db, schedule="daily", keep=3, folder="relative/folder")
    with pytest.raises(backups.BackupError):
        backups.save_config(db, schedule="hourly", keep=3, folder=None)


def test_tick_runs_backup_then_drill_and_records_jobs(db: Session) -> None:
    _owner(db)
    from tests.test_phase5 import Fakes

    fakes = Fakes()
    now = utcnow()
    automation.tick(now, fakes)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(BackupRun).where(BackupRun.kind == "backup", BackupRun.status == "ok")) == 1
    assert db.scalar(select(func.count()).select_from(BackupRun).where(BackupRun.kind == "drill", BackupRun.status == "ok")) == 1
    st = {r.job_key: r for r in db.scalars(select(JobStatus))}
    assert st["backup"].last_success_at and st["drill"].last_success_at
    automation.tick(now + timedelta(minutes=1), fakes)  # nothing due again
    assert db.scalar(select(func.count()).select_from(BackupRun)) == 2


def test_failed_scheduled_backup_notifies(db: Session, tmp_path: Path) -> None:
    _owner(db)
    from tests.test_phase5 import Fakes

    folder = tmp_path / "gone"
    backups.save_config(db, schedule="daily", keep=3, folder=str(folder))
    folder.rmdir()
    folder.write_text("a file where the folder was")
    automation.tick(utcnow(), Fakes())
    db.expire_all()
    assert db.get(JobStatus, "backup").consecutive_failures == 1
    n = db.scalars(select(Notification).where(Notification.kind == "system")).first()
    assert n is not None and "backup" in n.title


# ---------------------------------------------------------------- health


def test_health_report_checks(db: Session) -> None:
    _owner(db)
    r = health.report(db)
    keys = {c["key"]: c for c in r["checks"]}
    assert {"database", "research", "providers", "jobs", "backup", "drill", "disk", "outcomes", "notifications"} <= set(keys)
    assert keys["database"]["status"] == "ok" and keys["backup"]["status"] == "unknown"
    backups.create(db)
    backups.drill(db)
    jobs.run(db, "paper", lambda d: (_ for _ in ()).throw(RuntimeError("x")), sensitive=True)
    r = health.report(db)
    keys = {c["key"]: c for c in r["checks"]}
    assert keys["backup"]["status"] == "ok" and keys["drill"]["status"] == "ok"
    assert keys["jobs"]["status"] == "warning" and r["failures"][0]["job_key"] == "paper"
    assert r["status"] in ("warning", "critical") and r["spend"]["spent_this_month_eur"] == "0"


# ---------------------------------------------------------------- reports


def test_monthly_report_numbers(db: Session) -> None:
    u = _owner(db)
    at = datetime(2026, 3, 10, 12, tzinfo=UTC)
    _seed(db, u, at)
    rep = reports.monthly(db, u, 2026)
    mar = next(m for m in rep["months"] if m["month"] == "2026-03")
    assert mar["cycles"] == {"total": 1, "completed": 1, "partial": 0, "failed": 0}
    assert mar["signals"]["total"] == 1 and mar["signals"]["episodes"] == 1
    assert mar["outcomes"]["30"]["n"] == 1 and mar["outcomes"]["30"]["avg_return_eur_pct"] == 12.5
    assert mar["outcomes"]["30"]["avg_vs_btc_pct"] == 10.0 and mar["outcomes"]["7"]["win_rate_pct"] == 0.0
    p = mar["portfolio"]
    assert p["buys"] == 1 and p["sells"] == 1 and p["invested_eur"] == "200.20"
    assert p["realized_eur"] == "49.75"  # 149.85 received - 100.10 average cost
    assert mar["paper"]["return_pct"] == 10.0
    assert mar["spend_eur"] == "1.25" and mar["notifications"] == 1
    jan = rep["months"][0]
    assert jan["portfolio"] is None and jan["paper"] is None and jan["outcomes"]["30"]["avg_return_eur_pct"] is None  # unknown, not 0
    assert rep["totals"]["portfolio_realized_eur"] == "49.75"
    text = reports.to_csv(rep)
    assert text.startswith("\ufeffΜήνας;") and "2026-03;1;0;1;1" in text and "12,5" in text and "49,75" in text


# ---------------------------------------------------------------- API


def test_ops_api(owner_client: TestClient, db: Session) -> None:
    c = owner_client
    h = c.get("/api/system/health-report").json()
    assert h["status"] in ("ok", "unknown", "warning", "critical") and h["checks"]
    ov = c.get("/api/system/backups").json()
    assert ov["config"]["schedule"] == "daily" and ov["files"] == []
    assert c.put("/api/system/backups/config", json={"schedule": "weekly", "keep": 1, "dir": None}).status_code == 400
    assert c.put("/api/system/backups/config", json={"schedule": "weekly", "keep": 7, "dir": None}).json()["config"]["schedule"] == "weekly"
    ov = c.post("/api/system/backups").json()
    name = ov["files"][0]["name"]
    assert c.post("/api/system/backups/drill", json={}).json()["last_drill"]["status"] == "ok"
    blob = c.get(f"/api/system/backups/files/{name}").content
    assert blob.startswith(backups.MAGIC)
    assert c.get("/api/system/backups/files/..%2F..%2Fetc%2Fpasswd").status_code == 404

    assert c.post("/api/system/recovery-key", json={"password": "wrong"}).status_code == 400
    key = c.post("/api/system/recovery-key", json={"password": OWNER["password"]}).json()
    assert key["key"] == get_settings().encryption_keys.split(",")[0].strip()

    up = c.post("/api/system/backups/upload", content=blob, headers={"content-type": "application/octet-stream"}).json()
    assert up["token"] and up["rows"] >= 1
    assert c.post("/api/system/backups/upload", content=b"junk" * 20).status_code == 400
    bad = c.post("/api/system/backups/restore", json={"password": OWNER["password"], "confirm": "ναι", "token": up["token"]})
    assert bad.status_code == 400
    ok = c.post("/api/system/backups/restore", json={"password": OWNER["password"], "confirm": "ΕΠΑΝΑΦΟΡΑ", "token": up["token"]})
    assert ok.status_code == 200 and ok.json()["safety_backup"]
    assert c.get("/api/auth/me").status_code == 401  # sessions are not restored: sign in again
    assert c.post("/api/auth/login", json=OWNER).status_code == 200

    rep = c.get("/api/reports/monthly").json()
    assert rep["months"] and rep["years"]
    assert c.get("/api/reports/monthly?year=1999").status_code == 400
    csv_r = c.get("/api/reports/monthly.csv")
    assert csv_r.status_code == 200 and "attachment" in csv_r.headers["content-disposition"]
