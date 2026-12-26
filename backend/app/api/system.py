from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app import upgrade
from app.api.deps import client_ip, current_user, owner_user, secret_rate_limit
from app.core.config import get_settings
from app.core.db import get_db, utcnow
from app.core.security import verify_password
from app.models import (
    AuditLog,
    FinancialProfileVersion,
    MonthlyActual,
    SpendLedgerEntry,
    User,
)
from app.services import audit, phone_link, privacy, research
from app.services import backups as backup_svc
from app.services import venues as venue_svc

router = APIRouter(prefix="/api", tags=["system"])

APP_VERSION = "0.45.0"


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # noqa: BLE001
        db_ok = False
    s = get_settings()
    return {
        "status": "ok" if db_ok else "degraded",
        "version": APP_VERSION,
        "database": "ok" if db_ok else "unavailable",
        "server_time_utc": utcnow(),
        "display_timezone": s.display_timezone,
        "research_interval_hours": s.research_interval_hours,
        "research_engine": research.ENGINE_VERSION,
        "scheduler": "enabled" if s.research_scheduler_enabled else "disabled",
    }


@router.get("/audit")
def audit_log(_: User = Depends(owner_user), db: Session = Depends(get_db),
              limit: int = 100) -> list[dict]:
    limit = max(1, min(limit, 500))
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
    return [{"action": r.action, "detail": r.detail, "ip": r.ip, "created_at": r.created_at}
            for r in rows]


@router.get("/privacy/export")
def export_data(request: Request, user: User = Depends(owner_user),
                db: Session = Depends(get_db)) -> Response:
    """GDPR-style export of everything stored about the owner (decrypted)."""
    import json

    profiles = db.scalars(select(FinancialProfileVersion)
                          .where(FinancialProfileVersion.user_id == user.id)).all()
    payload = {
        "exported_at": utcnow().isoformat(),
        "user": {"username": user.username, "role": user.role,
                 "created_at": user.created_at.isoformat(), "totp_enabled": user.totp_enabled},
        "financial_profile_versions": [
            {"version": p.version, "status": p.status, "data": p.data,
             "created_at": p.created_at.isoformat()} for p in profiles
        ],
        "venues": [{"key": v.key, "name": v.name, "enabled": v.enabled, "is_active": v.is_active}
                   for v in venue_svc.list_venues(db)],
        "spend_ledger": [{"provider": e.provider_key, "amount_eur": str(e.amount_eur),
                          "description": e.description, "created_at": e.created_at.isoformat()}
                         for e in db.scalars(select(SpendLedgerEntry)).all()],
        "audit_log": [{"action": a.action, "detail": a.detail, "created_at": a.created_at.isoformat()}
                      for a in db.scalars(select(AuditLog).where(AuditLog.user_id == user.id)).all()],
    }
    payload |= privacy.records(db, user)
    audit.record(db, "privacy.export", user_id=user.id, ip=client_ip(request))
    db.commit()
    return Response(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="goldseeker-export.json"'},
    )


class DeleteIn(BaseModel):
    password: str = Field(max_length=256)
    confirm: str = Field(max_length=64)
    backups: bool = False  # also the backup files, which hold the same data


@router.post("/privacy/delete-financial-data", dependencies=[Depends(secret_rate_limit)])
def delete_financial_data(body: DeleteIn, request: Request, user: User = Depends(owner_user),
                          db: Session = Depends(get_db)) -> dict:
    """Permanently deletes all financial profile versions and the real months (right to erasure)."""
    if body.confirm != "DELETE" or not verify_password(user.password_hash, body.password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Χρειάζονται ο κωδικός σου και η λέξη DELETE")
    rows = db.scalars(select(FinancialProfileVersion)
                      .where(FinancialProfileVersion.user_id == user.id)).all()
    for r in rows:
        db.delete(r)
    months = db.execute(delete(MonthlyActual).where(MonthlyActual.user_id == user.id)).rowcount or 0
    audit.record(db, "privacy.financial_data_deleted", user_id=user.id, ip=client_ip(request),
                 versions=len(rows))
    db.commit()
    try:
        if folder := get_settings().desktop_data_dir:
            upgrade.forget_copies(Path(folder))  # they hold what was just deleted
        gone = backup_svc.delete_all(db) if body.backups else 0
    finally:  # one of the two that fails must not leave the other undone
        phone_link.forget_finances(db)
    return {"deleted_versions": len(rows), "deleted_months": months, "deleted_backups": gone,
            "backups_left": len(backup_svc.list_files(db))}


@router.get("/me/overview-meta")
def overview_meta(_: User = Depends(current_user)) -> dict:
    """Honest status of each module, shown on the dashboard."""
    return {
        "modules": [
            {"key": "personal_finance", "status": "ready", "phase": 1},
            {"key": "venues", "status": "ready", "phase": 1},
            {"key": "rule_1_spend", "status": "ready", "phase": 1},
            {"key": "security", "status": "ready", "phase": 1},
            {"key": "market_data", "status": "ready", "phase": 2},
            {"key": "research_scan", "status": "ready", "phase": 2},
            {"key": "research_scheduler", "status": "ready", "phase": 2},
            {"key": "signal_ledger", "status": "ready", "phase": 2},
            {"key": "fundamentals_smart_money", "status": "ready", "phase": 3},
            {"key": "scoring_risk", "status": "ready", "phase": 4},
            {"key": "reports_notifications", "status": "ready", "phase": 5},
            {"key": "outcomes_backtesting", "status": "ready", "phase": 6},
        ]
    }
