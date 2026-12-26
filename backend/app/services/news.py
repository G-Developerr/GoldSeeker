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
from datetime import datetime, timedelta
from functools import lru_cache

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetAssessment, NewsItem, ResearchCycle
from app.providers.base import ProviderError, time_of_reading
from app.providers.registry import record_status
from app.providers.rss import FEEDS, Headline, RssFeed

log = logging.getLogger("goldseeker.news")

REFRESH_EVERY = timedelta(minutes=30)
KEEP_FOR = timedelta(days=90)
RISK_WINDOW = timedelta(hours=72)

# (code, Greek label, severity, pattern). Patterns are case-insensitive except agency acronyms.
RISK_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("hack", "Hack / κλοπή", "critical",
     r"(?i)\b(hack(?:ed|s)?|exploit(?:ed|s)?|drain(?:ed|s)?|stole|stolen|theft|heist|attacker"
     r"|security breach|(?:bridge|protocol|exchange|wallets?|contract) breach(?:ed)?)\b"),
    # Never matched by itself: `risk_flags` puts it in the place of "hack" when the story is about its end.
    ("hack_after", "Συνέχεια παλιάς κλοπής", "warning", r"(?!)"),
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
    "CASH", "RAIN", "VISION", "STABLE", "SOON", "GATE", "LIGHTER", "FLUID", "PEARL", "SHUFFLE", "KITE",
    "MIDNIGHT", "STORY", "SIGN", "HUMANITY", "WORLD", "SPACE", "BLAST", "PORTAL", "PUMP",
}
# Names that are also common words: they count only as written, «Optimism», never «optimism».
AS_WRITTEN = {
    "OPTIMISM", "AVALANCHE", "STELLAR", "COMPOUND", "STACKS", "MANTLE", "RENDER", "PLASMA", "FLARE",
    "BEDROCK", "BACKPACK", "QUANT", "DERIVE", "CANTON", "OLYMPUS", "JUPITER", "MAPLE", "GNOSIS", "SENTIENT",
}


ABOUT_CRYPTO = re.compile(
    r"(?i)\b(crypto\w*|bitcoin|btc|ether(?:eum)?|eth|solana|blockchains?|on-?chain|tokens?|defi|web3|dex|"
    r"nfts?|stablecoins?|coins?|coinbase|binance|kraken|bybit|okx|wallets?|bridges?|protocols?|"
    r"exchanges?|validators?|staking|smart contracts?)\b"
)


# The money came back or the withdrawals opened again: news about a theft that is already known. It has to be
# done, in plain words, with nothing beside it that could be a new loss: in doubt it stays a theft.
_NEAR = r"\b(?:[^.]|\.\d){0,30}\b"  # a few words further, same sentence ("$3.8M" does not end one)
_ENDED = re.compile(
    rf"(?i)\b(?:recover(?:s|ed)?|return(?:s|ed)){_NEAR}(?:stolen|hacked|exploited)\b"
    rf"|\b(?:refunded|reimbursed){_NEAR}(?:users|victims|customers)\b"
    r"|\bwithdrawals (?:have |are |were )?(?:resume[sd]?|reopen(?:s|ed)?|restored)\b"
    rf"|\b(?:resume[sd]|reopen(?:s|ed)|restore[sd]){_NEAR}withdrawals\b"
)
_NOT_YET = re.compile(
    r"(?i)\b(?:to|will|would|could|may|might|if|cannot|not|never|fail(?:s|ed)?|unable|try|tries|trying|vow\w*|pledge\w*"
    r"|promis\w*|plan(?:s|ned|ning)?|work(?:s|ing)?|race[sd]?|racing|offer\w*|bount\w*|refus\w*|seek\w*|hope[sd]?|urge\w*"
    r"|demand\w*|ask(?:s|ed|ing)?|aim(?:s|ed|ing)?) (?:\w+ ){0,2}?"
    r"(?:recover|return|refund|reimburse|resume|reopen|restore|users|victims|customers)"
)
_FRESH = re.compile(
    r"(?i)\b(?:hacked|exploited|drained|stolen|breached) (?:for|of|in|from|by)\b"
    r"|\b(?:stole|suffer(?:s|ed)?|hit by|confirm(?:s|ed)?|tops|missing|los(?:es|t|ing)|drains?|again)\b"
    r"|\$[\d.,]+ ?\w* (?:\w+ )?(?:hack|exploit|theft|heist|stolen)\b(?! crypto| funds| assets| tokens)"
)


def risk_flags(text: str) -> list[str]:
    found = [code for code, rx in _RISK if rx.search(text)]
    if "hack" in found and _ENDED.search(text) and not (_FRESH.search(text) or _NOT_YET.search(text)):
        found[found.index("hack")] = "hack_after"
    return found


def story_flags(title: str, summary: str | None, symbols: Sequence[str]) -> list[str]:
    """Risks of a headline. A crypto site also writes about hacked hospitals: that counts only when a
    coin is named or the title is about crypto."""
    if not symbols and not ABOUT_CRYPTO.search(title):
        return []
    return risk_flags(f"{title}. {summary or ''}")


