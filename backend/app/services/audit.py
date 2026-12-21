from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog

# Keys that must never end up in the audit log.
_FORBIDDEN_KEYS = {"password", "token", "secret", "totp", "code", "api_key", "data"}


def record(
    db: Session,
    action: str,
    user_id: int | None = None,
    ip: str | None = None,
    **detail: Any,
) -> None:
    clean = {k: v for k, v in detail.items() if k.lower() not in _FORBIDDEN_KEYS}
    db.add(AuditLog(action=action, user_id=user_id, ip=ip, detail=clean))
