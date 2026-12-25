# ruff: noqa: E501
"""Phase 6: learning. Signal outcomes, paper trading, backtesting lab."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RowId, current_user, owner_user
from app.core.db import get_db
from app.models import BacktestRun, User
from app.services import autopaper, backtest, benchmark, outcomes, paper, portfolio_path, race, truth

router = APIRouter(prefix="/api/learning", tags=["learning"])

SYMBOL = r"^[A-Za-z0-9._\-]{1,24}$"
CG_ID = r"^[a-z0-9][a-z0-9-]{0,119}$"


def get_price_factory() -> paper.PriceFactory:
    """Overridable in tests (no real network)."""
    return paper.default_prices


def get_view_factory(factory: paper.PriceFactory = Depends(get_price_factory)) -> paper.PriceFactory:
    """For screens that only show: the same prices, kept for a moment."""
    return paper.view_prices if factory is paper.default_prices else factory


def get_backtest_runner() -> backtest.Runner:
    return backtest.thread_runner


@contextmanager
def _prices(factory: paper.PriceFactory) -> Iterator[paper.PriceSource]:
    src, close = factory()
    try:
        yield src
    finally:
        close()


def _bad(e: Exception) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


# ---- signal outcomes ---------------------------------------------------------------------------

@router.get("/outcomes")
def get_outcomes(
    scope: Literal["episodes", "all"] = "episodes",
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return outcomes.stats(db, scope)


@router.get("/signals")
def get_signals(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    episodes: bool = False,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return outcomes.signals_with_outcomes(db, limit, offset, episodes)


@router.get("/truth")
def get_truth(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Every published signal as the rule would have lived it, losses included."""
    return truth.view(db)


@router.get("/race")
def get_race(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Our rule and the slow trend side by side since 21/12/2026, with virtual money."""
    return race.view(db)


# ---- paper trading -----------------------------------------------------------------------------

class AccountIn(BaseModel):
    start_eur: Decimal = Field(ge=10, le=1_000_000, decimal_places=2)


class BuyIn(BaseModel):
    coingecko_id: str = Field(pattern=CG_ID)
    amount_eur: Decimal = Field(gt=0, le=Decimal("1e6"), decimal_places=2)
    stop_eur: Decimal | None = Field(default=None, gt=0, le=Decimal("1e9"))
    target_eur: Decimal | None = Field(default=None, gt=0, le=Decimal("1e9"))
    signal_id: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=300)
    follow_rule: bool = False


class SellIn(BaseModel):
    symbol: str = Field(pattern=SYMBOL)
    percent: Decimal = Field(default=Decimal("100"), gt=0, le=100)


class AutoIn(BaseModel):
    on: bool


class LevelsIn(BaseModel):
    stop_eur: Decimal | None = Field(default=None, gt=0, le=Decimal("1e9"))
    target_eur: Decimal | None = Field(default=None, gt=0, le=Decimal("1e9"))
    follow_rule: bool = False


def _paper_state(db: Session, user: User, factory: paper.PriceFactory) -> dict[str, Any]:
    with _prices(factory) as src:
        s = paper.summary(db, user, src)
    return {"summary": s, "accounts": paper.history_accounts(db, user), "auto": autopaper.state(paper.active_account(db, user))}


@router.get("/paper")
def get_paper(
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_view_factory),
) -> dict[str, Any]:
    return _paper_state(db, user, factory)


@router.get("/paper/rule")
def paper_rule(_: User = Depends(current_user), factory: paper.PriceFactory = Depends(get_view_factory)) -> dict[str, str]:
    """Whether the app's rule buys now or waits, before the owner presses the button."""
    with _prices(factory) as src:
        return {"state": paper.rule_state(src)}


@router.post("/paper/account")
def open_paper(
    body: AccountIn,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_price_factory),
) -> dict[str, Any]:
    with _prices(factory) as src:
        try:
            paper.open_account(db, user, body.start_eur, src)
        except paper.PaperError as e:
            raise _bad(e) from e
    return _paper_state(db, user, factory)


@router.post("/paper/auto")
def paper_auto(
    body: AutoIn, user: User = Depends(owner_user), db: Session = Depends(get_db),
    factory: Callable = Depends(get_view_factory),
) -> dict[str, Any]:  # fmt: skip
    """Virtual money only: every new signal becomes a paper position by itself, or no longer."""
    try:
        autopaper.switch(db, user, body.on)
    except paper.PaperError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _paper_state(db, user, factory)


