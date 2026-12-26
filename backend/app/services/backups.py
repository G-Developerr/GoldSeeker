# ruff: noqa: E501
"""Phase 7: encrypted backups, the restore drill and restore.

A backup is a logical copy of every table (works the same on SQLite and PostgreSQL):
rows are read *as stored*, so columns that are already encrypted (financial profile,
portfolio, paper amounts, notifications) stay encrypted inside the backup. The whole
file is then gzip-compressed and encrypted with AES-256-GCM under a key derived (HKDF)
from the app's encryption key. Without that key the file is useless, so the owner keeps
the recovery key somewhere safe (Security page).

File: MAGIC | key id (8 hex) | "\\n" | nonce (12) | ciphertext+tag. Name:
goldseeker-backup-YYYYMMDD-HHMMSS.gsbk. Written to a temp file and renamed (atomic).

The restore drill decrypts the newest backup, loads it into a throw-away temporary
database built from the current models, checks every table's row count against the
manifest, that no row points to a missing one (a real restore would refuse it) and that
encrypted values still decrypt. Nothing in the real database changes.

A backup made by an older version is first brought up to date: it is loaded into a temporary
database of that version and the app's own migrations run on it, exactly like an upgrade.

Restore replaces every table's rows with the backup's, in one transaction, after taking
a safety backup of the current state. Login sessions are never backed up: after a
restore everyone signs in again.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import threading
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import batched
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import (
    Column,
    ColumnElement,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    Table,
    create_engine,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import DecryptionError, get_cipher
from app.core.db import Base, EncryptedJSON, EncryptedText, UTCDateTime, sqlite_file, sqlite_url, utcnow
from app.core.files import take_place
from app.models import BackupRun
from app.services.app_settings import get_setting, set_setting

log = logging.getLogger("goldseeker.backups")

FORMAT = 1
HEAD_END = ',"tables":{\n'  # how the lines of a backup file are told apart (see `pack`)
TABLE_END = "]}"
MAGIC = b"GSBK1\n"
SUFFIX = ".gsbk"
NAME_RE = re.compile(r"^goldseeker-backup-\d{8}-\d{6}(-\d+)?\.gsbk$")
HKDF_INFO = b"goldseeker-backup-v1"
# Never backed up: login sessions (restored sessions would be a security hole) and this
# install's own health bookkeeping.
EXCLUDED = {"user_sessions", "job_status", "job_failures", "backup_runs"}
SCHEDULES = {"daily": timedelta(days=1), "weekly": timedelta(days=7), "off": None}
DRILL_EVERY = timedelta(days=7)
KEEP_DEFAULT, KEEP_MIN, KEEP_MAX = 14, 3, 365
KEEP_PHONE = 5  # made before something of the phone is added; they do not push out the daily ones
CONFIRM_TEXT = "ΕΠΑΝΑΦΟΡΑ"
CHUNK = 500
INTERRUPTED = "Διακόπηκε: η εφαρμογή έκλεισε πριν τελειώσει"

_lock = threading.Lock()
_upgrade_lock = threading.Lock()  # alembic keeps its context in a module: one run at a time


class BackupError(ValueError):
    """Shown to the owner (Greek)."""


# ------------------------------------------------------------------ settings


def default_dir() -> Path:
    s = get_settings()
    if s.backup_dir:
        return Path(s.backup_dir).expanduser()
    db_file = sqlite_file(s.database_url)
    if db_file is not None:
        return db_file.expanduser().resolve().parent / "backups"
    return Path("backups").resolve()


def config(db: Session) -> dict[str, Any]:
    stored = get_setting(db, "backups", {}) or {}
    schedule = stored.get("schedule") if stored.get("schedule") in SCHEDULES else "daily"
    keep = stored.get("keep") if isinstance(stored.get("keep"), int) else KEEP_DEFAULT
    folder = stored.get("dir") or str(default_dir())
    return {"schedule": schedule, "keep": max(KEEP_MIN, min(KEEP_MAX, keep)), "dir": folder,
            "default_dir": str(default_dir())}


def _check_dir(folder: str) -> Path:
    p = Path(folder).expanduser()
    if not p.is_absolute():
        raise BackupError("Δώσε πλήρη διαδρομή φακέλου (π.χ. D:\\Backups\\GoldSeeker).")
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".goldseeker-write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as e:
        raise BackupError(f"Δεν μπορώ να γράψω στον φάκελο: {e.strerror or type(e).__name__}.") from e
    return p


def save_config(db: Session, *, schedule: str, keep: int, folder: str | None) -> dict[str, Any]:
    if schedule not in SCHEDULES:
        raise BackupError("Άγνωστη συχνότητα.")
    if not KEEP_MIN <= keep <= KEEP_MAX:
        raise BackupError(f"Κράτα από {KEEP_MIN} έως {KEEP_MAX} backups.")
    stored: dict[str, Any] = {"schedule": schedule, "keep": keep}
    if folder and folder.strip() and folder.strip() != str(default_dir()):
        stored["dir"] = str(_check_dir(folder.strip()))
    set_setting(db, "backups", stored)
    db.commit()
    return config(db)


# ------------------------------------------------------------------ crypto


def _derive(raw_key: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=HKDF_INFO).derive(raw_key)


def _kid(raw_key: bytes) -> bytes:
    return hashlib.sha256(raw_key).hexdigest()[:8].encode()


def encrypt_blob(plain: bytes) -> bytes:
    raw = get_cipher().keys[0]
    header = MAGIC + _kid(raw) + b"\n"
    nonce = os.urandom(12)
    return header + nonce + AESGCM(_derive(raw)).encrypt(nonce, plain, header)


def decrypt_blob(blob: bytes) -> bytes:
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 9 + 12 + 16:
        raise BackupError("Δεν είναι αρχείο backup του GoldSeeker.")
    header = blob[: len(MAGIC) + 9]
    kid = header[len(MAGIC): len(MAGIC) + 8]
    nonce, ct = blob[len(header): len(header) + 12], blob[len(header) + 12:]
    for raw in get_cipher().keys:
        if _kid(raw) != kid:
            continue
        try:
            return AESGCM(_derive(raw)).decrypt(nonce, ct, header)
        except InvalidTag as e:
            raise BackupError("Το αρχείο είναι αλλοιωμένο ή ελλιπές (αποτυχία ελέγχου ακεραιότητας).") from e
    raise BackupError("Το backup κρυπτογραφήθηκε με άλλο κλειδί. Χρειάζεται το κλειδί ανάκτησης εκείνης της εγκατάστασης.")


# ------------------------------------------------------------------ values


def _raw_type(col: Column) -> Any:
    """Encrypted columns are copied as stored (ciphertext), everything else as is."""
    t = col.type
    return t.impl_instance if isinstance(t, (EncryptedText, EncryptedJSON)) else t


def _raw_table(t: Table, md: MetaData, only: list[str] | None = None) -> Table:
    columns = [c for c in t.columns if only is None or c.name in only]
    return Table(t.name, md, *[Column(c.name, _raw_type(c), primary_key=c.primary_key) for c in columns])


def _kind(col: Column) -> str:
    t = col.type
    if isinstance(t, (EncryptedText, EncryptedJSON)):
        return "text"
    if isinstance(t, (UTCDateTime, DateTime)):
        return "datetime"
    if isinstance(t, Date):
        return "date"
    if isinstance(t, Float):
        return "float"
    if isinstance(t, Numeric):
        return "decimal"
    if isinstance(t, LargeBinary):
        return "bytes"
    return "plain"


def _enc(v: Any, kind: str) -> Any:
    if v is None:
        return None
    if kind == "datetime":
        return v.isoformat()
    if kind == "date":
        return v.isoformat()
    if kind == "decimal":
        return str(v)
    if kind == "bytes":
        return base64.b64encode(v).decode()
    if isinstance(v, Decimal):
        return str(v)
    return v


def _dec(v: Any, kind: str) -> Any:
    if v is None:
        return None
    if kind == "datetime":
        return datetime.fromisoformat(v)
    if kind == "date":
        return date.fromisoformat(v)
    if kind == "decimal":
        return Decimal(v)
    if kind == "bytes":
        return base64.b64decode(v)
    return v


def tables() -> list[Table]:
    return [t for t in Base.metadata.sorted_tables if t.name not in EXCLUDED]


def _alembic_rev(conn: Connection) -> str | None:
    if not inspect(conn).has_table("alembic_version"):  # tests build the schema without alembic
        return None
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


# ------------------------------------------------------------------ dump / load


class Rows:
    """One table's rows, kept compressed and unpacked a piece at a time: a year of scans is a few
    hundred thousand rows, which must not all become Python objects at once."""

    def __init__(self, pieces: list[bytes]) -> None:
        self._pieces = pieces

    def __iter__(self) -> Iterator[list[Any]]:
        for p in self._pieces:
            yield from json.loads(b"[" + zlib.decompress(p) + b"]")

    def __bool__(self) -> bool:
        return bool(self._pieces)


def _json(v: Any) -> str:
    return json.dumps(v, separators=(",", ":"), default=str)


def pack(db: Session) -> tuple[bytes, dict[str, Any]]:
    """All tables as gzip-compressed JSON, and what it holds (without the rows).

    One JSON document, as in every earlier version, but laid out in lines (a table's heading, its
    rows CHUNK at a time) so that it is written, and read back by `_read`, piece by piece."""
    from app.api.system import APP_VERSION

    md = MetaData()
    db.rollback()
    # One consistent snapshot of all tables: without it a write between two SELECTs could leave a
    # row in the backup whose parent is missing. The caller ends the transaction (rollback).
    opts = {"isolation_level": "REPEATABLE READ"} if db.get_bind().dialect.name == "postgresql" else {}
    conn = db.connection(execution_options=opts)
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:  # type: ignore[union-attr]
        conn.exec_driver_sql("BEGIN")  # Python's sqlite3 opens one only before a write
    head: dict[str, Any] = {
        "format": FORMAT, "app_version": APP_VERSION, "created_at": utcnow().isoformat(),
        "alembic": _alembic_rev(conn), "dialect": conn.dialect.name,
    }
    counts: dict[str, int] = {}
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6) as out:
        out.write((_json(head)[:-1] + HEAD_END).encode())
        for n, t in enumerate(tables()):
            raw = _raw_table(t, md)
            cols = [c.name for c in t.columns]
            kinds = [_kind(c) for c in t.columns]
            pk = [raw.c[c.name] for c in t.primary_key.columns] or [raw.c[cols[0]]]
            out.write((("," if n else "") + _json({t.name: {"columns": cols, "rows": []}})[1:-3] + "\n").encode())
            counts[t.name] = 0
            found = conn.execute(select(*[raw.c[c] for c in cols]).order_by(*pk).execution_options(yield_per=CHUNK))
            for part in found.partitions(CHUNK):
                rows = ",".join(_json([_enc(v, k) for v, k in zip(r, kinds, strict=True)]) for r in part)
                out.write((("," if counts[t.name] else "") + rows + "\n").encode())
                counts[t.name] += len(part)
            out.write((TABLE_END + "\n").encode())
        out.write(("}," + _json({"counts": counts})[1:] + "\n").encode())
    return buf.getvalue(), {**head, "counts": counts}


def _read(packed: bytes) -> Any:
    """What `pack` wrote, with each table's rows as `Rows`. A file of an earlier version is one line."""
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as f:
        first = f.readline().decode()
        if not first.endswith(HEAD_END):
            return json.loads(first + f.read().decode())
        data = {**json.loads(first.removesuffix(HEAD_END) + "}"), "tables": {}}
        for line in f:
            if line.startswith(b"}"):  # the end of the tables: the counts follow
                return {**data, **json.loads(b"{" + line[2:])}
            (name, block), = json.loads(b"{" + line.strip().removeprefix(b",") + b"]}}").items()
            pieces = []
            for rows in f:
                rows = rows.rstrip(b"\n")
                if rows == TABLE_END.encode():
                    break
                pieces.append(zlib.compress(rows.removeprefix(b","), 1))
            data["tables"][name] = {"columns": block["columns"], "rows": Rows(pieces)}
    raise BackupError("Το backup είναι κομμένο.")