def flags_of(n: NewsItem) -> list[str]:
    """Headlines stored by an earlier version may carry a risk that has nothing to do with crypto."""
    kept = {*(n.flags or []), *(["hack_after"] if "hack" in (n.flags or []) else [])}
    return [x for x in story_flags(n.title, n.summary, n.symbols or []) if x in kept]


@dataclass(frozen=True)
class CoinAlias:
    symbol: str
    name: str


def coin_aliases(db: Session, limit: int = 300) -> list[CoinAlias]:
    """Every coin of the latest research cycle (it looks at the top 250)."""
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


def _by_ticker(symbol: str) -> bool:
    return len(symbol) >= 3 and symbol not in AMBIGUOUS


def _plain(name: str) -> str:
    return re.sub(r"[\u200b-\u200f\ufeff]", "", name).strip()  # some names carry invisible characters


def _by_name(name: str) -> bool:
    return len(_plain(name)) >= 4 and _plain(name).upper() not in AMBIGUOUS


def recognisable(a: CoinAlias) -> bool:
    """False for a coin such as Flow (FLOW), which a headline can mention without us being sure:
    finding nothing about it does not mean that nothing was written."""
    return _by_ticker(a.symbol) or _by_name(a.name)


@lru_cache(maxsize=2000)
def _patterns(symbol: str, name: str) -> tuple[re.Pattern[str], ...]:
    ticker = re.escape(symbol)
    found = [re.compile(rf"\({ticker}\)|\${ticker}(?![A-Za-z0-9])")]  # "Flow (FLOW)", "$FLOW": no doubt
    if _by_ticker(symbol):
        found.append(re.compile(rf"(?<![A-Za-z0-9]){ticker}(?![A-Za-z0-9])"))
    if _by_name(name):
        exact = _plain(name).upper() in AS_WRITTEN
        found.append(re.compile(rf"\b{re.escape(_plain(name))}\b", 0 if exact else re.IGNORECASE))
    return tuple(found)


def tag_symbols(text: str, aliases: Sequence[CoinAlias]) -> list[str]:
    found: list[str] = []
    for a in aliases:
        if a.symbol not in found and any(p.search(text) for p in _patterns(a.symbol, a.name)):
            found.append(a.symbol)
        if len(found) >= 6:
            break
    return found


def about_coin(n: NewsItem, a: CoinAlias) -> list[str]:
    """The risks that the title itself puts next to this coin. A coin that is only mentioned somewhere in
    the story ("a bridge to Ethereum was robbed") is not the one with the problem."""
    return risk_flags(n.title) if any(p.search(n.title) for p in _patterns(a.symbol, a.name)) else []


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
    headlines: list[tuple[Headline, Callable[[datetime], datetime]]] = []
    try:
        for feed in feeds:
            try:
                with time_of_reading() as read_at:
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
                _feed_state[feed.feed.key] = {"ok": True, "error": None, "at": read_at(utcnow())}
            headlines += [(h, read_at) for h in got]
    finally:
        for feed in feeds:
            feed.close()

    known = set(db.scalars(select(NewsItem.url).where(NewsItem.url.in_([h.url for h, _ in headlines]))).all())
    now = utcnow()
    if aliases:  # what was stored before a coin was known (the first scan, a newcomer) gets its tags now
        for n in db.scalars(select(NewsItem).where(NewsItem.fetched_at >= now - RISK_WINDOW)):
            tags = tag_symbols(f"{n.title}. {n.summary or ''}", aliases)
            missing = [s for s in tags if s not in (n.symbols or [])]
            if missing:
                n.symbols = [*(n.symbols or []), *missing]
                n.flags = n.flags or story_flags(n.title, n.summary, n.symbols)
    new = 0
    for h, read_at in headlines:
        if h.url in known:
            continue
        known.add(h.url)
        symbols = tag_symbols(f"{h.title}. {h.summary or ''}", aliases)
        db.add(
            NewsItem(
                source=h.source,
                url=h.url,
                title=h.title,
                summary=h.summary,
                published_at=min(h.published_at, now) if h.published_at else None,
                fetched_at=read_at(now),
                symbols=symbols,
                flags=story_flags(h.title, h.summary, symbols),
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


def recent_risk(db: Session, symbol: str, name: str | None = None) -> list[tuple[str, NewsItem]]:
    """Risk-flagged headlines about `symbol` in the last 72 hours. With its `name` the text itself is
    read too: a headline fetched before the coin was known has no tag for it yet."""
    since = utcnow() - RISK_WINDOW
    rows = db.scalars(
        select(NewsItem).where(NewsItem.fetched_at >= since).order_by(NewsItem.id.desc()).limit(500)
    ).all()
    alias = [CoinAlias(symbol, name)] if name else []
    out = []
    for n in rows:
        if not n.flags or (n.published_at is not None and n.published_at < since):
            continue
        if symbol in (n.symbols or []) or tag_symbols(f"{n.title}. {n.summary or ''}", alias):
            out += [(f, n) for f in n.flags]
    return out
