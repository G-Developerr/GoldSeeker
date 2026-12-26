# ruff: noqa: E501
"""The folder with the papers that show what each purchase cost: statements and receipts of the exchange or the bank.

From 2027 a purchase nobody can prove counts as if it had cost nothing (services/tax.py), and exchanges close accounts and
old statements with them. The files are kept encrypted in the database, so they are in every backup. The app does not
read them and does not judge whether a paper is enough: the owner says which purchases each one covers.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import re
import unicodedata
import zipfile
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_local
from app.models import ProofDocument, User
from app.services import audit
from app.services import portfolio as port

MB = 1024 * 1024
MOST_BYTES = 3 * MB
ALL_BYTES = 20 * MB  # every backup carries them
MOST_FILES = 200
TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv"}
SAME = {"jpeg": "jpg", "txt": "csv"}


class ProofError(ValueError):
    pass


class NotHere(Exception):
    """On the phone: papers come one by one, when they are opened (services/phone_app.py). Greek, safe to show."""

    def __init__(self, missing: list[str]) -> None:
        super().__init__("Τα αποδεικτικά είναι στον υπολογιστή σου. Για να ανοίξουν εδώ θέλουν ίντερνετ.")
        self.missing = missing


brought: dict[str, bytes] = {}  # print of a paper -> its contents, for the request that asked for it


def _kind(name: str, raw: bytes) -> str:
    """By the name and by the first bytes: both must say the same."""
    ext = name.rpartition(".")[2].lower()
    ext = SAME.get(ext, ext)
    if ext not in TYPES:
        raise ProofError("Δέχομαι PDF, εικόνα (PNG, JPG), Excel (.xlsx) ή CSV")
    head = {"pdf": b"%PDF-" in raw[:1024], "png": raw.startswith(b"\x89PNG\r\n\x1a\n"), "jpg": raw.startswith(b"\xff\xd8\xff"),
            "xlsx": raw.startswith(b"PK\x03\x04"), "csv": b"\x00" not in raw[:4096] or raw[:2] in (b"\xff\xfe", b"\xfe\xff")}[ext]  # fmt: skip
    if not head:
        raise ProofError(f"Το αρχείο δεν είναι πραγματικό {ext.upper()}")
    return ext


def clean_name(name: str) -> str:
    """Only the last part, without anything a file system or a zip could take for a path."""
    name = unicodedata.normalize("NFC", name).replace("\\", "/").rpartition("/")[2]
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", name).strip(" .")
    stem, dot, ext = name.rpartition(".")
    return f"{stem[:100]}{dot}{ext[:8]}" if dot else name[:100]


def _mine(db: Session, user: User, doc_id: int) -> ProofDocument:
    d = db.get(ProofDocument, doc_id)
    if d is None or d.user_id != user.id:
        raise LookupError("Δεν βρέθηκε το αρχείο")
    return d


def _all(db: Session, user: User) -> list[ProofDocument]:
    return list(db.scalars(select(ProofDocument).where(ProofDocument.user_id == user.id).order_by(ProofDocument.id.desc())).all())


def _buys(db: Session, user: User) -> dict[int, port.Tx]:
    return {t.id: t for t in port.transactions(db, user) if t.kind == "buy"}


def covered(db: Session, user: User) -> set[int]:
    """The purchases with at least one paper."""
    return {i for d in _all(db, user) for i in d.data.get("tx_ids", [])}


def add(db: Session, user: User, name: str, raw: bytes, tx_ids: list[int] | None = None, commit: bool = True) -> ProofDocument:
    name = clean_name(name)
    if not raw or not name:
        raise ProofError("Το αρχείο είναι άδειο" if name else "Το αρχείο δεν έχει όνομα")
    if len(raw) > MOST_BYTES:
        raise ProofError(f"Κάθε αρχείο ως {MOST_BYTES // MB} MB. Αποθήκευσέ το με μικρότερη ανάλυση ή σε κομμάτια.")
    kind, sha = _kind(name, raw), hashlib.sha256(raw).hexdigest()
    docs = _all(db, user)
    same = next((d for d in docs if d.data["sha256"] == sha), None)
    if same is not None:  # the same file again: only what it covers may be new
        if tx_ids:
            _cover(db, user, same, [*same.data["tx_ids"], *tx_ids])
        if commit:
            db.commit()
        return same
    if len(docs) >= MOST_FILES or sum(d.size for d in docs) + len(raw) > ALL_BYTES:
        raise ProofError(f"Ο φάκελος γέμισε ({MOST_FILES} αρχεία ή {ALL_BYTES // MB} MB). Κατέβασέ τον και σβήσε παλιά αρχεία.")
    d = ProofDocument(user_id=user.id, size=len(raw), created_at=utcnow(), data={"name": name, "kind": kind, "sha256": sha, "tx_ids": []}, content=base64.b64encode(raw).decode())
    db.add(d)
    if tx_ids:
        _cover(db, user, d, tx_ids)
    audit.record(db, "proof.added", user_id=user.id, kind=kind)
    if commit:
        db.commit()
    return d


def _cover(db: Session, user: User, d: ProofDocument, tx_ids: list[int]) -> None:
    buys = _buys(db, user)
    if any(i not in buys for i in tx_ids):
        raise ProofError("Κάποια αγορά δεν υπάρχει πια. Ανανέωσε τη σελίδα.")
    d.data = {**d.data, "tx_ids": sorted(set(tx_ids))}


def cover(db: Session, user: User, doc_id: int, tx_ids: list[int]) -> None:
    """The whole list of what this paper proves."""
    _cover(db, user, _mine(db, user, doc_id), tx_ids)
    db.commit()


def remove(db: Session, user: User, doc_id: int) -> None:
    db.delete(_mine(db, user, doc_id))
    audit.record(db, "proof.deleted", user_id=user.id)
    db.commit()


def forget(db: Session, user: User, tx_id: int) -> None:
    """A deleted purchase leaves its papers. The caller commits."""
    for d in _all(db, user):
        if tx_id in d.data.get("tx_ids", []):
            d.data = {**d.data, "tx_ids": [i for i in d.data["tx_ids"] if i != tx_id]}


def _contents(docs: list[ProofDocument]) -> dict[int, bytes]:
    out = {d.id: base64.b64decode(d.content) or brought.get(d.data["sha256"]) for d in docs}
    if missing := sorted({d.data["sha256"] for d in docs if out[d.id] is None}):
        raise NotHere(missing)
    brought.clear()
    return {i: raw for i, raw in out.items() if raw is not None}


def read(db: Session, user: User, doc_id: int) -> tuple[str, str, bytes]:
    d = _mine(db, user, doc_id)
    return d.data["name"], TYPES[d.data["kind"]], _contents([d])[d.id]


def view(db: Session, user: User) -> dict[str, Any]:
    from app.services import tax

    docs, txs = _all(db, user), port.transactions(db, user)
    have = {i for d in docs for i in d.data["tx_ids"]}
    swapped = {} if tax.SWAPS_TAXED else tax._swaps(txs)  # noqa: SLF001
    return {
        "documents": [{"id": d.id, "name": d.data["name"], "kind": d.data["kind"], "size": d.size, "created_at": d.created_at, "tx_ids": d.data["tx_ids"]} for d in docs],
        "buys": [{"id": t.id, "at": t.executed_at, "symbol": t.symbol, "quantity": port._fmt_qty(t.quantity), "cost_eur": str(port.shown(t.cash)),  # noqa: SLF001
                  "venue": t.venue_key, "covered": t.id in have} for t in sorted(txs, key=lambda t: (t.executed_at, t.id), reverse=True) if t.kind == "buy" and t.id not in swapped],
        "used_bytes": db.scalar(select(func.coalesce(func.sum(ProofDocument.size), 0)).where(ProofDocument.user_id == user.id)), "all_bytes": ALL_BYTES, "file_bytes": MOST_BYTES,
    }  # fmt: skip


def folder(db: Session, user: User, now: datetime | None = None) -> bytes:
    """Everything the accountant may ask for, in one zip: the papers, what each one covers and the yearly statements."""
    from app.services import statement, tax

    now = now or utcnow()
    txs, docs = port.transactions(db, user), _all(db, user)
    raw = _contents(docs)
    names: dict[int, str] = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in sorted(docs, key=lambda d: d.id):
            names[d.id] = f"apodeiktika/{d.id:03d}-{d.data['name']}"
            z.writestr(names[d.id], raw[d.id])
        for y in statement.years(txs, now) if txs else []:
            z.writestr(f"katastasi-{y}.csv", statement.to_csv(statement.build(db, user, y, now)))
        out = io.StringIO()
        w = csv.writer(out, delimiter=";")
        swapped = set() if tax.SWAPS_TAXED else set(tax._swaps(txs))  # noqa: SLF001
        handed = tax.book(txs).handed
        w.writerow(["Ημερομηνία αγοράς", "Νόμισμα", "Ποσότητα", "Κόστος με προμήθεια €", "Αποδεικτικό"])
        for t in txs:
            if t.kind == "buy":
                proof = ", ".join(names[d.id] for d in docs if t.id in d.data["tx_ids"])
                w.writerow([athens_local(t.executed_at).strftime("%d/%m/%Y %H:%M"), port._safe_cell(t.symbol), port._fmt_qty(t.quantity).replace(".", ","),  # noqa: SLF001
                            str(port.shown(handed.get(t.id, t.cash))).replace(".", ","), port._safe_cell(proof or ("Ανταλλαγή: κόστος του νομίσματος που δόθηκε" if t.id in swapped else "ΛΕΙΠΕΙ"))])  # noqa: SLF001
        z.writestr("agores-kai-apodeiktika.csv", "\ufeff" + out.getvalue())
    return buf.getvalue()