@router.post("/paper/buy")
def paper_buy(
    body: BuyIn,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_price_factory),
) -> dict[str, Any]:
    with _prices(factory) as src:
        try:
            paper.buy(db, user, src, coingecko_id=body.coingecko_id, amount_eur=body.amount_eur, stop_eur=body.stop_eur,
                      target_eur=body.target_eur, signal_id=body.signal_id, note=body.note, follow_rule=body.follow_rule)
        except paper.PaperError as e:
            raise _bad(e) from e
    return _paper_state(db, user, factory)


@router.post("/paper/sell")
def paper_sell(
    body: SellIn,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_price_factory),
) -> dict[str, Any]:
    with _prices(factory) as src:
        try:
            paper.sell(db, user, src, symbol=body.symbol, fraction=body.percent / 100)
        except paper.PaperError as e:
            raise _bad(e) from e
    return _paper_state(db, user, factory)


@router.put("/paper/levels/{symbol}")
def paper_levels(
    symbol: str,
    body: LevelsIn,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_price_factory),
) -> dict[str, Any]:
    with _prices(factory) as src:
        try:
            paper.set_levels(db, user, src, symbol, body.stop_eur, body.target_eur, body.follow_rule)
        except paper.PaperError as e:
            raise _bad(e) from e
    return _paper_state(db, user, factory)


# ---- comparison with a fixed monthly BTC/ETH purchase ------------------------------------------

class PlanIn(BaseModel):
    monthly_eur: Decimal = Field(ge=1, le=1_000_000, decimal_places=2)
    btc_pct: int = Field(ge=0, le=100)


@router.get("/benchmark")
def get_benchmark(
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_view_factory),
) -> dict[str, Any]:
    with _prices(factory) as src:
        return benchmark.both(db, user, src)


@router.get("/portfolio-path")
def get_portfolio_path(
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_view_factory),
) -> dict[str, Any] | None:
    """The real portfolio day by day, and what each coin brought."""
    with _prices(factory) as src:
        return portfolio_path.view(db, user, src)


@router.put("/benchmark")
def put_benchmark(
    body: PlanIn,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    factory: Callable = Depends(get_price_factory),
) -> dict[str, Any]:
    try:
        benchmark.set_plan(db, user, body.monthly_eur, body.btc_pct)
    except benchmark.BenchmarkError as e:
        raise _bad(e) from e
    with _prices(factory) as src:
        return benchmark.both(db, user, src)


# ---- backtesting -------------------------------------------------------------------------------

class BacktestIn(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=backtest.MAX_SYMBOLS)
    history_days: int = 1000
    train_days: int = 365
    test_days: int = 90
    fee_pct: float | None = None
    slippage_pct: float = 0.1


@router.get("/backtests")
def list_backtests(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    backtest.release_stale(db)
    runs = db.scalars(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(backtest.KEEP_RUNS)).all()
    return {
        "runs": [backtest.run_out(r) for r in runs],
        "suggestions": backtest.suggestions(db),
        "default_fee_pct": backtest.default_fee_pct(db),
        "limits": backtest.LIMITS,
        "max_symbols": backtest.MAX_SYMBOLS,
        "grid": {"min_score": backtest.GRID_MIN_SCORE, "max_hold": backtest.GRID_MAX_HOLD, "use_target": backtest.GRID_TARGET},
        "live_rule": backtest.LIVE_RULE,
        "previous_rule": backtest.PREVIOUS_RULE,
    }


@router.get("/backtests/{run_id}")
def get_backtest(run_id: RowId, _: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    r = db.get(BacktestRun, run_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν βρέθηκε η δοκιμή")
    return backtest.run_out(r, full=True)


@router.post("/backtests")
def start_backtest(
    body: BacktestIn,
    user: User = Depends(owner_user),
    db: Session = Depends(get_db),
    runner: Callable = Depends(get_backtest_runner),
) -> dict[str, Any]:
    try:
        r = backtest.start(db, user, body.model_dump(), runner)
    except backtest.BacktestError as e:
        raise _bad(e) from e
    db.refresh(r)
    return backtest.run_out(r)
