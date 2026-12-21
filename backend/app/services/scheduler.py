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
from app.models import ResearchCycle
from app.providers.registry import Providers, default_providers
from app.services import research

log = logging.getLogger("goldseeker.scheduler")

ProvidersFactory = Callable[[], Providers]
LLMFactory = Callable[[], LLMProvider | None]
CHECK_EVERY_SECONDS = 60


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
    """Execute a cycle created by `research.start_cycle`, in its own session."""
    providers = providers_factory()
    try:
        with session_factory()() as db:
            cycle = db.get(ResearchCycle, cycle_id)
            if cycle is None or cycle.status != "running":
                return
            try:
                research.run_cycle(db, providers, cfg=cycle_config(), llm=llm_factory(), cycle=cycle)
            except Exception:  # noqa: BLE001 - already recorded on the cycle
                log.exception("Research cycle %s failed", cycle_id)
    finally:
        providers.close()


def next_run_at(db: Session) -> datetime:
    last = db.scalar(select(ResearchCycle.started_at).order_by(ResearchCycle.started_at.desc()).limit(1))
    if last is None:
        return utcnow()
    return last + timedelta(hours=get_settings().research_interval_hours)


def run_if_due(
    providers_factory: ProvidersFactory = default_providers, llm_factory: LLMFactory = default_llm
) -> int | None:
    """Start and run a scheduled cycle when one is due. Returns its id, or None."""
    with session_factory()() as db:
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
        await asyncio.sleep(CHECK_EVERY_SECONDS)