def dump(db: Session) -> dict[str, Any]:
    """The whole backup as plain data (small databases and tests)."""
    return json.loads(gzip.decompress(pack(db)[0]))


def _parse(blob: bytes) -> dict[str, Any]:
    try:
        data = _read(decrypt_blob(blob))
    except BackupError:
        raise
    except (OSError, EOFError, ValueError, KeyError, zlib.error) as e:
        raise BackupError("Το περιεχόμενο του backup δεν διαβάζεται.") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("tables"), dict):
        raise BackupError("Άγνωστη μορφή backup.")
    known = {t.name for t in tables()}
    unknown = set(data["tables"]) - known
    if unknown:
        raise BackupError(f"Το backup έχει πίνακες που δεν υπάρχουν σε αυτή την έκδοση: {', '.join(sorted(unknown))}.")
    return data


def _load(conn: Connection, data: dict[str, Any]) -> int:
    """Insert every table's rows (raw values: ciphertext stays ciphertext). Returns rows."""
    md = MetaData()
    total = 0
    for t in tables():
        block = data["tables"].get(t.name)
        if not block or not block["rows"]:
            continue
        by_name = {c.name: c for c in t.columns}
        cols = [c for c in block["columns"] if c in by_name]
        kinds = {c: _kind(by_name[c]) for c in cols}
        idx = [block["columns"].index(c) for c in cols]
        raw = _raw_table(t, md, cols)
        for part in batched(block["rows"], CHUNK):
            conn.execute(raw.insert(), [{c: _dec(r[i], kinds[c]) for c, i in zip(cols, idx, strict=True)} for r in part])
            total += len(part)
    return total


