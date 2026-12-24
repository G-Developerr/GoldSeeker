# ruff: noqa: E501
"""The estimate of the yearly tax and the owner's folder with the papers of the purchases."""

from __future__ import annotations

from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RowId, owner_user
from app.core.db import get_db
from app.models import User
from app.services import proofs, tax
from app.services.portfolio import PortfolioError

router = APIRouter(prefix="/api/tax", tags=["tax"])
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class CoverIn(BaseModel):
    tx_ids: list[int] = Field(max_length=20_000)


@router.get("")
def view(year: int | None = Query(default=None, ge=tax.START_YEAR, le=2100), user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return tax.build(db, user, year)


@router.get("/documents")
def documents(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return proofs.view(db, user)


async def _file(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > proofs.MOST_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Το αρχείο είναι πολύ μεγάλο (όριο {proofs.MOST_BYTES // proofs.MB} MB)")
    return bytes(data)


@router.post("/documents")
def add_document(
    name: str = Header(alias="X-File-Name", max_length=1200), user: User = Depends(owner_user), raw: bytes = Depends(_file), db: Session = Depends(get_db),
) -> dict:  # fmt: skip
    """The name travels in a header: an address would stay in the log."""
    try:
        return {"id": proofs.add(db, user, unquote(name), raw).id}
    except proofs.ProofError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e


@router.put("/documents/{doc_id}/covers")
def cover(doc_id: RowId, body: CoverIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        proofs.cover(db, user, doc_id, body.tx_ids)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except proofs.ProofError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return {"ok": True}


@router.delete("/documents/{doc_id}")
def remove(doc_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        proofs.remove(db, user, doc_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return {"ok": True}


@router.get("/documents/{doc_id}/file")
def download(doc_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> Response:
    try:
        name, kind, raw = proofs.read(db, user, doc_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    # Always saved, never opened inside the app: a file is not a page of it.
    return Response(raw, media_type=kind, headers={**NO_STORE, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/folder.zip")
def folder(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> Response:
    try:
        raw = proofs.folder(db, user)
    except PortfolioError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return Response(raw, media_type="application/zip", headers={**NO_STORE, "Content-Disposition": 'attachment; filename="goldseeker-apodeiktika.zip"'})
