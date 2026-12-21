"""Europe/Athens calendar without tzdata (the Windows build has no zoneinfo database).

EU rule since 1996: summer time (UTC+3) from the last Sunday of March 01:00 UTC to the last
Sunday of October 01:00 UTC; otherwise UTC+2. Months (budgets, P&L) follow the Athens calendar.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def _last_sunday(year: int, month: int) -> datetime:
    d = datetime(year, month + 1, 1, tzinfo=UTC) - timedelta(days=1) if month < 12 else datetime(
        year, 12, 31, tzinfo=UTC
    )
    return d - timedelta(days=(d.weekday() + 1) % 7)


def athens_offset(dt: datetime) -> timedelta:
    dt = dt.astimezone(UTC)
    start = _last_sunday(dt.year, 3).replace(hour=1)
    end = _last_sunday(dt.year, 10).replace(hour=1)
    return timedelta(hours=3) if start <= dt < end else timedelta(hours=2)


def athens_local(dt: datetime) -> datetime:
    """Naive local Athens wall time (for calendar maths only, never stored)."""
    dt = dt.astimezone(UTC)
    return (dt + athens_offset(dt)).replace(tzinfo=None)


def month_key(dt: datetime) -> str:
    return athens_local(dt).strftime("%Y-%m")


def month_start_utc(key: str) -> datetime:
    """UTC instant when the Athens month `YYYY-MM` starts."""
    y, m = (int(x) for x in key.split("-"))
    local = datetime(y, m, 1, tzinfo=UTC)
    return local - athens_offset(local - timedelta(hours=2))


def next_month(key: str) -> str:
    y, m = (int(x) for x in key.split("-"))
    return f"{y + (m == 12)}-{(m % 12) + 1:02d}"


def athens_to_utc(local: datetime) -> datetime:
    """UTC instant of a naive Athens wall time (an ambiguous autumn hour resolves to summer time)."""
    guess = local.replace(tzinfo=UTC) - timedelta(hours=2)
    return local.replace(tzinfo=UTC) - athens_offset(guess - timedelta(hours=1))
