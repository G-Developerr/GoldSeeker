from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner_user
from app.core.db import get_db
from app.models import NewsItem, User
from app.providers.rss import FEED_LABEL, FEEDS
from app.services import news, news_trust

router = APIRouter(prefix="/api", tags=["news"])


def get_feeds() -> news.FeedsFactory:
    """Overridable in tests."""
    return news.default_feeds


def _item(n: NewsItem, trust: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": n.id,
        "trust": trust,
        "source": n.source,
        "source_label": FEED_LABEL.get(n.source, n.source),
        "title": n.title,
        "url": n.url,
        "summary": n.summary,
        "published_at": n.published_at,
        "symbols": n.symbols or [],
        "flags": [{"code": f, "label": news.RISK_LABEL.get(f, f)} for f in n.flags or []],
    }


def _response(db: Session, symbol: str | None, flagged: bool, limit: int) -> dict[str, Any]:
    q = select(NewsItem).order_by(NewsItem.published_at.desc().nulls_last(), NewsItem.id.desc())
    every = db.scalars(q.limit(1000)).all()  # also those not shown: another outlet may have the same story
    rows = list(every)
    if symbol:
        rows = [n for n in rows if symbol in (n.symbols or [])]
    if flagged:
        rows = [n for n in rows if n.flags]
    rows = rows[:limit]
    trust = news_trust.rate(rows, every)
    state = news.feed_state()
    return {
        "items": [_item(n, trust[n.id]) for n in rows],
        "refreshed_at": news.last_fetch(db),
        "sources": [
            {
                "key": f.key,
                "label": f.label,
                "ok": state.get(f.key, {}).get("ok"),
                "last_error": state.get(f.key, {}).get("error"),
            }
            for f in FEEDS
        ],
    }


@router.get("/news")
def list_news(
    symbol: str | None = Query(None, pattern=r"^[A-Z0-9._\-]{1,30}$"),
    flagged: bool = False,
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
    feeds: news.FeedsFactory = Depends(get_feeds),
) -> dict:
    news.refresh_if_stale(db, feeds)
    return _response(db, symbol, flagged, limit)


@router.post("/news/refresh")
def refresh_news(
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(owner_user),
    db: Session = Depends(get_db),
    feeds: news.FeedsFactory = Depends(get_feeds),
) -> dict:
    added = news.refresh(db, feeds)
    return {"added": added, **_response(db, None, False, limit)}
