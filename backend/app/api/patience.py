# ruff: noqa: E501
"""The 24-hour wait, the monthly plan and the read-only connection with Revolut X. Nothing here can order anything."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RowId, owner_user, secret_rate_limit
from app.api.portfolio import get_binance
from app.core.db import get_db
from app.models import User
from app.providers.binance import Binance
from app.services import cooling, monthly_plan, revolut_link, scenarios
from app.services.portfolio import PortfolioError

router = APIRouter(prefix="/api", tags=["patience"])


def get_revolut() -> revolut_link.Factory:
    """Overridable in tests (no network)."""
    return revolut_link.default_factory


def _bad(e: Exception) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))


# ---------------------------------------------------------------- 24 hours


class WaitIn(BaseModel):
    coingecko_id: str = Field(min_length=1, max_length=120)
    amount_eur: Decimal | None = Field(default=None, gt=0, le=scenarios.MAX_AMOUNT, max_digits=12, decimal_places=2)


@router.get("/waits")
def waits(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return cooling.view(db, user)


@router.post("/waits")
def start_wait(body: WaitIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        w = cooling.start(db, user, body.coingecko_id, body.amount_eur)
    except cooling.WaitError as e:
        raise _bad(e) from e
    return cooling.out(w, w.started_at)


@router.post("/waits/{wait_id}/stop")
def stop_wait(wait_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        cooling.stop(db, user, wait_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except cooling.WaitError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return {"ok": True}


@router.delete("/waits/{wait_id}")
def delete_wait(wait_id: RowId, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        cooling.remove(db, user, wait_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return {"ok": True}


# ---------------------------------------------------------------- the plan


class PlanIn(BaseModel):
    monthly_eur: Decimal = Field(gt=0, le=monthly_plan.MOST, max_digits=12, decimal_places=2)
    btc_pct: int = Field(ge=0, le=100)
    day: int = Field(ge=1, le=31)


class ActiveIn(BaseModel):
    active: bool


@router.get("/plan")
def plan(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return monthly_plan.view(db, user)


@router.put("/plan")
def save_plan(body: PlanIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        monthly_plan.save(db, user, body.monthly_eur, body.btc_pct, body.day)
    except monthly_plan.PlanError as e:
        raise _bad(e) from e
    return monthly_plan.view(db, user)


@router.post("/plan/active")
def pause_plan(body: ActiveIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        monthly_plan.pause(db, user, body.active)
    except monthly_plan.PlanError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return monthly_plan.view(db, user)


@router.delete("/plan")
def delete_plan(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    monthly_plan.remove(db, user)
    return monthly_plan.view(db, user)


# ---------------------------------------------------------------- Revolut X, read only


class KeyIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=400)


class AutoIn(BaseModel):
    auto: bool


class RefsIn(BaseModel):
    refs: list[Annotated[str, Field(pattern=r"^[0-9a-fA-F-]{36}:[0-9]$")]] = Field(min_length=1, max_length=20_000)


@router.get("/revolut-x")
def link_state(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return revolut_link.view(db)


@router.post("/revolut-x/start", dependencies=[Depends(secret_rate_limit)])
def link_start(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        return revolut_link.start(db, user)
    except revolut_link.LinkError as e:
        raise _bad(e) from e


@router.post("/revolut-x/key", dependencies=[Depends(secret_rate_limit)])
def link_key(
    body: KeyIn, user: User = Depends(owner_user), db: Session = Depends(get_db),
    factory: revolut_link.Factory = Depends(get_revolut),
) -> dict:  # fmt: skip
    try:
        return revolut_link.finish(db, user, body.api_key, factory)
    except revolut_link.LinkError as e:
        raise _bad(e) from e


@router.delete("/revolut-x")
def link_remove(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    revolut_link.remove(db, user)
    return revolut_link.view(db)


@router.post("/revolut-x/auto")
def link_auto(body: AutoIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        return revolut_link.set_auto(db, user, body.auto)
    except revolut_link.LinkError as e:
        raise _bad(e) from e


@router.post("/revolut-x/read")
def link_read(
    everything: bool = False, user: User = Depends(owner_user), db: Session = Depends(get_db),
    factory: revolut_link.Factory = Depends(get_revolut), binance: Callable[[], Binance] = Depends(get_binance),
) -> dict:  # fmt: skip
    """What is new there. Nothing goes into the portfolio before the owner says so."""
    try:
        return revolut_link.look(db, user, factory, binance, everything=everything)
    except revolut_link.LinkError as e:
        raise _bad(e) from e


@router.post("/revolut-x/accept")
def link_accept(body: RefsIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        return {"imported": revolut_link.accept(db, user, set(body.refs))}
    except (revolut_link.LinkError, PortfolioError) as e:
        raise _bad(e) from e


@router.post("/revolut-x/ignore")
def link_ignore(body: RefsIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    """These are not asked about again. «Διάβασε τα πάντα» still shows them."""
    try:
        return revolut_link.ignore(db, user, set(body.refs))
    except revolut_link.LinkError as e:
        raise _bad(e) from e
