from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.core.config import get_settings
from app.core.db import get_db
from app.models import AssetAssessment, ProviderStatus, ResearchCycle, SignalLedgerEntry, User
from app.services import research, scheduler
from app.services.filters import REASON_EL
from app.services.providers import PROVIDERS

router = APIRouter(prefix="/api", tags=["research"])


def get_runner() -> scheduler.ProvidersFactory:
    """Overridable in tests to inject mocked providers."""
    return scheduler.default_providers


def get_llm_factory() -> scheduler.LLMFactory:
    return scheduler.default_llm


def _cycle_out(c: ResearchCycle) -> dict[str, Any]:
    return {
        "id": c.id,
        "trigger": c.trigger,
        "status": c.status,
        "started_at": c.started_at,
        "finished_at": c.finished_at,
        "venue_key": c.venue_key,
        "venue_mode": c.venue_mode,
        "engine_version": c.engine_version,
        "universe_size": c.universe_size,
        "passed_filters": c.passed_filters,
        "analysed": c.analysed,
        "candidates": c.candidates,
        "market": c.market or {},
        "data_warnings": c.data_warnings or [],
        "summary_text": c.summary_text,
        "summary_source": c.summary_source,
        "error": c.error,
    }


def _asset_out(a: AssetAssessment) -> dict[str, Any]:
    return {
        "symbol": a.symbol,
        "name": a.name,
        "coingecko_id": a.coingecko_id,
        "rank": a.rank,
        "stage": a.stage,
        "reasons": a.reasons or [],
        "reasons_el": [REASON_EL.get(r, r) for r in a.reasons or []],
        "price_eur": a.price_eur,
        "market_cap_eur": a.market_cap_eur,
        "volume_24h_eur": a.volume_24h_eur,
        "change_24h_pct": a.change_24h_pct,
        "change_7d_pct": a.change_7d_pct,
        "price_retrieved_at": a.price_retrieved_at,
        "venue_available": a.venue_available,
        "candle_pair": a.candle_pair,
        "technical": a.technical,
        "technical_score": a.technical_score,
        "data_quality": a.data_quality,
        "status": a.status,
        "rank_in_cycle": a.rank_in_cycle,
    }


def _cycle_detail(db: Session, c: ResearchCycle) -> dict[str, Any]:
    assets = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == c.id)).all()
    candidates = sorted((a for a in assets if a.stage == "candidate"), key=lambda a: a.rank_in_cycle or 0)
    analysed = sorted((a for a in assets if a.stage == "analysed"), key=lambda a: -(a.technical_score or 0))
    filtered = [a for a in assets if a.stage == "filtered"]
    reasons = Counter(r for a in filtered for r in a.reasons or [])
    return {
        **_cycle_out(c),
        "candidates_list": [_asset_out(a) for a in candidates],
        "analysed_list": [_asset_out(a) for a in analysed],
        "rejections": [
            {"reason": r, "label": REASON_EL.get(r, r), "count": n} for r, n in reasons.most_common()
        ],
        "filtered_list": [
            {
                "symbol": a.symbol,
                "name": a.name,
                "rank": a.rank,
                "reasons_el": [REASON_EL.get(r, r) for r in a.reasons or []],
            }
            for a in sorted(filtered, key=lambda a: a.rank or 10**6)
        ],
    }


@router.post("/research/run")
def run_now(
    background: BackgroundTasks,
    _: User = Depends(owner_user),
    db: Session = Depends(get_db),
    providers_factory: scheduler.ProvidersFactory = Depends(get_runner),
    llm_factory: scheduler.LLMFactory = Depends(get_llm_factory),
) -> dict:
    try:
        cycle = research.start_cycle(db, "manual")
    except research.CycleAlreadyRunning as e:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ένας κύκλος έρευνας τρέχει ήδη") from e
    background.add_task(scheduler.run_started_cycle, cycle.id, providers_factory, llm_factory)
    return {"cycle_id": cycle.id, "status": "running"}


@router.get("/research/schedule")
def schedule(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    running = db.scalar(select(ResearchCycle).where(ResearchCycle.status == "running"))
    return {
        "enabled": s.research_scheduler_enabled,
        "interval_hours": s.research_interval_hours,
        "next_run_at": scheduler.next_run_at(db) if s.research_scheduler_enabled else None,
        "running_cycle_id": running.id if running else None,
        "ai_narrative": bool(s.ollama_model),
    }


@router.get("/research/cycles")
def cycles(limit: int = 20, _: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    limit = max(1, min(limit, 100))
    rows = db.scalars(select(ResearchCycle).order_by(ResearchCycle.id.desc()).limit(limit)).all()
    return [_cycle_out(c) for c in rows]


@router.get("/research/cycles/latest")
def latest_cycle(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict | None:
    c = db.scalar(
        select(ResearchCycle)
        .where(ResearchCycle.status.in_(("completed", "partial")))
        .order_by(ResearchCycle.id.desc())
        .limit(1)
    )
    return _cycle_detail(db, c) if c else None


@router.get("/research/cycles/{cycle_id}")
def cycle_detail(cycle_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    c = db.get(ResearchCycle, cycle_id)
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cycle not found")
    return _cycle_detail(db, c)


@router.get("/research/ledger")
def ledger(limit: int = 100, _: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    limit = max(1, min(limit, 500))
    rows = db.scalars(select(SignalLedgerEntry).order_by(SignalLedgerEntry.id.desc()).limit(limit)).all()
    return [
        {
            "id": r.id,
            "cycle_id": r.cycle_id,
            "created_at": r.created_at,
            "symbol": r.symbol,
            "venue_key": r.venue_key,
            "status": r.status,
            "price_eur_at_publication": r.price_eur_at_publication,
            "price_retrieved_at": r.price_retrieved_at,
            "technical_score": r.technical_score,
            "support": r.support,
            "resistance": r.resistance,
            "invalidation": r.invalidation,
            "engine_version": r.engine_version,
        }
        for r in rows
    ]


@router.get("/market/overview")
def market_overview(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    c = db.scalar(
        select(ResearchCycle)
        .where(ResearchCycle.status.in_(("completed", "partial")))
        .order_by(ResearchCycle.id.desc())
        .limit(1)
    )
    if c is None:
        return {"cycle": None, "assets": []}
    assets = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == c.id)).all()
    top = sorted(assets, key=lambda a: a.rank or 10**6)[:100]
    return {"cycle": _cycle_out(c), "assets": [_asset_out(a) for a in top]}


@router.get("/providers/status")
def providers_status(_: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    health = {p.provider_key: p for p in db.scalars(select(ProviderStatus)).all()}
    out = []
    for info in PROVIDERS:
        h = health.get(info.key)
        out.append(
            {
                "key": info.key,
                "name": info.name,
                "category": info.category,
                "paid": info.paid,
                "phase": info.phase,
                "docs_url": info.docs_url,
                "notes": info.notes,
                "in_use": h is not None,
                "last_success_at": h.last_success_at if h else None,
                "last_failure_at": h.last_failure_at if h else None,
                "last_error": h.last_error if h else None,
                "consecutive_failures": h.consecutive_failures if h else 0,
                "total_calls": h.total_calls if h else 0,
                "total_failures": h.total_failures if h else 0,
                "last_latency_ms": h.last_latency_ms if h else None,
            }
        )
    return out


@router.get("/research/stats")
def stats(_: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    by_status = dict(
        db.execute(select(ResearchCycle.status, func.count()).group_by(ResearchCycle.status)).all()
    )
    return {
        "cycles_by_status": by_status,
        "ledger_entries": db.scalar(select(func.count()).select_from(SignalLedgerEntry)) or 0,
    }
