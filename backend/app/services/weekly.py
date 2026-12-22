# ruff: noqa: E501
"""The assistant's weekly review: every Sunday evening, what the week really showed.

Built from the app's own records plus free Binance prices; nothing is sent to an AI. It is written
once per week and stored encrypted, because it names the owner's paper and real results. The
notification about it carries no amounts. Limits from the financial profile appear only as
"near" or "reached", never as numbers.

A week runs from Sunday to Sunday at the chosen hour (Europe/Athens). If the app was closed at
that time, the review is written when it opens again. What is not known is said to be unknown.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.timeutil import athens_local, athens_to_utc
from app.models import (
    BackupRun,
    Notification,
    PaperTrade,
    ResearchCycle,
    SignalLedgerEntry,
    SignalOutcome,
    SpendLedgerEntry,
    User,
    WeeklyReview,
)
from app.services import benchmark, history, journal, outcomes, paper
from app.services import portfolio as port
from app.services.app_settings import get_setting, set_setting
from app.services.daily_report import REGIME_EL, STATUS_EL

ENGINE_VERSION = "1.0.0"
HOUR_KEY = "weekly_review_hour"
DEFAULT_HOUR = 19
WEEK = timedelta(days=7)
CYCLES_PER_WEEK = 56  # one every 3 hours
WAIT_FOR_PRICES = timedelta(hours=24)  # offline: try again until then, afterwards write it without prices
HORIZONS = (7, 30)
ZERO = Decimal("0")

Lines = list[str]


# ---------------------------------------------------------------- calendar


def review_hour(db: Session) -> int:
    v = get_setting(db, HOUR_KEY, DEFAULT_HOUR)
    return v if isinstance(v, int) and 0 <= v <= 23 else DEFAULT_HOUR


def set_review_hour(db: Session, hour: int) -> None:
    if not 0 <= hour <= 23:
        raise ValueError("Η ώρα πρέπει να είναι από 0 έως 23")
    set_setting(db, HOUR_KEY, hour)
    db.flush()


def _sunday(day: date, hour: int) -> datetime:
    return athens_to_utc(datetime(day.year, day.month, day.day, hour))


def last_due(db: Session, now: datetime) -> tuple[date, datetime]:
    """The latest Sunday whose hour has passed, and that moment (UTC)."""
    local = athens_local(now)
    day = local.date() - timedelta(days=(local.weekday() + 1) % 7)
    if _sunday(day, review_hour(db)) > now:
        day -= WEEK
    return day, _sunday(day, review_hour(db))


def next_due(db: Session, now: datetime) -> datetime:
    day, _ = last_due(db, now)
    return _sunday(day + WEEK, review_hour(db))


# ---------------------------------------------------------------- text helpers


def _pct(v: float | None) -> str:
    if v is None:
        return "άγνωστο"
    r = round(v, 1) or 0.0
    return f"{r:+.1f}%".replace(".", ",") if r else "0%"


def _plain(v: float) -> str:
    return f"{round(v, 1):g}%".replace(".", ",")


def _signed(v: Decimal) -> str:
    c = port.money(v)
    return f"{'+' if c > 0 else '-' if c < 0 else ''}{eur(abs(c))}"


def _n(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


# ---------------------------------------------------------------- the parts


def _coin_week(src: paper.PriceSource, pair: str, start: datetime, end: datetime) -> float | None:
    """Change in euro between the two moments, from hourly candles."""
    a, b = history.ceil_to(start, "1h"), end

    def ends(p: str) -> tuple[float, float] | None:
        rows = [c for c in src.candles(p, "1h", a, b) if a <= c.open_time < b]
        whole = rows and rows[0].open_time - a <= timedelta(hours=3) and b - rows[-1].open_time <= timedelta(hours=4)
        return (rows[0].open, rows[-1].close) if whole else None

    coin, fx = ends(pair), ends(history.EURUSDT)
    if coin is None or fx is None or coin[0] <= 0:
        return None
    return ((coin[1] / fx[1]) / (coin[0] / fx[0]) - 1) * 100


def _trend(c: ResearchCycle | None) -> str | None:
    return ((c.market or {}).get("btc_trend") or {}).get("state") if c else None


def _regime(c: ResearchCycle | None) -> str | None:
    r = (c.market or {}).get("regime") if c else None
    return r if r in REGIME_EL and r != "unknown" else None


def _market(src: paper.PriceSource, start: datetime, end: datetime, cycles: list[ResearchCycle]) -> tuple[dict[str, Any], Lines]:
    btc, eth = (_coin_week(src, p, start, end) for p in ("BTCUSDT", "ETHUSDT"))
    lines = [f"Bitcoin {_pct(btc)}, Ethereum {_pct(eth)} σε ευρώ." if btc is not None or eth is not None
             else "Οι τιμές της εβδομάδας δεν ήταν διαθέσιμες (Binance)."]
    done = [c for c in cycles if c.status in ("completed", "partial")]
    first, last = (done[0], done[-1]) if done else (None, None)
    a, b = _regime(first), _regime(last)
    if b:
        lines.append(f"Το κλίμα της αγοράς πήγε από {REGIME_EL[a]} σε {REGIME_EL[b]}." if a and a != b else f"Κλίμα της αγοράς στο τέλος της εβδομάδας: {REGIME_EL[b]}.")
    trend = _trend(last)
    if trend == "below":
        lines.append("Το Bitcoin είναι κάτω από τον EMA200, οπότε ο κανόνας δεν βγάζει νέα σήματα. Η αναμονή είναι μέρος του σχεδίου.")
    elif trend == "above":
        lines.append("Το Bitcoin είναι πάνω από τον EMA200, οπότε ο κανόνας επιτρέπει νέα σήματα.")
    return {"btc_pct": btc, "eth_pct": eth, "btc_trend": trend, "regime": b}, lines


def _research(db: Session, start: datetime, end: datetime, cycles: list[ResearchCycle]) -> tuple[dict[str, Any], Lines]:
    failed = sum(c.status == "failed" for c in cycles)
    signals = list(db.scalars(select(SignalLedgerEntry).where(SignalLedgerEntry.created_at < end).order_by(SignalLedgerEntry.created_at)).all())
    first_time = outcomes.episode_ids(signals)
    new = [s for s in signals if s.id in first_time and s.created_at >= start]
    if not cycles:
        return {"cycles": 0, "failed": 0, "new_signals": 0}, ["Δεν έγινε καμία σάρωση αυτή την εβδομάδα, άρα δεν ξέρω αν υπήρχαν σήματα."]
    lines = [f"Έκανα {_n(len(cycles), 'σάρωση', 'σαρώσεις')}" + (f", {_n(failed, 'απέτυχε', 'απέτυχαν')}." if failed else ".")]
    if new:
        lines.append(f"{_n(len(new), 'νέο σήμα', 'νέα σήματα')}: " + ", ".join(f"{s.symbol} ({STATUS_EL.get(s.status, s.status).lower()})" for s in new[:6]) + ("…" if len(new) > 6 else "."))
    else:
        lines.append("Κανένα νέο σήμα: τίποτα δεν πέρασε όλα τα φίλτρα.")
    return {"cycles": len(cycles), "failed": failed, "new_signals": len(new)}, lines


def _results(db: Session, start: datetime, end: datetime) -> tuple[dict[str, Any], Lines]:
    """Signals whose 7 or 30 days were measured this week (first appearances only)."""
    signals = {s.id: s for s in db.scalars(select(SignalLedgerEntry)).all()}
    episodes = outcomes.episode_ids(list(signals.values()))
    rows = [o for o in db.scalars(select(SignalOutcome).where(
        SignalOutcome.horizon_days.in_(HORIZONS), SignalOutcome.window_end >= start, SignalOutcome.window_end < end,
    )).all() if o.signal_id in episodes and o.status == "done" and o.return_eur_pct is not None]
    lines: Lines = []
    data: dict[str, Any] = {}
    for h in HORIZONS:
        got = [o for o in rows if o.horizon_days == h]
        if not got:
            continue
        avg = sum(o.return_eur_pct for o in got) / len(got)
        vs = [o.return_eur_pct - o.btc_return_eur_pct for o in got if o.btc_return_eur_pct is not None]
        won = sum(o.return_eur_pct > 0 for o in got)
        data[str(h)] = {"n": len(got), "won": won, "avg_pct": avg, "vs_btc_pct": sum(vs) / len(vs) if vs else None}
        lines.append(f"Σήματα που έκλεισαν {h} ημέρες: {len(got)}, κερδοφόρα {won}, μέση απόδοση {_pct(avg)}"
                     + (f", {_pct(sum(vs) / len(vs))} σε σχέση με το Bitcoin." if vs else "."))
        best, worst = max(got, key=lambda o: o.return_eur_pct), min(got, key=lambda o: o.return_eur_pct)
        if len(got) > 1:
            lines.append(f"Καλύτερο το {signals[best.signal_id].symbol} ({_pct(best.return_eur_pct)}), χειρότερο το {signals[worst.signal_id].symbol} ({_pct(worst.return_eur_pct)}).")
    if lines and sum(d["n"] for d in data.values()) < 30:
        lines.append("Είναι λίγα για συμπεράσματα: μετράει η εικόνα πολλών εβδομάδων.")
    return data, lines or ["Κανένα σήμα δεν συμπλήρωσε 7 ή 30 ημέρες αυτή την εβδομάδα."]


Pair = tuple[dict[str, Any] | None, dict[str, Any] | None]  # a comparison at the start and at the end of the week


def _moved(cmp: Pair) -> tuple[Decimal, Decimal, Decimal] | None:
    """(gain of the owner's side, gain of the simple side, what the owner had to gain on) in the week."""
    before, after = cmp
    if after is None or not after["known"] or (before is not None and not before["known"]):
        return None

    def at(r: dict[str, Any], side: str) -> tuple[Decimal, Decimal]:
        return Decimal(r[side]["value_eur"]), Decimal(r.get("put_in_eur") or r["start_eur"])

    out = []
    for side in ("mine", "simple"):
        value, put_in = at(after, side)
        value0, put_in0 = at(before, side) if before else (ZERO, ZERO)
        base = value0 + put_in - put_in0  # money added during the week is not a gain
        out.append((value - base, base))
    return out[0][0], out[1][0], out[0][1]


def _against(r: dict[str, Any] | None) -> str | None:
    """One line about the whole period against the fixed monthly purchase."""
    if r is None:
        return None
    if not r["known"]:
        return f"Σύγκριση με σταθερή μηνιαία αγορά BTC/ETH: δεν υπολογίστηκε. {r['reason']}"
    if r["verdict"]["code"] == "idle":
        return None
    return (f"Από την αρχή: εσύ {_pct(r['mine']['return_pct'])}, η σταθερή αγορά BTC/ETH {_pct(r['simple']['return_pct'])}. {r['verdict']['text']}")


def _paper(db: Session, user: User, cmp: Pair, start: datetime, end: datetime) -> tuple[dict[str, Any] | None, Lines]:
    acc = paper.active_account(db, user)
    if acc is None or acc.created_at >= end:
        return None, ["Δεν έχεις ανοίξει εικονικό λογαριασμό."]
    rows = [t for t in paper.trades(db, acc) if t.executed_at < end]
    week = [t for t in rows if t.executed_at >= start]
    lines: Lines = []
    data: dict[str, Any] = {"trades": len(week)}
    moved = _moved(cmp)
    if moved is None:
        lines.append("Η αξία του λογαριασμού δεν υπολογίστηκε: έλειπαν τιμές ή χρεώσεις.")
    else:
        gain, other, base = moved
        data |= {"gain_eur": str(port.money(gain)), "gain_pct": float(gain / base * 100) if base > 0 else None}
        lines.append(f"Αποτέλεσμα εβδομάδας: {_signed(gain)} ({_pct(data['gain_pct'])}). Η σταθερή αγορά BTC/ETH στο ίδιο διάστημα: {_signed(other)}.")
    if week:
        lines.append(_trades_line(week))
        done = [x for x in port.replay([paper._tx(t) for t in rows]).realized if start <= x.at < end]  # noqa: SLF001
        if done:
            lines.append(f"Έκλεισαν {_n(len(done), 'πώληση', 'πωλήσεις')} με σύνολο {_signed(sum((x.pnl for x in done), ZERO))}.")
    else:
        lines.append("Καμία εικονική κίνηση.")
    if line := _against(cmp[1]):
        lines.append(line)
    return data, lines


def _trades_line(week: list[PaperTrade]) -> str:
    buys, sells = [t for t in week if t.kind == "buy"], [t for t in week if t.kind == "sell"]
    auto = [t for t in sells if t.reason != "manual"]
    parts = []
    if buys:
        parts.append(f"{_n(len(buys), 'αγορά', 'αγορές')} ({', '.join(sorted({t.symbol for t in buys}))})")
    if sells:
        parts.append(f"{_n(len(sells), 'πώληση', 'πωλήσεις')} ({', '.join(sorted({t.symbol for t in sells}))})")
    return "Κινήσεις: " + " και ".join(parts) + (f", από τις οποίες {len(auto)} αυτόματα." if auto else ".")


def _portfolio(db: Session, user: User, cmp: Pair, start: datetime, end: datetime) -> tuple[dict[str, Any] | None, Lines]:
    txs = [t for t in port.transactions(db, user) if t.executed_at < end]
    if not txs:
        return None, []
    week = [t for t in txs if t.executed_at >= start]
    lines: Lines = []
    data: dict[str, Any] = {"trades": len(week)}
    moved = _moved(cmp)
    if moved is None:
        lines.append("Η αξία του χαρτοφυλακίου δεν υπολογίστηκε: έλειπαν τιμές ή χρεώσεις.")
    else:
        gain, _, base = moved
        data |= {"gain_eur": str(port.money(gain)), "gain_pct": float(gain / base * 100) if base > 0 else None}
        lines.append(f"Αποτέλεσμα εβδομάδας: {_signed(gain)} ({_pct(data['gain_pct'])}), χωρίς να μετράνε τα χρήματα που πρόσθεσες.")
    if week:
        buys = sum((t.cash for t in week if t.kind == "buy"), ZERO)
        sells = sum((t.cash for t in week if t.kind == "sell"), ZERO)
        lines.append("Κατέγραψες " + " και ".join(p for p in (f"αγορές {eur(port.money(buys))}" if buys else "", f"πωλήσεις {eur(port.money(sells))}" if sells else "") if p) + ".")
        done = [x for x in port.replay(txs).realized if start <= x.at < end]
        if done:
            lines.append(f"Κλειδωμένο αποτέλεσμα από πωλήσεις: {_signed(sum((x.pnl for x in done), ZERO))}.")
    else:
        lines.append("Καμία νέα κίνηση.")
    if line := _against(cmp[1]):
        lines.append(line)
    return data, lines


def _journal(db: Session, user: User, start: datetime, end: datetime) -> tuple[dict[str, Any] | None, Lines]:
    """Decisions written this week, and the older ones whose review day fell in it."""
    rows = [r for r in journal.entries(db, user) if r.created_at < end]
    if not rows:
        return None, []
    new = [r for r in rows if r.created_at >= start]
    seen = [(r, journal.verdict(r.action, r.data["results"].get(str(r.horizon_days)))) for r in rows
            if start <= r.decided_at + timedelta(days=r.horizon_days) + outcomes.SETTLE < end]
    marks = [m for _, m in seen if m]
    lines: Lines = [f"Έγραψες {_n(len(new), 'νέα απόφαση', 'νέες αποφάσεις')}." if new else "Καμία νέα καταχώριση."]
    if marks:
        lines.append(f"Ήρθε η μέρα να κριθούν {_n(len(marks), 'απόφαση', 'αποφάσεις')}: "
                     f"{journal.tally(marks.count('right'), marks.count('wrong'), marks.count('even'))}.")
    return {"new": len(new), "reviewed": len(marks)}, lines


def _alerts(db: Session, user: User, start: datetime, end: datetime) -> Lines:
    rows = db.scalars(
        select(Notification).where(Notification.user_id == user.id, Notification.created_at >= start, Notification.created_at < end,
                                   Notification.severity.in_(("warning", "critical")))
        .order_by(Notification.created_at)
    ).all()
    titles = list(dict.fromkeys(n.title for n in sorted(rows, key=lambda n: n.severity != "critical")))
    return [f"{t}." if not t.endswith((".", "!", ";")) else t for t in titles[:5]] + ([f"Και άλλες {len(titles) - 5} στις Ειδοποιήσεις."] if len(titles) > 5 else [])


def _todo(db: Session, user: User, facts: dict[str, Any], start: datetime, end: datetime, since: datetime) -> list[dict[str, str]]:
    """What is worth doing next week. Reminders about the process, never "buy" or "sell"."""
    from app.services import risk  # local: risk imports a lot

    out: list[dict[str, str]] = []

    def add(text: str, link: str) -> None:
        out.append({"text": text, "link": link})

    expected = CYCLES_PER_WEEK * min(1.0, (end - max(start, since)) / WEEK)
    if facts["research"]["cycles"] < expected / 2:
        add("Λείπουν αρκετές σαρώσεις: ο υπολογιστής ήταν κλειστός ή σε αναστολή, ή το GoldSeeker είχε κλείσει εντελώς. Τότε δεν ψάχνω και δεν ελέγχω τα stop του paper trading.", "/research")
    if facts["research"]["failed"] >= 5:
        add("Πολλές σαρώσεις απέτυχαν. Δες ποια πηγή δεν απαντούσε.", "/data-sources")
    ov = risk.overview(db, user)
    if not ov["has_profile"]:
        add("Συμπλήρωσε και έγκρινε το Οικονομικό Προφίλ, για να υπολογίζονται τα όριά σου.", "/finance")
    for c in ov["checks"]:
        if c["state"] == "blocked" and c["code"] != "monthly_budget":
            add(f"Έφτασες το όριο «{c['label']}». Καμία νέα αγορά μέχρι να αλλάξει.", "/risk")
        elif c["state"] == "warn" and c["code"] != "monthly_budget":
            add(f"Είσαι κοντά στο όριο «{c['label']}».", "/risk")
    acc = paper.active_account(db, user)
    if acc is None:
        add("Άνοιξε εικονικό λογαριασμό: οι πρώτοι μήνες του πλάνου είναι μόνο εκεί.", "/paper")
    else:
        stops = (acc.data or {}).get("stops") or {}
        held = [p.symbol for p in port.replay([paper._tx(t) for t in paper.trades(db, acc)]).positions.values() if p.quantity > 0]  # noqa: SLF001
        bare = sorted(s for s in held if not (stops.get(s) or {}).get("stop_eur"))
        if bare:
            add(f"Βάλε stop στις εικονικές θέσεις χωρίς stop: {', '.join(bare)}.", "/paper")
        if not held and facts["market"]["btc_trend"] == "above" and facts["research"]["new_signals"]:
            add("Υπήρξαν νέα σήματα και δεν έχεις εικονική θέση: δοκίμασε ένα στο Paper Trading, με stop.", "/opportunities")
    if silent := [x for x in journal.pending(db, user, end) if x["decided_at"] < end]:
        add(f"Γράψε στο ημερολόγιο γιατί έκανες {_n(len(silent), 'κίνηση', 'κινήσεις')} ({', '.join(sorted({x['symbol'] for x in silent}))}). Μετράει μόνο αν γραφτεί μέσα σε 48 ώρες.", "/journal")
    last = db.scalars(select(BackupRun).where(BackupRun.kind == "backup", BackupRun.status == "ok").order_by(BackupRun.started_at.desc()).limit(1)).first()
    if last is None or end - last.started_at > WEEK:
        add("Δεν υπάρχει πρόσφατο backup. Κάνε ένα και κράτα αντίγραφο έξω από τον υπολογιστή.", "/security#backups")
    return out


# ---------------------------------------------------------------- the review


def compose(db: Session, user: User, src: paper.PriceSource, start: datetime, end: datetime) -> dict[str, Any]:
    """The review of [start, end). Reads only; stores nothing."""
    cycles = list(db.scalars(select(ResearchCycle).where(ResearchCycle.started_at >= start, ResearchCycle.started_at < end)
                             .order_by(ResearchCycle.started_at)).all())
    facts: dict[str, Any] = {}
    sections: list[dict[str, Any]] = []

    def section(key: str, title: str, link: str, got: tuple[Any, Lines]) -> None:
        facts[key], lines = got
        if lines:
            sections.append({"key": key, "title": title, "link": link, "lines": lines})

    acc = paper.active_account(db, user)
    p_cmp = (benchmark.paper_comparison(db, user, src, start, exact=True) if acc and acc.created_at < start else None,
             benchmark.paper_comparison(db, user, src, end, exact=True) if acc and acc.created_at < end else None)
    r_cmp = (benchmark.portfolio_comparison(db, user, src, start, exact=True), benchmark.portfolio_comparison(db, user, src, end, exact=True))
    section("market", "Η αγορά", "/market", _market(src, start, end, cycles))
    section("research", "Η έρευνα", "/research", _research(db, start, end, cycles))
    section("results", "Πώς πήγαν τα παλιότερα σήματα", "/learning", _results(db, start, end))
    section("paper", "Paper trading", "/paper", _paper(db, user, p_cmp, start, end))
    section("portfolio", "Το χαρτοφυλάκιό σου", "/portfolio", _portfolio(db, user, r_cmp, start, end))
    section("journal", "Οι αποφάσεις σου", "/journal", _journal(db, user, start, end))
    section("alerts", "Τι χτύπησε καμπανάκι", "/notifications", (None, _alerts(db, user, start, end)))
    spent = sum((e.amount_eur for e in db.scalars(select(SpendLedgerEntry).where(SpendLedgerEntry.created_at >= start, SpendLedgerEntry.created_at < end)).all()), ZERO)
    section("spend", "Κανόνας #1", "/rule-1", (str(spent), ["Δεν ξοδεύτηκε τίποτα." if spent == 0 else f"Ξοδεύτηκαν {eur(port.cost_up(spent))}, με δική σου έγκριση."]))
    return {
        "start": start.isoformat(), "end": end.isoformat(), "headline": _headline(facts), "facts": facts,
        "sections": sections, "todo": _todo(db, user, facts, start, end, user.created_at),
    }


def _headline(facts: dict[str, Any]) -> str:
    """One sentence with the week's essence; percentages only."""
    btc, p, r = facts["market"]["btc_pct"], facts.get("paper"), facts.get("portfolio")
    parts = [f"Bitcoin {_pct(btc)}" if btc is not None else "Άγνωστη κίνηση του Bitcoin", _n(facts["research"]["new_signals"], "νέο σήμα", "νέα σήματα") if facts["research"]["cycles"] else "καμία σάρωση"]
    if p and p.get("gain_pct") is not None:
        parts.append(f"paper trading {_pct(p['gain_pct'])}")
    if r and r.get("gain_pct") is not None:
        parts.append(f"χαρτοφυλάκιο {_pct(r['gain_pct'])}")
    return " · ".join(parts)


def get(db: Session, user: User, week_end: date) -> WeeklyReview | None:
    return db.scalar(select(WeeklyReview).where(WeeklyReview.user_id == user.id, WeeklyReview.week_end == week_end))


def latest(db: Session, user: User) -> WeeklyReview | None:
    return db.scalars(select(WeeklyReview).where(WeeklyReview.user_id == user.id).order_by(WeeklyReview.week_end.desc()).limit(1)).first()


def weeks(db: Session, user: User, limit: int = 104) -> list[date]:
    return list(db.scalars(select(WeeklyReview.week_end).where(WeeklyReview.user_id == user.id).order_by(WeeklyReview.week_end.desc()).limit(limit)).all())


def write(db: Session, user: User, src: paper.PriceSource, week_end: date, end: datetime, now: datetime) -> WeeklyReview:
    """Commits. Returns the existing one when that week is already written."""
    existing = get(db, user, week_end)
    if existing is not None:
        return existing
    r = WeeklyReview(user_id=user.id, week_end=week_end, created_at=now, data=compose(db, user, src, end - WEEK, end), engine_version=ENGINE_VERSION)
    db.add(r)
    try:
        db.commit()
    except IntegrityError:  # written at the same moment elsewhere
        db.rollback()
        return get(db, user, week_end)  # type: ignore[return-value]
    return r


def run(db: Session, users: list[User], factory: paper.PriceFactory, now: datetime) -> list[tuple[User, WeeklyReview]]:
    """Scheduler hook: writes the last due week for owners who do not have it. Returns the new ones."""
    day, end = last_due(db, now)
    missing = [u for u in users if u.created_at < end and get(db, u, day) is None]
    if not missing:
        return []
    src, close = factory()
    try:
        if src.price("BTCUSDT") is None and now - end < WAIT_FOR_PRICES:
            return []  # no connection yet: better a little later than without numbers
        return [(u, write(db, u, src, day, end, now)) for u in missing]
    finally:
        close()


def preview(db: Session, user: User, factory: Callable[[], tuple[paper.PriceSource, Callable[[], None]]], now: datetime | None = None) -> dict[str, Any]:
    """The last seven days until now, not stored."""
    now = now or utcnow()
    src, close = factory()
    try:
        return compose(db, user, src, now - WEEK, now)
    finally:
        close()


def out(r: WeeklyReview) -> dict[str, Any]:
    return {"id": r.id, "week_end": r.week_end, "created_at": r.created_at, **r.data}
