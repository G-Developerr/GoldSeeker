"""Correlation of daily returns between assets (for the correlated-exposure limit).

Most crypto moves with BTC: two "different" coins can be the same bet. Correlation comes from
the cached daily closes of the last research cycle, aligned by date. Fewer than MIN_OVERLAP
common days = unknown, and unknown is treated as correlated by the sizing rules (safe side).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AssetPriceHistory

MIN_OVERLAP = 60
HIGH_CORRELATION = 0.8


def _returns_by_day(last_day: date, closes: list[float]) -> dict[date, float]:
    out: dict[date, float] = {}
    n = len(closes)
    for i in range(1, n):
        a, b = closes[i - 1], closes[i]
        if a > 0 and b > 0:
            out[last_day - timedelta(days=n - 1 - i)] = math.log(b / a)
    return out


def pearson(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 2:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def histories(db: Session, ids: list[str]) -> dict[str, dict[date, float]]:
    if not ids:
        return {}
    rows = db.scalars(select(AssetPriceHistory).where(AssetPriceHistory.coingecko_id.in_(ids))).all()
    return {r.coingecko_id: _returns_by_day(r.last_day, list(r.closes or [])) for r in rows}


def correlation(a: dict[date, float] | None, b: dict[date, float] | None) -> float | None:
    if not a or not b:
        return None
    days = sorted(set(a) & set(b))
    if len(days) < MIN_OVERLAP:
        return None
    r = pearson([a[d] for d in days], [b[d] for d in days])
    return None if r is None else round(r, 3)