def _brought_up_to_date(data: dict[str, Any]) -> dict[str, Any]:
    """The same data in this version's layout. Unchanged when it already is, or made without migrations (tests)."""
    from alembic import command
    from alembic.script import ScriptDirectory

    from app.desktop import alembic_config

    made_at = data.get("alembic")
    if not made_at:
        return data
    with _upgrade_lock, tempfile.TemporaryDirectory(prefix="gs-upgrade-") as folder:
        url = sqlite_url(Path(folder) / "old.db")
        cfg = alembic_config(url)
        script = ScriptDirectory.from_config(cfg)
        if made_at == script.get_current_head():
            return data
        if made_at not in {r.revision for r in script.walk_revisions()}:
            raise BackupError("Το backup είναι από νεότερη έκδοση της εφαρμογής: εγκατέστησε πρώτα εκείνη ή νεότερη.")
        command.upgrade(cfg, made_at)
        engine = create_engine(url)
        try:
            with engine.begin() as conn:
                _load(conn, data)
            command.upgrade(cfg, "head")
            with Session(engine) as old:
                new = _read(pack(old)[0])
                old.rollback()
        finally:
            engine.dispose()  # Windows cannot delete a file that is still open
    return {**new, "created_at": data.get("created_at"), "app_version": data.get("app_version")}


