# ruff: noqa: E501
"""Days with a scheduled announcement that moves the market: interest rates, inflation, options expiry.

The dates were read from the announcers' own published calendars on 2026-12-24 and are part of the
app: nothing is fetched. A calendar can change (the Fed moved its last meeting of 2027), so every date
is told as planned. They warn; they never enter the rule, a score or a limit.

What is claimed about the Fed was measured (docs/SIGNAL_STUDY.md, "Fed days"). Nothing is claimed about the rest.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from app.core.db import utcnow
from app.core.timeutil import athens_local, athens_to_utc

READ_ON = date(2026, 12, 24)
LAST_DAY = date(2027, 12, 31)  # up to here the lists below are whole

FED = ("2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17")  # October 2027: no decision
CPI = ("2027-01-13", "2027-02-11", "2027-03-10", "2027-04-13", "2027-05-12", "2027-06-10", "2027-07-14", "2027-08-11", "2027-09-14", "2027-10-14", "2027-11-10", "2027-12-10")
ECB = ("2027-02-04", "2027-03-18", "2027-04-29", "2027-06-10", "2027-07-22", "2027-09-09", "2027-10-28", "2027-12-16")

# Bitcoin, dollars, hourly prices: the four hours after each of the 32 decisions of 2023–2026, next to 176 other Wednesdays.
FED_MEASURED = {"decisions": 32, "wider": 31, "up": 16, "range_pct": 3.0, "usual_pct": 1.3}

KINDS: dict[str, dict[str, str]] = {
    "fed": {"title": "Η Fed ανακοινώνει επιτόκια", "where": "ΗΠΑ", "source": "Federal Reserve", "link": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
            "text": "Στις 31 από τις 32 αποφάσεις της από το 2023 το Bitcoin κουνήθηκε στις επόμενες 4 ώρες πιο πολύ από μια συνηθισμένη Τετάρτη (3,0% αντί 1,3%). Πάνω και κάτω από 16 φορές: δείχνει ένταση, όχι κατεύθυνση."},
    "cpi": {"title": "Πληθωρισμός στις ΗΠΑ", "where": "ΗΠΑ", "source": "Bureau of Labor Statistics", "link": "https://www.bls.gov/schedule/news_release/cpi.htm",
            "text": "Από αυτόν κρίνονται τα επόμενα επιτόκια. Δεν έχω μετρήσει πόσο κουνάει το Bitcoin."},
    "ecb": {"title": "Η ΕΚΤ ανακοινώνει επιτόκια", "where": "Ευρώπη", "source": "Ευρωπαϊκή Κεντρική Τράπεζα", "link": "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html",
            "text": "Αφορά περισσότερο το ευρώ, άρα και την τιμή που βλέπεις σε ευρώ. Δεν έχω μετρήσει πόσο κουνάει το Bitcoin."},
    "options": {"title": "Λήγουν τα τριμηνιαία options του Bitcoin", "where": "Deribit", "source": "Deribit", "link": "https://support.deribit.com/hc/en-us/articles/31424939096093-Inverse-Options",
                "text": "Μεγάλα στοιχήματα κλείνουν την ίδια ώρα. Δεν έχω μετρήσει πόσο κουνάει το Bitcoin."},
}  # fmt: skip


@dataclass(frozen=True)
class Event:
    kind: str
    at: datetime  # UTC


def _new_york(day: date, clock: time) -> datetime:
    """UTC instant of a New York wall time. Summer time: second Sunday of March to first Sunday of November."""
    def sunday(month: int, nth: int) -> date:
        first = date(day.year, month, 1)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))

    behind = 4 if sunday(3, 2) <= day < sunday(11, 1) else 5
    return datetime.combine(day, clock, UTC) + timedelta(hours=behind)


def _quarter_ends(year: int) -> list[Event]:
    """Deribit: the last Friday of March, June, September and December, 08:00 UTC."""
    out = []
    for month in (3, 6, 9, 12):
        last = (date(year, month, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        out.append(Event("options", datetime.combine(last - timedelta(days=(last.weekday() - 4) % 7), time(8), UTC)))
    return out


def scheduled(year: int) -> list[Event]:
    """Every known event of a year. Tests replace it."""
    listed = [Event("fed", _new_york(date.fromisoformat(d), time(14))) for d in FED]
    listed += [Event("cpi", _new_york(date.fromisoformat(d), time(8, 30))) for d in CPI]
    listed += [Event("ecb", athens_to_utc(datetime.combine(date.fromisoformat(d), time(15, 15)))) for d in ECB]  # 14:15 in Frankfurt
    return [e for e in listed if e.at.year == year] + _quarter_ends(year)


def upcoming(now: datetime | None = None, days: int = 30, kinds: tuple[str, ...] = ()) -> list[Event]:
    now = now or utcnow()
    until = now + timedelta(days=days)
    found = [e for y in range(now.year, until.year + 1) for e in scheduled(y)]
    return sorted((e for e in found if now <= e.at <= until and (not kinds or e.kind in kinds)), key=lambda e: e.at)


def whole(now: datetime | None = None, days: int = 30) -> bool:
    """Do the lists reach that far? Past their end, «nothing planned» would be a guess."""
    return (now or utcnow()).date() + timedelta(days=days) <= LAST_DAY


DAYS_EL = ("Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή")


def day_word(at: datetime, now: datetime) -> str:
    """«σήμερα», «αύριο» or «Τετάρτη 27/01», by the clock of Athens."""
    there, here = athens_local(at), athens_local(now)
    away = (there.date() - here.date()).days
    return "σήμερα" if away == 0 else "αύριο" if away == 1 else f"{DAYS_EL[there.weekday()]} {there:%d/%m}{'' if away <= 180 else f'/{there.year}'}"


NEAR = timedelta(hours=24)


def warning(now: datetime | None = None) -> str | None:
    """For whoever is about to buy: the big announcement of the next 24 hours, if there is one."""
    now = now or utcnow()
    near = [e for e in upcoming(now, 1) if e.at - now <= NEAR and e.kind in ("fed", "cpi")]
    if not near:
        return None
    what = " και ".join(said(e, now) for e in near)
    return f"{what}. Εκείνες τις ώρες η τιμή μπορεί να κουνηθεί απότομα προς τα πάνω ή προς τα κάτω." if near[0].kind == "fed" else f"{what}. Είναι ανακοίνωση που κοιτάζει όλη η αγορά."


def said(e: Event, now: datetime) -> str:
    return f"{KINDS[e.kind]['title']}: {day_word(e.at, now)} στις {athens_local(e.at):%H:%M}"


def out(e: Event, now: datetime) -> dict[str, Any]:
    k = KINDS[e.kind]
    return {"kind": e.kind, "at": e.at, "title": k["title"], "where": k["where"], "text": k["text"], "source": k["source"], "link": k["link"], "when": f"{day_word(e.at, now)} στις {athens_local(e.at):%H:%M}"}
