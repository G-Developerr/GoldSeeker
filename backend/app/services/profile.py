"""Financial profile versioning with explicit owner approval.

Edits never take effect directly: they create a draft. Only `approve` makes a
draft active. Previous versions are kept (superseded) for history.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import FinancialProfileVersion, User
from app.schemas.finance import FinancialProfile
from app.services import audit


class ProfileError(Exception):
    pass


def _dump(p: FinancialProfile) -> dict[str, Any]:
    return p.model_dump(mode="json")


def get_by_status(db: Session, user: User, status: str) -> FinancialProfileVersion | None:
    return db.scalar(
        select(FinancialProfileVersion)
        .where(FinancialProfileVersion.user_id == user.id, FinancialProfileVersion.status == status)
        .order_by(FinancialProfileVersion.version.desc())
    )


def get_active_profile(db: Session, user: User) -> FinancialProfile | None:
    v = get_by_status(db, user, "active")
    return FinancialProfile.model_validate(v.data) if v else None


def save_draft(db: Session, user: User, profile: FinancialProfile) -> FinancialProfileVersion:
    """Create or replace the single pending draft."""
    draft = get_by_status(db, user, "draft")
    if draft is not None:
        draft.data = _dump(profile)
        draft.created_at = utcnow()
    else:
        last = db.scalar(
            select(func.max(FinancialProfileVersion.version)).where(
                FinancialProfileVersion.user_id == user.id
            )
        )
        draft = FinancialProfileVersion(
            user_id=user.id, version=(last or 0) + 1, status="draft", data=_dump(profile)
        )
        db.add(draft)
    db.flush()
    audit.record(db, "profile.draft_saved", user_id=user.id, version=draft.version)
    db.commit()
    return draft


def content_hash(data: dict[str, Any]) -> str:
    """Fingerprint of a draft's content, so approval covers exactly what the owner saw."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def approve_draft(db: Session, user: User, version: int, expected_hash: str) -> FinancialProfileVersion:
    draft = get_by_status(db, user, "draft")
    if draft is None or draft.version != version:
        raise ProfileError("Δεν υπάρχει πρόχειρο σε εκκρεμότητα με αυτή την έκδοση")
    if not hmac.compare_digest(content_hash(draft.data), expected_hash):
        raise ProfileError("Το πρόχειρο άλλαξε από τότε που το έλεγξες· έλεγξέ το ξανά")
    active = get_by_status(db, user, "active")
    now = utcnow()
    if active is not None:
        active.status = "superseded"
        active.decided_at = active.decided_at or now
    draft.status = "active"
    draft.decided_at = now
    audit.record(db, "profile.approved", user_id=user.id, version=version)
    db.commit()
    return draft


def reject_draft(db: Session, user: User, version: int) -> None:
    draft = get_by_status(db, user, "draft")
    if draft is None or draft.version != version:
        raise ProfileError("Δεν υπάρχει πρόχειρο σε εκκρεμότητα με αυτή την έκδοση")
    draft.status = "rejected"
    draft.decided_at = utcnow()
    audit.record(db, "profile.rejected", user_id=user.id, version=version)
    db.commit()


def history(db: Session, user: User) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(FinancialProfileVersion)
        .where(FinancialProfileVersion.user_id == user.id)
        .order_by(FinancialProfileVersion.version.desc())
    ).all()
    return [
        {
            "version": r.version,
            "status": r.status,
            "created_at": r.created_at,
            "decided_at": r.decided_at,
        }
        for r in rows
    ]


def _flatten(prefix: str, value: Any, out: dict[str, Any]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}.{k}" if prefix else k, v, out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _flatten(f"{prefix}[{i}]", v, out)
        if not value:
            out[prefix] = []
    else:
        out[prefix] = value


def diff(old: dict[str, Any] | None, new: dict[str, Any]) -> list[dict[str, Any]]:
    """Field-level changes, so the owner sees exactly what they are approving."""
    a: dict[str, Any] = {}
    b: dict[str, Any] = {}
    if old:
        _flatten("", old, a)
    _flatten("", new, b)
    changes = []
    for key in sorted(set(a) | set(b)):
        if a.get(key) != b.get(key):
            changes.append({"field": key, "before": a.get(key), "after": b.get(key)})
    return changes