def _reset_sequences(conn: Connection) -> None:
    if conn.dialect.name != "postgresql":
        return
    for t in tables():
        pk = list(t.primary_key.columns)
        if len(pk) == 1 and isinstance(pk[0].type, Integer) and pk[0].autoincrement in (True, "auto"):
            # Table and column names come from our own models, never from input.
            t_name, c_name = t.name, pk[0].name
            seq = f"pg_get_serial_sequence('{t_name}', '{c_name}')"
            top = f"(SELECT MAX({c_name}) FROM {t_name})"  # noqa: S608
            sql = f"SELECT setval({seq}, COALESCE({top}, 1), {top} IS NOT NULL)"
            conn.execute(text(sql))


# ------------------------------------------------------------------ files


def _now_name(folder: Path, now: datetime) -> Path:
    base = f"goldseeker-backup-{now.strftime('%Y%m%d-%H%M%S')}"
    p, n = folder / f"{base}{SUFFIX}", 1
    while p.exists():
        p, n = folder / f"{base}-{n}{SUFFIX}", n + 1
    return p


def list_files(db: Session) -> list[dict[str, Any]]:
    folder = Path(config(db)["dir"])
    if not folder.is_dir():
        return []
    files = sorted((p for p in folder.iterdir() if NAME_RE.match(p.name)), key=lambda p: p.name, reverse=True)
    return [{"name": p.name, "size_bytes": p.stat().st_size} for p in files]


def file_path(db: Session, name: str) -> Path:
    if not NAME_RE.match(name):
        raise BackupError("Άκυρο όνομα αρχείου.")
    p = Path(config(db)["dir"]) / name
    if not p.is_file():
        raise BackupError("Το αρχείο δεν βρέθηκε.")
    return p


def _apply_retention(db: Session, folder: Path, keep: int, just_written: Path, for_phone: bool) -> list[str]:
    """Keep the newest `keep` files of the same sort. The one just written always counts as the newest, even if the
    clock was wrong and other names carry a later date."""
    phone = set(db.scalars(select(BackupRun.file_name).where(BackupRun.kind == "backup", BackupRun.trigger == "phone")))
    files = sorted((p for p in folder.iterdir() if NAME_RE.match(p.name) and p.name != just_written.name and (p.name in phone) is for_phone),
                   key=lambda p: p.name, reverse=True)
    removed = []
    for p in files[max(0, keep - 1):]:
        try:
            p.unlink()
            removed.append(p.name)
        except OSError:
            log.warning("Could not delete old backup %s", p.name)
    return removed


