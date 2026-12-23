# ruff: noqa: E501
"""Phase 7 API: system health, encrypted backups / restore, recovery key, monthly reports."""

from __future__ import annotations

import base64
import secrets
import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner_user, secret_rate_limit
from app.core.crypto import get_cipher
from app.core.db import get_db, utcnow
from app.core.security import verify_password
from app.core.timeutil import month_key
from app.models import User
from app.services import audit, backups, health, reports, selftest, statement
from app.services.portfolio import PortfolioError

router = APIRouter(prefix="/api", tags=["ops"])

MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GB
UPLOAD_TTL = 3600
_uploads: dict[str, tuple[Path, float]] = {}


def _bad(e: Exception) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


# ------------------------------------------------------------------ health


@router.get("/system/health-report")
def health_report(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return health.report(db)


@router.post("/system/selftest")
def run_selftest(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    """Try everything now. A POST: it asks the free sources, so only the owner's press starts it."""
    try:
        return selftest.run(db, user)
    except selftest.AlreadyRunning as e:
        raise HTTPException(status.HTTP_409_CONFLICT, "Μια δοκιμή τρέχει ήδη. Περίμενε λίγα δευτερόλεπτα.") from e


# ------------------------------------------------------------------ backups


@router.get("/system/backups")
def backups_overview(_: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return backups.overview(db)


class BackupConfigIn(BaseModel):
    schedule: str = Field(max_length=16)
    keep: int
    dir: str | None = Field(default=None, max_length=500)


@router.put("/system/backups/config")
def backups_config(body: BackupConfigIn, request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        cfg = backups.save_config(db, schedule=body.schedule, keep=body.keep, folder=body.dir)
    except backups.BackupError as e:
        raise _bad(e) from e
    audit.record(db, "backup.config", user_id=user.id, ip=client_ip(request), schedule=cfg["schedule"], keep=cfg["keep"])
    db.commit()
    return backups.overview(db)


@router.post("/system/backups")
def backup_now(request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        run = backups.create(db, "manual")
    except backups.BackupError as e:
        raise _bad(e) from e
    audit.record(db, "backup.created", user_id=user.id, ip=client_ip(request), file=run.file_name)
    db.commit()
    return backups.overview(db)


class DrillIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)


@router.post("/system/backups/drill")
def backup_drill(body: DrillIn, _: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        backups.drill(db, "manual", body.name)
    except backups.BackupError as e:
        raise _bad(e) from e
    return backups.overview(db)


@router.get("/system/backups/files/{name}")
def backup_download(name: str, request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> FileResponse:
    try:
        path = backups.file_path(db, name)
    except backups.BackupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    audit.record(db, "backup.downloaded", user_id=user.id, ip=client_ip(request), file=name)
    db.commit()
    return FileResponse(path, media_type="application/octet-stream", filename=name)


def _clean_uploads() -> None:
    now = time.monotonic()
    for token, (p, at) in list(_uploads.items()):
        if now - at > UPLOAD_TTL:
            p.unlink(missing_ok=True)
            _uploads.pop(token, None)


@router.post("/system/backups/upload")
async def backup_upload(request: Request, _: User = Depends(owner_user)) -> dict:
    """Step 1 of restoring from a file: upload it; it is fully checked (drill) before anything else."""
    _clean_uploads()
    token = secrets.token_urlsafe(16)
    path = Path(tempfile.gettempdir()) / f"goldseeker-upload-{token}.gsbk"
    size = 0
    try:
        with path.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Το αρχείο είναι πολύ μεγάλο (όριο 1 GB).")
                f.write(chunk)
        # On another thread: the check of a large file takes a while, and the app goes on meanwhile.
        data, res = await run_in_threadpool(lambda: backups.verify(path.read_bytes()))
    except BaseException as e:  # also when the browser went away in the middle
        path.unlink(missing_ok=True)
        if isinstance(e, backups.BackupError):
            raise _bad(e) from e
        raise
    _uploads[token] = (path, time.monotonic())
    return {"token": token, "created_at": data.get("created_at"), "app_version": data.get("app_version"),
            "rows": res.rows, "tables": res.tables, "size_bytes": size}


KEY_OF = {"anthropic": "Claude", "github_issues": "GitHub"}


class RestoreIn(BaseModel):
    password: str = Field(max_length=256)
    confirm: str = Field(max_length=32)
    token: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=120)


@router.post("/system/backups/restore", dependencies=[Depends(secret_rate_limit)])
def backup_restore(body: RestoreIn, request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    if body.confirm.strip() != backups.CONFIRM_TEXT or not verify_password(user.password_hash, body.password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Χρειάζονται ο κωδικός σου και η λέξη {backups.CONFIRM_TEXT}.")
    upload: Path | None = None
    try:
        if body.token:
            entry = _uploads.get(body.token)
            if entry is None:
                raise backups.BackupError("Το ανέβασμα έληξε· ανέβασε ξανά το αρχείο.")
            upload = entry[0]
            blob, source = upload.read_bytes(), "upload"
        elif body.name:
            blob, source = backups.file_path(db, body.name).read_bytes(), body.name
        else:
            raise backups.BackupError("Διάλεξε backup ή ανέβασε αρχείο.")
        audit.record(db, "backup.restore_started", user_id=user.id, ip=client_ip(request), source=source)
        db.commit()
        run = backups.restore(db, blob, "upload" if body.token else "manual", file_name=None if body.token else body.name)
    except backups.BackupError as e:
        raise _bad(e) from e
    finally:
        if upload is not None and body.token:
            upload.unlink(missing_ok=True)
            _uploads.pop(body.token, None)
    # The audit log itself was replaced by the backup's: record the restore again afterwards.
    audit.record(db, "backup.restored", ip=client_ip(request), source=source, rows=run.rows)
    db.commit()
    again = (run.detail or {}).get("budgets_revoked")
    keys = [KEY_OF.get(k, k) for k in (run.detail or {}).get("keys_back") or []]
    return {"ok": True, "rows": run.rows, "safety_backup": (run.detail or {}).get("safety_backup"),
            "message": "Η επαναφορά ολοκληρώθηκε. Συνδέσου ξανά, με τον κωδικό και το 2FA που έχεις τώρα."
            + (f" Επέστρεψε και αποθηκευμένο κλειδί: {', '.join(keys)}. Αν το είχες σβήσει, σβήσ' το ξανά." if keys else "")
            + (" Τα όρια πληρωμών του backup έκλεισαν: ισχύουν μόνο αν τα εγκρίνεις ξανά στον Κανόνα #1." if again else "")}


class PasswordIn(BaseModel):
    password: str = Field(max_length=256)


@router.post("/system/recovery-key", dependencies=[Depends(secret_rate_limit)])
def recovery_key(body: PasswordIn, request: Request, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    """The encryption key(s), for the owner to keep offline. Without them no backup can be read.

    After a key rotation the older keys still open older backups and values, so all of them are
    returned, comma-separated and current one first: exactly the text that `encryption.key` or
    GOLDSEEKER_ENCRYPTION_KEYS expects."""
    if not verify_password(user.password_hash, body.password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Λάθος κωδικός.")
    keys = get_cipher().keys
    audit.record(db, "security.recovery_key_shown", user_id=user.id, ip=client_ip(request))
    db.commit()
    return {"key": ",".join(base64.urlsafe_b64encode(k).decode() for k in keys),
            "key_id": backups._kid(keys[0]).decode(), "keys": len(keys)}  # noqa: SLF001


# ------------------------------------------------------------------ reports


def _year(year: int | None) -> int:
    this = int(month_key(utcnow())[:4])
    if year is None:
        return this
    if not 2020 <= year <= this:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Άκυρο έτος.")
    return year


@router.get("/reports/monthly")
def monthly(year: int | None = None, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return reports.monthly(db, user, _year(year))


@router.get("/reports/monthly.csv")
def monthly_csv(year: int | None = None, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> Response:
    y = _year(year)
    return Response(reports.to_csv(reports.monthly(db, user, y)), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="goldseeker-report-{y}.csv"'})


# ------------------------------------------------------------------ yearly statement (for the accountant)


def _statement(db: Session, user: User, year: int | None) -> dict:
    this = int(month_key(utcnow())[:4])
    if year is not None and not 2009 <= year <= this:  # older trades than the app itself may be recorded
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Άκυρο έτος.")
    try:
        return statement.build(db, user, year or this)
    except PortfolioError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e


@router.get("/reports/statement")
def yearly_statement(year: int | None = None, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return _statement(db, user, year)


@router.get("/reports/statement.csv")
def yearly_statement_csv(year: int | None = None, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> Response:
    s = _statement(db, user, year)
    return Response(statement.to_csv(s), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="goldseeker-statement-{s["year"]}.csv"', "Cache-Control": "no-store"})
