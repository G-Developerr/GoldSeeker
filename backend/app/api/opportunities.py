# ruff: noqa: E501
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.api.learning import get_view_factory
from app.api.research import _asset_out, _cycle_out
from app.core.db import get_db
from app.models import AssetAssessment, ResearchCycle, User, Venue, WatchlistItem
from app.services import (
    audit,
    btc_gate,
    live_prices,
    news,
    precheck,
    presell,
    scenarios,
    scoring,
    sizing,
    validator,
)
from app.services import risk as risk_svc
from app.services.research import TREND_REASON

router = APIRouter(prefix="/api", tags=["opportunities"])


TREND = set(TREND_REASON.values())


def _latest_cycle(db: Session) -> ResearchCycle | None:
    return db.scalar(
        select(ResearchCycle)
        .where(ResearchCycle.status.in_(("completed", "partial")))
        .order_by(ResearchCycle.id.desc())
        .limit(1)
    )


def _item(db: Session, ctx: sizing.Context, a: AssetAssessment, watched: set[str]) -> dict:
    t = a.technical or {}
    price, price_at = live_prices.of(a)
    sz = sizing.size(
        db, ctx, symbol=a.symbol, coingecko_id=a.coingecko_id, entry_eur=price, stop_eur=t.get("invalidation_eur")
    )
    return {
        "asset": {**_asset_out(a), "composite_score": a.composite_score, "price_eur": price, "price_retrieved_at": price_at},
        "evaluation": scoring.explain(a.evaluation),
        "sizing": sz,
        "validation": validator.validate(a, sz),
        "watched": a.coingecko_id in watched,
    }


@router.get("/opportunities")
def opportunities(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    c = _latest_cycle(db)
    if c is None:
        return {"cycle": None, "items": [], "vetoed": []}
    assets = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == c.id)).all()
    cands = sorted((a for a in assets if a.stage == "candidate"), key=lambda a: a.rank_in_cycle or 0)
    vetoed = [a for a in assets if "risk_veto" in (a.reasons or [])]
    ctx = sizing.build_context(db, user)
    watched = set(db.scalars(select(WatchlistItem.coingecko_id).where(WatchlistItem.user_id == user.id)).all())
    return {
        "cycle": _cycle_out(c),
        "items": [_item(db, ctx, a, watched) for a in cands],
        "vetoed": [
            {"asset": {**_asset_out(a), "composite_score": a.composite_score}, "evaluation": scoring.explain(a.evaluation)}
            for a in vetoed
        ],
        # A good technical picture, held back by Bitcoin's trend before anything else was asked. Seen, never proposed.
        "waiting": [
            {**_asset_out(a), "composite_score": a.composite_score}
            for a in sorted(assets, key=lambda a: -(a.technical_score or 0)) if a.stage == "analysed" and TREND & set(a.reasons or []) and not _in_danger(db, a)
        ],
        "has_profile": ctx.summary is not None,
        "real_money_allowed": bool(ctx.summary and ctx.summary.real_money_allowed),
        "phase": ctx.summary.phase if ctx.summary else None,
    }


def _in_danger(db: Session, a: AssetAssessment) -> bool:
    """A headline about a theft, a fraud or the like that names this coin."""
    alias = news.CoinAlias(a.symbol, a.name)
    found = {f for _, n in news.recent_risk(db, a.symbol, a.name) for f in news.about_coin(n, alias)}
    return any(news.RISK_SEVERITY.get(f) == "critical" for f in found)


@router.get("/opportunities/gate")
def gate(_: User = Depends(current_user), factory: Callable = Depends(get_view_factory)) -> dict | None:
    """Bitcoin against its EMA200, and how long earlier waits lasted."""
    src, close = factory()
    try:
        return btc_gate.view(src)
    finally:
        close()


class ScenarioIn(BaseModel):
    amounts: list[Decimal] = Field(min_length=1, max_length=8)
    coingecko_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,119}$")
    venue_key: str | None = Field(default=None, max_length=48)


@router.post("/opportunities/scenarios")
def run_scenarios(body: ScenarioIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    ctx = sizing.build_context(db, user)
    entry = stop = target = None
    symbol = None
    if body.coingecko_id:
        a = db.scalar(
            select(AssetAssessment)
            .join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id)
            .where(AssetAssessment.coingecko_id == body.coingecko_id, ResearchCycle.status.in_(("completed", "partial")))
            .order_by(AssetAssessment.cycle_id.desc())
            .limit(1)
        )
        if a is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Δεν υπάρχει έρευνα για αυτό το νόμισμα ακόμα")
        t = a.technical or {}
        entry, stop, target, symbol = live_prices.of(a)[0], t.get("invalidation_eur"), t.get("resistance_eur"), a.symbol
    if body.venue_key:
        venue = db.scalar(select(Venue).where(Venue.key == body.venue_key))
        if venue is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Άγνωστη πλατφόρμα")
    else:
        venue, _ = sizing.choose_venue(db, ctx, symbol or "")
    if venue is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Δεν υπάρχει ενεργή πλατφόρμα αγοράς")
    max_loss = None
    if ctx.summary is not None and ctx.summary.real_money_allowed:
        max_loss = sizing._m(
            min(sizing.crypto_capital(ctx) * ctx.summary.limits.max_risk_per_position_pct, sizing.monthly_loss_left(ctx))
        )
    try:
        results = [
            scenarios.simulate(venue, amt, entry=entry, stop=stop, target=target, max_loss_eur=max_loss)
            for amt in body.amounts
        ]
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return {
        "symbol": symbol,
        "entry_eur": entry,
        "stop_eur": stop,
        "target_eur": target,
        "default_amounts": list(scenarios.DEFAULT_AMOUNTS),
        "results": results,
    }


class CheckIn(BaseModel):
    coingecko_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,119}$")
    amount_eur: Decimal = Field(gt=0, le=scenarios.MAX_AMOUNT, max_digits=12, decimal_places=2)


@router.post("/check")
def check_before_buying(body: CheckIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """A POST, so that the amount never lands in an address or a log. Nothing is stored."""
    try:
        return precheck.check(db, user, body.coingecko_id, body.amount_eur)
    except precheck.PrecheckError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


class SellIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=24)
    percent: Decimal | None = Field(default=None, gt=0, le=100, max_digits=5, decimal_places=2)
    amount_eur: Decimal | None = Field(default=None, gt=0, le=scenarios.MAX_AMOUNT * 100, max_digits=12, decimal_places=2)


@router.get("/check/sell")
def what_can_be_sold(user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    return {"coins": presell.coins(db, user)}


@router.post("/check/sell")
def check_before_selling(body: SellIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    """A POST for the same reason. Nothing is stored and nothing is ordered."""
    try:
        return presell.check(db, user, body.symbol, percent=body.percent, amount_eur=body.amount_eur)
    except presell.PresellError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e


@router.get("/risk")
def risk(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return risk_svc.overview(db, user)


class WeightsIn(BaseModel):
    technical: int
    liquidity: int
    fundamentals: int
    news: int
    regime: int


@router.put("/risk/weights")
def set_weights(body: WeightsIn, user: User = Depends(owner_user), db: Session = Depends(get_db)) -> dict:
    try:
        w = scoring.set_weights(db, body.model_dump())
    except scoring.WeightsError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    audit.record(db, "scoring.weights_changed", user_id=user.id, weights=w)
    db.commit()
    return {"weights": w, "note": "Ισχύουν από τον επόμενο κύκλο έρευνας. Τα veto δεν αλλάζουν ποτέ."}