def _finish(db: Session, run: BackupRun, *, ok: bool, error: str | None = None) -> BackupRun:
    run.status, run.finished_at = ("ok" if ok else "failed"), utcnow()
    run.error = error[:300] if error else None
    db.commit()
    return run


# ------------------------------------------------------------------ actions


def create(db: Session, trigger: str = "manual", now: datetime | None = None) -> BackupRun:
    """Write one encrypted backup file. Raises BackupError (also recorded as a failed run)."""
    now = now or utcnow()
    cfg = config(db)
    run = BackupRun(kind="backup", trigger=trigger, started_at=now, status="running", detail={})
    db.add(run)
    db.commit()
    with _lock:
        try:
            folder = _check_dir(cfg["dir"])
            packed, data = pack(db)
            db.rollback()  # end the read transaction
            blob = encrypt_blob(packed)
            path = _now_name(folder, now)
            tmp = path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            take_place(tmp, path)
            # A safety backup deletes nothing: the owner may be restoring the oldest file.
            for_phone = trigger == "phone"
            removed = [] if trigger == "pre_restore" else _apply_retention(db, folder, KEEP_PHONE if for_phone else cfg["keep"], path, for_phone)
            if not path.is_file() or path.stat().st_size != len(blob):
                raise BackupError("Το αρχείο του backup δεν βρέθηκε μετά την εγγραφή.")
        except BackupError as e:
            db.rollback()
            _finish(db, run, ok=False, error=str(e))
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("Backup failed")
            db.rollback()  # a failed statement leaves PostgreSQL's transaction unusable
            _finish(db, run, ok=False, error=type(e).__name__)
            raise BackupError(f"Το backup απέτυχε ({type(e).__name__}).") from e
    run.file_name, run.size_bytes = path.name, len(blob)
    run.sha256 = hashlib.sha256(blob).hexdigest()
    run.rows = sum(data["counts"].values())
    run.detail = {"tables": len(data["counts"]), "alembic": data["alembic"], "removed": removed,
                  "dir": str(folder)}
    return _finish(db, run, ok=True)


@dataclass
class DrillResult:
    rows: int
    tables: int
    encrypted_checked: int


def verify(blob: bytes) -> tuple[dict[str, Any], DrillResult]:
    """Full restore into a throw-away database in a temporary file. Raises BackupError on any problem."""
    data = _parse(blob)
    try:
        data = _brought_up_to_date(data)
    except BackupError:
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("Upgrading an older backup failed")
        raise BackupError(f"Το backup είναι από παλιότερη έκδοση και η αναβάθμισή του απέτυχε ({type(e).__name__}).") from e
    folder = tempfile.TemporaryDirectory(prefix="gs-drill-")  # on disk: a year of scans is too much for memory
    engine = create_engine(sqlite_url(Path(folder.name) / "drill.db"))
    try:
        Base.metadata.create_all(engine, tables=tables())
        with engine.begin() as conn:
            rows = _load(conn, data)
            for name, expected in (data.get("counts") or {}).items():
                got = conn.execute(select(func.count()).select_from(Base.metadata.tables[name])).scalar()
                if got != expected:
                    raise BackupError(f"Ο πίνακας {name} έχει {got} γραμμές αντί για {expected}.")
            orphan = conn.execute(text("PRAGMA foreign_key_check")).first()
            if orphan is not None:
                raise BackupError(f"Ο πίνακας {orphan[0]} έχει γραμμές που δείχνουν σε στοιχεία που λείπουν ({orphan[2]}): "
                                  "το backup δεν μπορεί να επαναφερθεί.")
            checked = 0
            cipher = get_cipher()
            for t in tables():
                for c in t.columns:
                    if not isinstance(c.type, (EncryptedText, EncryptedJSON)):
                        continue
                    col = _raw_table(t, MetaData()).c[c.name]
                    sample = conn.execute(select(col).where(col.is_not(None)).limit(1)).scalar()
                    if sample is None:
                        continue
                    try:
                        cipher.decrypt(sample)
                    except DecryptionError as e:
                        raise BackupError(f"Κρυπτογραφημένα δεδομένα στο {t.name}.{c.name} δεν ανοίγουν με το κλειδί.") from e
                    checked += 1
    except BackupError:
        raise
    except Exception as e:  # noqa: BLE001
        raise BackupError(f"Η επαναφορά στη δοκιμαστική βάση απέτυχε ({type(e).__name__}).") from e
    finally:
        engine.dispose()
        folder.cleanup()
    return data, DrillResult(rows=rows, tables=len(data["tables"]), encrypted_checked=checked)


