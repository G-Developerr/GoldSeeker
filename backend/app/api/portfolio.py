from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RowId, current_user, owner_user
from app.core.db import get_db
from app.core.locks import money_lock
from app.models import User
from app.providers.binance import Binance
from app.services import guard, proofs, revolut_import
from app.services import opportunity_fund as fund_svc
from app.services import portfolio as svc
from app.services import profile as profile_svc
from app.services.finance_engine import compute_summary

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])

SYMBOL = r"^[A-Za-z0-9._\-]{1,24}$"


class TxIn(BaseModel):
    kind: Literal["buy", "sell"]
    symbol: str = Field(pattern=SYMBOL)
    coingecko_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,119}$")
    venue_key: str | None = Field(default=None, max_length=48)
    quantity: Decimal = Field(gt=0, le=Decimal("1e15"))
    price_eur: Decimal = Field(gt=0, le=Decimal("1e9"))
    fee_eur: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("1e7"))
    executed_at: datetime
    note: str | None = Field(default=None, max_length=300)
    from_fund: bool = False
    exchanged: bool = False


class ApprovalIn(BaseModel):
    symbol: str = Field(pattern=SYMBOL)
    amount_eur: Decimal = Field(gt=0, le=Decimal("1e6"), decimal_places=2)


@router.get("")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return svc.public(svc.summary(db, user))


@router.get("/guard")
def guard_view(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return guard.view(db, user)


@router.get("/transactions")
def list_transactions(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return [svc.tx_out(t) for t in reversed(svc.transactions(db, user))]


@router.post("/transactions")
def add_transaction(body: TxIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        row = svc.add_transaction(db, user, **body.model_dump())
    except svc.PortfolioError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return {"id": row.id}


@router.delete("/transactions/{tx_id}")
def delete_transaction(tx_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        svc.delete_transaction(db, user, tx_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except svc.PortfolioError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {"ok": True}


def get_binance() -> Callable[[], Binance]:
    """Overridable in tests."""
    from app.providers.registry import record_status

    return lambda: Binance(on_status=record_status)


async def _statement(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > revolut_import.MAX_BYTES:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE, "Το αρχείο είναι πολύ μεγάλο (όριο 2 MB)"
            )
    return bytes(data)


# The path keeps the name of the first source; the file itself shows whether it is of Binance or Kraken.
@router.post("/import/revolut-x/preview")
def import_preview(
    user: User = Depends(owner_user), raw: bytes = Depends(_statement), db: Session = Depends(get_db),
    binance: Callable[[], Binance] = Depends(get_binance),
) -> dict:  # fmt: skip
    """What the statement holds and what would be imported. Saves nothing."""
    try:
        return revolut_import.out(revolut_import.analyse(db, user, raw, binance))
    except revolut_import.ImportFileError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e


@router.post("/import/revolut-x")
def import_commit(
    lines: str = Query(pattern=r"^\d{1,7}(,\d{1,7})*$", max_length=50_000),
    user: User = Depends(owner_user),
    raw: bytes = Depends(_statement),
    db: Session = Depends(get_db),
    binance: Callable[[], Binance] = Depends(get_binance),
    keep: str | None = Header(default=None, alias="X-Keep-Name", max_length=1200),
) -> dict:
    """The same file again, with the line numbers the owner chose. With a name, it is also kept as proof."""
    chosen = {int(x) for x in lines.split(",")}
    try:
        added = revolut_import.commit(db, user, raw, chosen, binance)
    except (revolut_import.ImportFileError, svc.PortfolioError) as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    kept, why = False, None
    if keep is not None:
        try:
            proofs.add(db, user, unquote(keep), raw, [t.id for t in added if t.kind == "buy"])
            kept = True
        except proofs.ProofError as e:  # the movements are in: only the paper was refused
            db.rollback()
            why = str(e)
    return {"imported": len(added), "kept": kept, "not_kept": why}


@router.get("/export.csv")
def export(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> Response:
    return Response(
        svc.export_csv(db, user),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="goldseeker-portfolio.csv"',
                 "Cache-Control": "no-store"},
    )


def _fund_state(db: Session, user: User) -> dict | None:
    p = profile_svc.get_active_profile(db, user)
    if p is None:
        return None
    s = compute_summary(p)
    return fund_svc.state(db, user, svc.transactions(db, user), s.crypto_monthly_cap, s.real_money_allowed)


@router.get("/fund")
def fund(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict | None:
    return _fund_state(db, user)


@router.post("/fund/approvals")
def approve(body: ApprovalIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    with money_lock:
        st = _fund_state(db, user)
        if st is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Χρειάζεται πρώτα εγκεκριμένο οικονομικό προφίλ")
        try:
            a = fund_svc.approve(db, user, body.symbol, body.amount_eur, st)
        except fund_svc.FundError as e:
            raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return fund_svc.approval_out(a)


@router.delete("/fund/approvals/{approval_id}")
def revoke(approval_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        fund_svc.revoke(db, user, approval_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return {"ok": True}
