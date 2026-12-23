"""Runs research cycles: on demand (API) and every `research_interval_hours` (in-process loop).

Single-instance deployment: the database lock in `research.start_cycle` prevents overlap,
and a cycle that stops sending heartbeats is released after 30 minutes.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.llm import LLMProvider, default_llm
from app.core.config import get_settings
from app.core.db import session_factory, utcnow
from app.models import AssetAssessment, ResearchCycle
from app.providers.registry import Providers, default_providers
from app.services import automation, fundamentals, jobs, news, own_coins, research

log = logging.getLogger("goldseeker.scheduler")

ProvidersFactory = Callable[[], Providers]
LLMFactory = Callable[[], LLMProvider | None]
CHECK_EVERY_SECONDS = 60
RETRY_AFTER_FAILURE = timedelta(minutes=30)


def cycle_config() -> research.CycleConfig:
    s = get_settings()
    return research.CycleConfig(
        universe_pages=s.research_universe_pages,
        max_deep=s.research_max_deep_analysis,
        max_candidates=s.research_max_candidates,
    )


def run_started_cycle(
    cycle_id: int,
    providers_factory: ProvidersFactory = default_providers,
    llm_factory: LLMFactory = default_llm,
) -> None:
    """Execute a cycle created by `research.start_cycle`, in its own session.

    Whatever happens, the cycle does not stay "running".
    """
    with session_factory()() as db:
        cycle = db.get(ResearchCycle, cycle_id)
        if cycle is None or cycle.status != "running":
            return
        providers: Providers | None = None
        try:
            providers = providers_factory()
            # Fundamentals and recent headlines feed the multi-factor score; without enrichment only
            # cached ones are used (unknown news = no upgrade, never "no bad news").
            enrich = get_settings().research_enrich_after_cycle
            phase3 = fundamentals.default_phase3 if enrich else None
            if enrich:
                try:
                    news.refresh_if_stale(db)
                except Exception:  # noqa: BLE001 - headlines are best effort
                    db.rollback()
                    log.warning("News refresh before the cycle failed", exc_info=True)
            research.run_cycle(
                db, providers, cfg=cycle_config(), llm=llm_factory(), cycle=cycle, phase3=phase3
            )
        except Exception as e:  # noqa: BLE001 - recorded on the cycle below
            log.exception("Research cycle %s failed", cycle_id)
            db.rollback()
            cycle = db.get(ResearchCycle, cycle_id)
            if cycle is not None and cycle.status == "running":
                cycle.status, cycle.finished_at = "failed", utcnow()
                cycle.error = f"Απρόβλεπτο σφάλμα: {type(e).__name__}"
                db.commit()
        finally:
            if providers is not None:
                providers.close()
        _record_cycle(db, cycle_id)
    if get_settings().research_enrich_after_cycle:
        enrich_after_cycle(cycle_id)
    # Phase 5: notifications about this cycle (best effort, never affects research).
    automation.run_after_cycle(cycle_id)


def _record_cycle(db: Session, cycle_id: int) -> None:
    """System Health: the cycle's outcome as a job run (failure reason without personal data)."""
    db.expire_all()
    c = db.get(ResearchCycle, cycle_id)
    if c is None:
        return
    ms = int(((c.finished_at or utcnow()) - c.started_at).total_seconds() * 1000)
    jobs.record(db, "research", ok=c.status in ("completed", "partial"), error=c.error, duration_ms=ms)


def enrich_after_cycle(
    cycle_id: int,
    feeds_factory: news.FeedsFactory = news.default_feeds,
    phase3_factory: fundamentals.Phase3Factory = fundamentals.default_phase3,
) -> None:
    """Best effort, after the cycle is saved: fresh news, and the fundamentals of the owner's coins and
    of the candidates (each at most once a day)."""
    with session_factory()() as db:
        try:
            news.refresh(db, feeds_factory)
        except Exception as e:  # noqa: BLE001 - enrichment must never affect the cycle
            db.rollback()
            log.warning("News refresh failed", exc_info=True)
            jobs.record(db, "enrich", ok=False, error=f"Ειδήσεις: {type(e).__name__}")
        else:
            jobs.record(db, "enrich", ok=True)
        ids = db.scalars(
            select(AssetAssessment.coingecko_id).where(
                AssetAssessment.cycle_id == cycle_id, AssetAssessment.stage == "candidate"
            )
        ).all()
        for coingecko_id in dict.fromkeys([*own_coins.to_analyse(db), *ids]):
            try:
                fundamentals.get_or_refresh(db, coingecko_id, phase3_factory)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.warning("Fundamentals refresh failed for %s", coingecko_id, exc_info=True)


def next_run_at(db: Session) -> datetime:
    """Every `research_interval_hours` after the last start; sooner after a failure."""
    # A cycle dated in the future was recorded while the computer's clock was wrong: it does not count.
    last = db.scalars(
        select(ResearchCycle).where(ResearchCycle.started_at <= utcnow() + timedelta(minutes=5))
        .order_by(ResearchCycle.started_at.desc()).limit(1)
    ).first()
    if last is None:
        return utcnow()
    if last.status == "failed":
        return (last.finished_at or last.started_at) + RETRY_AFTER_FAILURE
    return last.started_at + timedelta(hours=get_settings().research_interval_hours)


def run_if_due(
    providers_factory: ProvidersFactory = default_providers, llm_factory: LLMFactory = default_llm
) -> int | None:
    """Start and run a scheduled cycle when one is due. Returns its id, or None."""
    with session_factory()() as db:
        research.release_stale(db)  # a cycle cut off by a crash is a failure: retried like one
        if next_run_at(db) > utcnow():
            return None
        try:
            cycle_id = research.start_cycle(db, "scheduled").id
        except research.CycleAlreadyRunning:
            return None
    run_started_cycle(cycle_id, providers_factory, llm_factory)
    return cycle_id


async def scheduler_loop() -> None:
    log.info("Research scheduler started (every %sh)", get_settings().research_interval_hours)
    while True:
        try:
            await asyncio.to_thread(run_if_due)
        except Exception:  # noqa: BLE001 - keep the loop alive
            log.exception("Scheduler tick failed")
        try:
            await asyncio.to_thread(automation.tick)
        except Exception:  # noqa: BLE001
            log.exception("Automation tick failed")
        await asyncio.sleep(CHECK_EVERY_SECONDS)