def drill(db: Session, trigger: str = "manual", name: str | None = None, now: datetime | None = None) -> BackupRun:
    """Restore drill on the newest backup (or `name`). Raises BackupError (recorded)."""
    now = now or utcnow()
    run = BackupRun(kind="drill", trigger=trigger, started_at=now, status="running", detail={})
    db.add(run)
    db.commit()
    target = name
    try:
        files = list_files(db)
        if not files:
            raise BackupError("Δεν υπάρχει ακόμα backup για δοκιμή.")
        target = name or files[0]["name"]
        blob = file_path(db, target).read_bytes()
        run.file_name, run.size_bytes = target, len(blob)
        run.sha256 = hashlib.sha256(blob).hexdigest()
        made = db.scalars(select(BackupRun).where(BackupRun.kind == "backup", BackupRun.file_name == target,
                                                  BackupRun.status == "ok")).first()
        if made is not None and made.sha256 and made.sha256 != run.sha256:
            raise BackupError("Το αρχείο άλλαξε από τότε που γράφτηκε (διαφορετικό checksum).")
        data, res = verify(blob)
    except BackupError as e:
        _finish(db, run, ok=False, error=str(e))
        raise
    except Exception as e:  # noqa: BLE001 - an unreadable file or a database error is a failed drill
        log.exception("Restore drill failed")
        db.rollback()
        run.file_name = target
        _finish(db, run, ok=False, error=type(e).__name__)
        raise BackupError(f"Η δοκιμή επαναφοράς απέτυχε ({type(e).__name__}).") from e
    run.rows = res.rows
    run.detail = {"tables": res.tables, "encrypted_checked": res.encrypted_checked,
                  "backup_created_at": data.get("created_at"), "app_version": data.get("app_version")}
    return _finish(db, run, ok=True)


_PAID = ("provider_key", "amount_eur", "description", "created_at")
_AGREED = ("provider_key", "monthly_cap_eur", "approved_at")


def _spend_now(conn: Connection) -> tuple[list[tuple[Any, ...]], set[tuple[Any, ...]]]:
    """What has been paid and which budgets the owner allows, before a restore replaces everything."""
    ledger, budgets = (_raw_table(Base.metadata.tables[n], MetaData()) for n in ("spend_ledger", "provider_budgets"))
    paid = [tuple(r) for r in conn.execute(select(*(ledger.c[c] for c in _PAID)))]
    agreed = {tuple(r) for r in conn.execute(select(*(budgets.c[c] for c in _AGREED)).where(budgets.c.status == "active"))}
    return paid, agreed


def _keep_rule_one(conn: Connection, paid: list[tuple[Any, ...]], agreed: set[tuple[Any, ...]]) -> int:
    """Rule #1 survives a restore: money already spent stays in the ledger, and a budget from the backup is
    active only if the owner allows it today as well. Returns how many budgets need a new OK."""
    ledger, budgets = (_raw_table(Base.metadata.tables[n], MetaData()) for n in ("spend_ledger", "provider_budgets"))
    known = {tuple(r) for r in conn.execute(select(*(ledger.c[c] for c in _PAID)))}
    missing = [dict(zip(_PAID, r, strict=True)) for r in paid if r not in known]
    if missing:
        raw = _raw_table(Base.metadata.tables["spend_ledger"], MetaData(), list(_PAID))
        conn.execute(raw.insert(), missing)  # without the id and the budget: both may now belong to other rows
    old = [r for r in conn.execute(select(budgets.c.id, *(budgets.c[c] for c in _AGREED)).where(budgets.c.status == "active"))
           if tuple(r[1:]) not in agreed]
    for r in old:
        t = Base.metadata.tables["provider_budgets"]
        conn.execute(t.update().where(t.c.id == r[0]).values(status="revoked", revoked_at=utcnow()))
    return len(old)


