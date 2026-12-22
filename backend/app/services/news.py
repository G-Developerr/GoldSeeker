"""News from official RSS feeds: fetch, store, tag coins, flag risk words.

Tagging and flags are simple keyword rules, shown as such. A flag means "read this before
acting", not a verdict. Headlines are third-party text and are never used as AI instructions.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetAssessment, NewsItem, ResearchCycle
from app.providers.base import ProviderError
from app.providers.registry import record_status
from app.providers.rss import FEEDS, Headline, RssFeed

log = logging.getLogger("goldseeker.news")

REFRESH_EVERY = timedelta(minutes=30)
KEEP_FOR = timedelta(days=90)
RISK_WINDOW = timedelta(hours=72)

# (code, Greek label, severity, pattern). Patterns are case-insensitive except agency acronyms.
RISK_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("hack", "Hack / κλοπή", "critical",
     r"(?i)\b(hack(?:ed|s)?|exploit(?:ed|s)?|drain(?:ed|s)?|stole|stolen|theft|heist|attacker)\b"),
    ("rug", "Πιθανή απάτη (rug pull)", "critical", r"(?i)\b(rug ?pull(?:ed)?|exit scam|ponzi)\b"),
    ("insolvency", "Αφερεγγυότητα / πτώχευση", "critical",
     r"(?i)\b(insolven(?:t|cy)|bankrupt(?:cy)?|(?:halt|paus)(?:s|es|ed)? withdrawals)\b"),
    ("depeg", "Απώλεια σύνδεσης τιμής (depeg)", "critical", r"(?i)\b(de-?peg(?:ged|s)?)\b"),
    ("legal", "Νομικά / ρυθμιστικά", "warning",
     r"(?i:\b(lawsuit|sued|sues|indict(?:ed|ment)|investigat(?:ion|es|ed)|probe|subpoena|fraud"
     r"|arrest(?:ed)?|sanction(?:s|ed)?)\b)|\b(SEC|CFTC|DOJ)\b"),
    ("delisting", "Απόσυρση από ανταλλακτήριο", "warning", r"(?i)\b(delist(?:s|ed|ing)?)\b"),
    ("outage", "Διακοπή λειτουργίας", "warning",
     r"(?i)\b(outage|downtime|network (?:stall|halt)(?:s|ed)?)\b"),
    ("vulnerability", "Ευπάθεια ασφαλείας", "warning",
     r"(?i)\b(vulnerabilit(?:y|ies)|critical bug|security flaw)\b"),
    ("unlock", "Ξεκλείδωμα νομισμάτων", "warning", r"(?i)\b(token unlocks?|vesting cliff)\b"),
)
_RISK = [(code, re.compile(rx)) for code, _label, _sev, rx in RISK_RULES]
RISK_LABEL = {code: label for code, label, _, _ in RISK_RULES}
RISK_SEVERITY = {code: sev for code, _, sev, _ in RISK_RULES}

# Names/tickers that are ordinary English words: never used for tagging.
AMBIGUOUS = {
    "THE", "FOR", "ONE", "CAN", "NOW", "ALL", "NEW", "TOP", "GAS", "SUN", "KEY", "MAX", "PEOPLE", "HIGH",
    "ICP", "OM", "IT", "ME", "AI", "ID", "OP", "S", "T", "GT", "BIG", "JUST", "TRUMP", "NEAR", "BEAM",
    "FLOW", "CORE", "GRASS", "MOVE", "SAFE", "SKY", "ZERO", "AERO", "HOME", "LINK", "HYPE", "SONIC",
}


def risk_flags(text: str) -> list[str]:
    return [code for code, rx in _RISK if rx.search(text)]


@dataclass(frozen=True)
class CoinAlias:
    symbol: str
    name: str


def coin_aliases(db: Session, limit: int = 150) -> list[CoinAlias]:
    """Top coins of the latest research cycle (what the owner can see in the app)."""
    cycle_id = db.scalar(
        select(ResearchCycle.id).where(ResearchCycle.status.in_(("completed", "partial")))
        .order_by(ResearchCycle.id.desc()).limit(1)
    )
    if cycle_id is None:
        return []
    rows = db.execute(
        select(AssetAssessment.symbol, AssetAssessment.name)
        .where(AssetAssessment.cycle_id == cycle_id)
        .order_by(AssetAssessment.rank.is_(None), AssetAssessment.rank)
        .limit(limit)
    ).all()
    return [CoinAlias(s, n) for s, n in rows]


def tag_symbols(text: str, aliases: Sequence[CoinAlias]) -> list[str]:
    found: list[str] = []
    for a in aliases:
        if a.symbol in found:
            continue
        ticker = re.escape(a.symbol)
        by_ticker = (
            len(a.symbol) >= 3 and a.symbol not in AMBIGUOUS
            and re.search(rf"(?<![A-Za-z0-9]){ticker}(?![A-Za-z0-9])", text)
        )
        name = a.name.strip()
        by_name = (
            len(name) >= 4 and name.upper() not in AMBIGUOUS
            and re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE)
        )
        if by_ticker or by_name:
            found.append(a.symbol)
        if len(found) >= 6:
            break
    return found


FeedsFactory = Callable[[], list[RssFeed]]


def default_feeds() -> list[RssFeed]:
    return [RssFeed(f, on_status=record_status) for f in FEEDS]


_state_lock = threading.Lock()
_feed_state: dict[str, dict[str, object]] = {}
_last_attempt = 0.0


def reset_state() -> None:
    global _last_attempt
    with _state_lock:
        _feed_state.clear()
    _last_attempt = 0.0


def feed_state() -> dict[str, dict[str, object]]:
    with _state_lock:
        return {k: dict(v) for k, v in _feed_state.items()}


_refresh_lock = threading.Lock()


def refresh(db: Session, feeds_factory: FeedsFactory = default_feeds) -> int:
    """Fetch all feeds; store new headlines. Returns how many were new.

    Only one refresh runs at a time (post-cycle enrichment, page loads and the refresh button
    can overlap); a second caller returns at once and reads what is already stored."""
    if not _refresh_lock.acquire(blocking=False):
        return 0
    try:
        return _refresh(db, feeds_factory)
    finally:
        _refresh_lock.release()


def _refresh(db: Session, feeds_factory: FeedsFactory) -> int:
    global _last_attempt
    _last_attempt = time.monotonic()
    aliases = coin_aliases(db)
    feeds = feeds_factory()
    headlines: list[Headline] = []
    try:
        for feed in feeds:
            try:
                got = feed.headlines()
            except Exception as e:  # noqa: BLE001 - one bad feed never stops the others
                known_error = isinstance(e, ProviderError)
                if not known_error:
                    log.warning("Feed %s failed", feed.feed.key, exc_info=True)
                error = str(e)[:200] if known_error else f"Απρόβλεπτο σφάλμα ({type(e).__name__})"
                with _state_lock:
                    _feed_state[feed.feed.key] = {"ok": False, "error": error, "at": utcnow()}
                continue
            with _state_lock:
                _feed_state[feed.feed.key] = {"ok": True, "error": None, "at": utcnow()}
            headlines += got
    finally:
        for feed in feeds:
            feed.close()

    known = set(db.scalars(select(NewsItem.url).where(NewsItem.url.in_([h.url for h in headlines]))).all())
    now = utcnow()
    new = 0
    for h in headlines:
        if h.url in known:
            continue
        known.add(h.url)
        text = f"{h.title}. {h.summary or ''}"
        db.add(
            NewsItem(
                source=h.source,
                url=h.url,
                title=h.title,
                summary=h.summary,
                published_at=min(h.published_at, now) if h.published_at else None,
                fetched_at=now,
                symbols=tag_symbols(text, aliases),
                flags=risk_flags(text),
            )
        )
        new += 1
    db.execute(delete(NewsItem).where(NewsItem.fetched_at < now - KEEP_FOR))
    try:
        db.commit()
    except IntegrityError:  # stored meanwhile by another process: nothing is lost
        db.rollback()
        return 0
    return new


def last_fetch(db: Session):  # type: ignore[no-untyped-def]
    return db.scalar(select(func.max(NewsItem.fetched_at)))


def refresh_if_stale(db: Session, feeds_factory: FeedsFactory = default_feeds) -> None:
    last = last_fetch(db)
    recently_tried = time.monotonic() - _last_attempt < REFRESH_EVERY.total_seconds() and _last_attempt > 0
    if (last is None or utcnow() - last > REFRESH_EVERY) and not recently_tried:
        refresh(db, feeds_factory)


def recent_risk(db: Session, symbol: str) -> list[tuple[str, NewsItem]]:
    """Risk-flagged headlines about `symbol` in the last 72 hours."""
    since = utcnow() - RISK_WINDOW
    rows = db.scalars(
        select(NewsItem).where(NewsItem.fetched_at >= since).order_by(NewsItem.id.desc()).limit(500)
    ).all()
    out = []
    for n in rows:
        if symbol in (n.symbols or []) and n.flags and (n.published_at is None or n.published_at >= since):
            out += [(f, n) for f in n.flags]
    return out