_SIGN_IN = ("username", "password_hash", "totp_secret", "totp_enabled")


def _access_now(conn: Connection) -> tuple[dict[int, dict[str, Any]], set[str]]:
    """How the owner signs in today, and which services have a key saved."""
    users, keys = (_raw_table(Base.metadata.tables[n], MetaData()) for n in ("users", "provider_secrets"))
    signs = {r[0]: dict(zip(_SIGN_IN, r[1:], strict=True)) for r in conn.execute(select(users.c.id, *(users.c[c] for c in _SIGN_IN)))}
    return signs, set(conn.execute(select(keys.c.provider_key)).scalars())


def _of_phone(column: Any) -> Any:
    return column.startswith("phone_", autoescape=True)  # services/phone_link.py


def _phone_now(conn: Connection) -> dict[str, list[dict[str, Any]]]:
    out = {}
    for name, key in (("provider_secrets", "provider_key"), ("app_settings", "key")):
        t = _raw_table(Base.metadata.tables[name], MetaData())
        out[name] = [dict(r) for r in conn.execute(select(t).where(_of_phone(t.c[key]))).mappings()]
    return out


def _keep_phone(conn: Connection, now: dict[str, list[dict[str, Any]]]) -> None:
    """The link with the phone belongs to today: a restore neither brings an old one back nor cuts this one."""
    for name, key in (("provider_secrets", "provider_key"), ("app_settings", "key")):
        t = _raw_table(Base.metadata.tables[name], MetaData())
        conn.execute(t.delete().where(_of_phone(t.c[key])))
        if now[name]:
            conn.execute(t.insert(), now[name])


def _keep_access(conn: Connection, signs: dict[int, dict[str, Any]], keys: set[str]) -> list[str]:
    """A restore brings back data, not an old password, a 2FA that was off then, or a phone that was
    signed out since. Returns the services whose saved key came back with the backup."""
    from app.services import push

    users = _raw_table(Base.metadata.tables["users"], MetaData())
    for uid, now in signs.items():
        conn.execute(users.update().where(users.c.id == uid).values(**now))
    with Session(bind=conn) as s:
        push.sign_out_all(s)
        s.commit()  # into the restore's own transaction
    return sorted(_access_now(conn)[1] - keys)


def restore(
    db: Session, blob: bytes, trigger: str = "upload", now: datetime | None = None, file_name: str | None = None
) -> BackupRun:
    """Replace all data with the backup's. Takes a safety backup first. Raises BackupError."""
    from app.services import phone_link

    with phone_link.rows:  # nothing of the phone is added, and nothing is written about it, until it ends
        return _restore(db, blob, trigger, now, file_name)


def _restore(db: Session, blob: bytes, trigger: str, now: datetime | None, file_name: str | None) -> BackupRun:
    data, res = verify(blob)  # never touch the real database with a file that fails the drill
    current = _alembic_rev(db.connection())
    db.rollback()
    if data.get("alembic") and current and data["alembic"] != current:
        raise BackupError(
            f"Το backup είναι από άλλη έκδοση βάσης ({data['alembic']}, τώρα {current}). "
            "Κλείσε και ξανάνοιξε την εφαρμογή για να ολοκληρωθεί η αναβάθμιση και δοκίμασε ξανά."
        )
    where = get_setting(db, "backups", None)  # the folder in use today: an old one may not exist here
    safety = create(db, "pre_restore", now)
    run = BackupRun(kind="restore", trigger=trigger, started_at=now or utcnow(), status="running", file_name=file_name,
                    sha256=hashlib.sha256(blob).hexdigest(), size_bytes=len(blob),
                    detail={"safety_backup": safety.file_name, "backup_created_at": data.get("created_at")})
    db.add(run)
    db.commit()
    run_id = run.id
    with _lock:
        try:
            engine = db.get_bind()
            with engine.begin() as conn:  # type: ignore[union-attr]
                md = MetaData()
                paid, agreed = _spend_now(conn)
                signs, keys = _access_now(conn)
                phone = _phone_now(conn)
                conn.execute(Base.metadata.tables["user_sessions"].delete())
                for t in reversed(tables()):
                    conn.execute(_raw_table(t, md).delete())
                rows = _load(conn, data)
                _reset_sequences(conn)
                revoked = _keep_rule_one(conn, paid, agreed)
                _keep_phone(conn, phone)
                keys_back = _keep_access(conn, signs, keys)
        except Exception as e:  # noqa: BLE001
            log.exception("Restore failed")
            db.rollback()
            failed = db.get(BackupRun, run_id)
            if failed is not None:
                _finish(db, failed, ok=False, error=f"{type(e).__name__}: η βάση έμεινε όπως ήταν")
            raise BackupError("Η επαναφορά απέτυχε· η βάση έμεινε όπως ήταν.") from e
    db.expire_all()
    from app.services import agent  # it reads the owner's money, which reads half of the app

    agent.hide_own_money(db)  # a file of an older version may hold private words as plain text
    if get_setting(db, "backups", None) != where:
        set_setting(db, "backups", where or {})
        db.commit()
    done = db.get(BackupRun, run_id)
    assert done is not None
    done.rows = rows
    done.detail = {**(done.detail or {}), "tables": res.tables, "budgets_revoked": revoked, "keys_back": keys_back}
    return _finish(db, done, ok=True)


# ------------------------------------------------------------------ schedule


def release_interrupted(db: Session) -> int:
    """At startup: a run still marked as running belongs to a process that is gone (one process,
    docs/ARCHITECTURE.md). It counts as failed, so it is retried and never shown as a success."""
    rows = db.scalars(select(BackupRun).where(BackupRun.status == "running")).all()
    for r in rows:
        r.status, r.finished_at, r.error = "failed", utcnow(), INTERRUPTED
    db.commit()
    return len(rows)


def delete_all(db: Session) -> int:
    """Every backup file in the folder. For the owner who deletes financial data for good."""
    n = 0
    with _lock:
        for f in list_files(db):
            file_path(db, f["name"]).unlink(missing_ok=True)
            n += 1
    return n


def _past(now: datetime | None) -> ColumnElement[bool]:
    """Not a run that was written while the computer's clock was ahead: it would count as recent for months."""
    return BackupRun.started_at <= (now or utcnow()) + timedelta(minutes=5)


def _last(db: Session, kind: str, ok_only: bool = True, now: datetime | None = None) -> BackupRun | None:
    q = select(BackupRun).where(BackupRun.kind == kind, _past(now))
    if ok_only:
        q = q.where(BackupRun.status == "ok")
    return db.scalars(q.order_by(BackupRun.id.desc()).limit(1)).first()


def is_due(db: Session, now: datetime) -> bool:
    every = SCHEDULES[config(db)["schedule"]]
    if every is None:
        return False
    last = db.scalars(select(BackupRun).where(BackupRun.kind == "backup", BackupRun.trigger == "scheduled", _past(now))
                      .order_by(BackupRun.id.desc()).limit(1)).first()
    if last is None:
        ok = _last(db, "backup", now=now)
        return ok is None or now - ok.started_at >= every
    if last.status != "ok":  # retry a failed (or interrupted) backup after an hour, not every minute
        return now - last.started_at >= timedelta(hours=1)
    return now - last.started_at >= every


def drill_due(db: Session, now: datetime) -> bool:
    if not list_files(db):
        return False
    last = _last(db, "drill", ok_only=False, now=now)
    if last is None:
        return True
    if last.status != "ok":
        return now - last.started_at >= timedelta(hours=6)
    return now - last.started_at >= DRILL_EVERY


def run_out(r: BackupRun) -> dict[str, Any]:
    return {"id": r.id, "kind": r.kind, "trigger": r.trigger, "started_at": r.started_at,
            "finished_at": r.finished_at, "status": r.status, "file_name": r.file_name,
            "size_bytes": r.size_bytes, "sha256": r.sha256, "rows": r.rows, "error": r.error,
            "detail": r.detail or {}}


def overview(db: Session, now: datetime | None = None) -> dict[str, Any]:
    runs = db.scalars(select(BackupRun).order_by(BackupRun.id.desc()).limit(30)).all()
    last_b, last_d = _last(db, "backup", now=now), _last(db, "drill", ok_only=False, now=now)
    return {
        "config": config(db),
        "schedules": list(SCHEDULES),
        "keep_limits": [KEEP_MIN, KEEP_MAX],
        "files": list_files(db),
        "runs": [run_out(r) for r in runs],
        "last_backup": run_out(last_b) if last_b else None,
        "last_drill": run_out(last_d) if last_d else None,
        "confirm_text": CONFIRM_TEXT,
    }
