# ruff: noqa: E501
"""The first screen: what needs the owner today, how the plan goes, and their coins at a glance.

Built only from the app's own records: nothing is fetched and nothing is stored, so it opens at once.
Goals and the streak reward the process (practice, writing down why, safety), never how often or how
much someone trades. Amounts here are for the owner's screen only; the assistant answers from the
same facts on this computer and never sends them to an AI.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.device import on_phone
from app.core.timeutil import athens_local
from app.models import (
    AssetAssessment,
    AssetSparkline,
    AuditLog,
    BackupRun,
    NewsItem,
    PaperAccount,
    PaperSnapshot,
    PaperTrade,
    PortfolioSnapshot,
    PortfolioTransaction,
    ResearchCycle,
    User,
)
from app.services import journal, news, paper, risk, watchlist
from app.services import portfolio as port
from app.services.finance_engine import compute_summary
from app.services.profile import get_active_profile

WEEK = timedelta(days=7)
PRACTICE_DAYS = 60  # the first two months of the plan are paper trading only
DECISIONS = (journal.MIN_N, 20, 50, 100)
MAX_COINS = 14
RANKING = 6
LESSON_FOR = timedelta(days=14)
MARKET_COINS = ("bitcoin", "ethereum")

Step = dict[str, str]


def step(text: str, link: str, cta: str, level: str = "todo") -> Step:
    """level: urgent (a limit or an alert), todo, info (worth a look, nothing to do)."""
    return {"text": text, "link": link, "cta": cta, "level": level}


def _n(n: int, one: str, many: str) -> str:
    return f"1 {one}" if n == 1 else f"{n} {many}"


# ---------------------------------------------------------------- what to do


def paper_held(db: Session, user: User) -> tuple[PaperAccount | None, list[port.Position]]:
    acc = paper.active_account(db, user)
    if acc is None:
        return None, []
    rp = port.replay([paper._tx(t) for t in paper.trades(db, acc)])  # noqa: SLF001
    return acc, [p for p in rp.positions.values() if p.quantity > 0]


def last_backup(db: Session) -> BackupRun | None:
    return db.scalars(select(BackupRun).where(BackupRun.kind == "backup", BackupRun.status == "ok")
                      .order_by(BackupRun.started_at.desc()).limit(1)).first()


def typed_exposure(c: dict[str, Any]) -> Step:
    """No holding is recorded, so the profile itself fills this limit. «Έφτασες το όριο» on an empty portfolio
    says neither why nor what to do. The limit holds as before."""
    used, limit = (f"{c[k]:g}%".replace(".", ",") for k in ("used", "limit"))
    text = (f"Το Οικονομικό Προφίλ γράφει ότι έχεις ήδη κρυπτό: {used} των χρημάτων σου, με όριο {limit}. "
            "Το Χαρτοφυλάκιο είναι άδειο. Δες αν τα ποσά στο «Περιουσία σήμερα» είναι σωστά.")
    return step(text, "/finance", "Δες το προφίλ")


def standing(db: Session, user: User, at: datetime) -> list[Step]:
    """What stays open until the owner does it. Also used by the weekly review. Never "buy" or "sell"."""
    out: list[Step] = []
    ov = risk.overview(db, user)
    if not ov["has_profile"]:
        out.append(step("Συμπλήρωσε και έγκρινε το Οικονομικό Προφίλ, για να υπολογίζονται τα όριά σου.", "/finance", "Συμπλήρωση"))
    for c in ov["checks"]:
        if c["code"] == "exposure" and c["state"] in ("blocked", "warn") and not ov["open_positions"]:
            out.append(typed_exposure(c))
        elif c["state"] == "blocked" and c["code"] != "monthly_budget":
            out.append(step(f"Έφτασες το όριο «{c['label']}». Καμία νέα αγορά μέχρι να αλλάξει.", "/risk", "Δες το όριο", "urgent"))
        elif c["state"] == "warn" and c["code"] != "monthly_budget":
            out.append(step(f"Είσαι κοντά στο όριο «{c['label']}».", "/risk", "Δες το όριο", "urgent"))
    acc, held = paper_held(db, user)
    if acc is None:
        out.append(step("Άνοιξε εικονικό λογαριασμό: οι πρώτοι μήνες του πλάνου είναι μόνο εκεί.", "/paper", "Άνοιγμα"))
    else:
        stops = (acc.data or {}).get("stops") or {}
        bare = sorted(p.symbol for p in held if not (stops.get(p.symbol) or {}).get("stop_eur"))
        if bare:
            out.append(step(f"Βάλε stop στις εικονικές θέσεις χωρίς stop: {', '.join(bare)}.", "/paper", "Βάλε stop"))
    if silent := [x for x in journal.pending(db, user, at) if x["decided_at"] < at]:
        coins = ", ".join(sorted({x["symbol"] for x in silent}))
        counts = any(x["counts_until"] > at for x in silent)
        out.append(step(f"Γράψε στο ημερολόγιο γιατί έκανες {_n(len(silent), 'κίνηση', 'κινήσεις')} ({coins}). "
                        + ("Μετράει μόνο αν γραφτεί μέσα σε 48 ώρες." if counts else "Οι 48 ώρες πέρασαν: γράφεται μόνο για να το θυμάσαι."), "/journal", "Γράψε γιατί"))
    b = last_backup(db)
    if (b is None or at - b.started_at > WEEK) and not on_phone():
        out.append(step("Δεν υπάρχει πρόσφατο backup. Κάνε ένα και κράτα αντίγραφο έξω από τον υπολογιστή.", "/security#backups", "Κάνε backup"))
    return out


def _lessons(rows: list[Any], now: datetime) -> Step | None:
    """Decisions whose own review day came lately and still have no lesson."""
    ripe = [r for r in rows if not r.data["lesson"] and journal.verdict(r.action, r.data["results"].get(str(r.horizon_days)))
            and now - (r.decided_at + timedelta(days=r.horizon_days)) < LESSON_FOR]
    if not ripe:
        return None
    coins = ", ".join(sorted({r.symbol for r in ripe}))
    return step(f"Βγήκε το αποτέλεσμα σε {_n(len(ripe), 'απόφασή σου', 'αποφάσεις σου')} ({coins}). Γράψε τι έμαθες.", "/journal", "Δες το")


def steps(db: Session, user: User, now: datetime, rows: list[Any], watched: list[dict[str, Any]], cycle: ResearchCycle | None) -> list[Step]:
    out = [step(f"{w['symbol']}: {w['alerts'][0]['label']}.", f"/asset?id={w['coingecko_id']}", "Δες το νόμισμα", "urgent") for w in watched if w["alerts"]]
    out += standing(db, user, now)
    if lesson := _lessons(rows, now):
        out.append(lesson)
    if not user.totp_enabled and not on_phone():
        out.append(step("Κλείδωσε την είσοδο και με κωδικό από το κινητό (2FA).", "/security", "Ενεργοποίηση"))
    if cycle is not None and cycle.candidates:
        out.append(step(f"Η έρευνα ξεχώρισε {_n(cycle.candidates, 'υποψήφιο', 'υποψήφια')}. Διάβασε γιατί, χωρίς βιασύνη.", "/opportunities", "Άνοιγμα", "info"))
    return sorted(out, key=lambda s: ("urgent", "todo", "info").index(s["level"]))


# ---------------------------------------------------------------- goals and streak


def _goal(key: str, label: str, value: float, target: float, unit: str, text: str, link: str) -> dict[str, Any]:
    pct = 0 if target <= 0 else min(100, int(value / target * 100))
    return {"key": key, "label": label, "value": value, "target": target, "unit": unit, "pct": pct, "text": text, "link": link, "done": value >= target}


def practice_days(db: Session, user: User, now: datetime) -> int | None:
    """Days since the first paper account, up to the two months of the plan; None before there is one."""
    first = db.scalar(select(func.min(PaperAccount.created_at)).where(PaperAccount.user_id == user.id))
    return None if first is None else min(PRACTICE_DAYS, (now - first).days)


def goals(db: Session, user: User, now: datetime, rows: list[Any]) -> list[dict[str, Any]]:
    out = []
    since = practice_days(db, user, now)
    days = since or 0
    out.append(_goal("practice", "Εξάσκηση με εικονικά χρήματα", days, PRACTICE_DAYS, "ημέρες",
                     "Ξεκινά όταν ανοίξεις εικονικό λογαριασμό." if since is None
                     else f"Λείπουν {_n(PRACTICE_DAYS - days, 'ημέρα', 'ημέρες')} ως το τέλος των δύο μηνών." if days < PRACTICE_DAYS
                     else "Πέρασαν οι δύο μήνες. Κοίτα πώς πήγαν πριν αποφασίσεις για αληθινά χρήματα.", "/paper"))

    st = journal.stats(rows)
    n = st["entries"] - st["not_counted"]
    target = next((t for t in DECISIONS if n < t), DECISIONS[-1])
    left = target - n
    out.append(_goal("decisions", "Αποφάσεις με σκεπτικό", n, target, "αποφάσεις",
                     f"{'Λείπει' if left == 1 else 'Λείπουν'} {left} ως το επόμενο ορόσημο. Μετράει και το «δεν αγόρασα»." if left > 0
                     else "Έφτασες το τελευταίο ορόσημο.", "/journal"))

    p = get_active_profile(db, user)
    if p is not None:
        s = compute_summary(p)
        if s.emergency_target > 0:
            pct = min(100, int(s.emergency_savings / s.emergency_target * 100))
            out.append(_goal("reserve", "Αποθεματικό έκτακτης ανάγκης", pct, 100, "%",
                             "Πλήρες. Δεν το αγγίζουμε ποτέ για επενδύσεις." if s.emergency_gap <= 0
                             else f"Με τον ρυθμό σου γεμίζει σε περίπου {_n(s.months_to_full_reserve, 'μήνα', 'μήνες')}." if s.months_to_full_reserve
                             else "Πρώτα αυτό, μετά αληθινά χρήματα σε κρυπτό.", "/finance"))

    if on_phone():  # passwords, 2FA and backups are looked after on the computer
        return out
    b = last_backup(db)
    key_seen = db.scalar(select(AuditLog.id).where(AuditLog.action == "security.recovery_key_shown", AuditLog.user_id == user.id).limit(1))
    safety = [("κωδικός 2FA", user.totp_enabled), ("εγκεκριμένο προφίλ", p is not None),
              ("backup της εβδομάδας", b is not None and now - b.started_at <= WEEK), ("κλειδί ανάκτησης", key_seen is not None)]
    missing = [name for name, ok in safety if not ok]
    out.append(_goal("safety", "Ασφάλεια", len(safety) - len(missing), len(safety), "",
                     f"{'Λείπει' if len(missing) == 1 else 'Λείπουν'}: {', '.join(missing)}." if missing else "Όλα στη θέση τους.",
                     "/finance" if missing == ["εγκεκριμένο προφίλ"] else "/security"))
    return out


def _own_trades(db: Session, user: User, since: datetime) -> Iterator[tuple[str, int, datetime]]:
    for i, at in db.execute(select(PortfolioTransaction.id, PortfolioTransaction.executed_at)
                            .where(PortfolioTransaction.user_id == user.id, PortfolioTransaction.executed_at >= since)):
        yield "real", i, at
    for i, at in db.execute(select(PaperTrade.id, PaperTrade.executed_at).join(PaperAccount, PaperAccount.id == PaperTrade.account_id)
                            .where(PaperAccount.user_id == user.id, PaperTrade.reason == "manual", PaperTrade.executed_at >= since)):
        yield "paper", i, at


def streak(db: Session, user: User, now: datetime, rows: list[Any]) -> dict[str, Any]:
    """Days in a row without a trade left unexplained. A day without trades counts too: waiting is discipline.

    It starts with the first thought ever written and breaks 48 hours after a trade that got none in time."""
    if not rows:
        return {"days": None, "best": None, "text": "Ξεκινά με το πρώτο σου σκεπτικό στο ημερολόγιο."}
    start = min(r.created_at for r in rows)
    in_time = {link for r in rows if r.created_at - r.decided_at <= journal.WRITE_WITHIN
               for link in (("real", r.tx_id), ("paper", r.paper_trade_id))}
    slips = sorted(at + journal.WRITE_WITHIN for source, i, at in _own_trades(db, user, start)
                   if (source, i) not in in_time and at + journal.WRITE_WITHIN <= now)
    marks = [start, *slips, now]
    runs = [(athens_local(b).date() - athens_local(a).date()).days for a, b in zip(marks, marks[1:], strict=False)]
    open_ = sum(1 for source, i, at in _own_trades(db, user, start) if (source, i) not in in_time and at + journal.WRITE_WITHIN > now)
    text = (f"{_n(open_, 'κίνηση περιμένει', 'κινήσεις περιμένουν')} σκεπτικό. Γράψε το μέσα σε 48 ώρες για να συνεχιστεί." if open_
            else "Ημέρες από την τελευταία κίνηση που έμεινε χωρίς σκεπτικό." if slips
            else "Κάθε κίνησή σου έχει σκεπτικό. Οι μέρες χωρίς κίνηση μετράνε κι αυτές.")
    return {"days": runs[-1], "best": max(runs), "text": text}


# ---------------------------------------------------------------- coins and ranking


def latest_cycle(db: Session) -> ResearchCycle | None:
    return db.scalars(select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial")))
                      .order_by(ResearchCycle.id.desc()).limit(1)).first()


def _flagged(db: Session, now: datetime) -> dict[str, tuple[str, str]]:
    """symbol -> (severity, what) from the risk headlines of the last seven days."""
    out: dict[str, tuple[str, str]] = {}
    for n in db.scalars(select(NewsItem).where(NewsItem.fetched_at >= now - WEEK).order_by(NewsItem.id.desc()).limit(500)):
        if not n.flags or (n.published_at is not None and n.published_at < now - WEEK):
            continue
        worst = next((f for f in n.flags if news.RISK_SEVERITY.get(f) == "critical"), n.flags[0])
        level = "critical" if news.RISK_SEVERITY.get(worst) == "critical" else "warning"
        for s in n.symbols or []:
            if s not in out or (level == "critical" and out[s][0] != "critical"):
                out[s] = (level, news.RISK_LABEL.get(worst, worst))
    return out


def coins(db: Session, user: User, now: datetime, cycle: ResearchCycle | None, watched: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The owner's coins: real holdings first, then paper ones, then the watchlist; Bitcoin and Ethereum always."""
    where: dict[str, dict[str, Any]] = {}

    def add(coingecko_id: str | None, symbol: str, kind: str) -> None:
        got = where.setdefault(coingecko_id or f"?{symbol}", {"coingecko_id": coingecko_id, "symbol": symbol, "name": symbol, "kinds": []})
        if kind not in got["kinds"]:
            got["kinds"].append(kind)

    for p in sorted(port.replay(port.transactions(db, user)).positions.values(), key=lambda p: -p.cost):
        if p.quantity > 0:
            add(p.coingecko_id, p.symbol, "real")
    for p in sorted(paper_held(db, user)[1], key=lambda p: -p.cost):
        add(p.coingecko_id, p.symbol, "paper")
    for w in watched:
        add(w["coingecko_id"], w["symbol"], "watch")
    rows = {} if cycle is None else {a.coingecko_id: a for a in db.scalars(
        select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id, AssetAssessment.coingecko_id.in_({*where, *MARKET_COINS})))}
    for c in MARKET_COINS:
        if c in rows:
            add(c, rows[c].symbol, "market")
    flags, alerts = _flagged(db, now), {w["coingecko_id"]: w["alerts"] for w in watched}
    out = []
    for key, c in where.items():
        a = rows.get(key)
        flag = flags.get(c["symbol"])
        note = alerts[key][0]["label"] if alerts.get(key) else f"Είδηση κινδύνου: {flag[1]}" if flag else None
        out.append({**c, "name": a.name if a else c["name"], "price_eur": a.price_eur if a else None,
                    "change_24h_pct": a.change_24h_pct if a else None, "change_7d_pct": a.change_7d_pct if a else None,
                    "status": a.status if a else None,
                    "state": "alert" if alerts.get(key) or (flag and flag[0] == "critical") else "warn" if flag
                    else "signal" if a is not None and a.stage == "candidate" else "calm",
                    "note": note})
    return out[:MAX_COINS]


def _ranked(db: Session, cycle: ResearchCycle) -> list[AssetAssessment]:
    return list(db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id, AssetAssessment.technical_score.is_not(None))
                           .order_by(AssetAssessment.technical_score.desc(), AssetAssessment.rank, AssetAssessment.id)))


def ranking(db: Session, cycle: ResearchCycle | None) -> dict[str, Any]:
    """The highest technical scores now, and where each one was about a week ago (null: no scan from then).

    The technical score, because the multi-factor one exists only for candidates: none in a falling market."""
    if cycle is None:
        return {"rows": [], "compared_at": None}
    old = db.scalars(select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial")),
                                                 ResearchCycle.started_at <= cycle.started_at - timedelta(days=6),
                                                 ResearchCycle.started_at >= cycle.started_at - timedelta(days=9))
                     .order_by(ResearchCycle.started_at.desc()).limit(1)).first()
    before = {a.coingecko_id: i for i, a in enumerate(_ranked(db, old), 1)} if old else {}
    return {"compared_at": old.started_at if old else None, "rows": [
        {"place": i, "coingecko_id": a.coingecko_id, "symbol": a.symbol, "name": a.name, "score": a.technical_score, "status": a.status,
         "change_7d_pct": a.change_7d_pct, "moved": before[a.coingecko_id] - i if a.coingecko_id in before else None,
         "is_new": bool(old) and a.coingecko_id not in before}
        for i, a in enumerate(_ranked(db, cycle)[:RANKING], 1)]}


# ---------------------------------------------------------------- the cards


def _paper_card(db: Session, user: User) -> dict[str, Any] | None:
    acc, held = paper_held(db, user)
    if acc is None:
        return None
    days = db.scalars(select(PaperSnapshot).where(PaperSnapshot.account_id == acc.id).order_by(PaperSnapshot.day)).all()
    start = Decimal(str(acc.data["start_eur"]))
    last = Decimal(days[-1].data["equity"]) if days else None
    return {"equity_eur": str(last) if last is not None else None, "updated_at": days[-1].updated_at if days else None,
            "return_pct": float(round((last / start - 1) * 100, 2)) if last is not None and start > 0 else None,
            "open_positions": len(held), "series": [float(d.data["equity"]) for d in days][-60:]}


def _portfolio_card(db: Session, user: User) -> dict[str, Any] | None:
    s = port.summary(db, user, record_snapshot=False)
    if not s["_raw"]["positions"] and not s["realized_events"]:
        return None
    units = [d.data["unit"] for d in db.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.user_id == user.id).order_by(PortfolioSnapshot.day)) if "unit" in d.data]
    t, h = s["totals"], s["holdings"]
    pct = float(round(Decimal(t["unrealized_eur"]) / Decimal(t["cost_eur"]) * 100, 2)) if t["unrealized_eur"] is not None and Decimal(t["cost_eur"]) > 0 else None
    return {"value_eur": t["value_eur"], "unrealized_eur": t["unrealized_eur"], "unrealized_pct": pct, "open_positions": s["open_positions"],
            "stale": any(x["price_stale"] is not False for x in h), "series": [float(u) for u in units][-60:]}


def _btc_card(db: Session, cycle: ResearchCycle | None) -> dict[str, Any] | None:
    a = None if cycle is None else db.scalar(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id, AssetAssessment.coingecko_id == "bitcoin"))
    if a is None or cycle is None:
        return None
    line = db.get(AssetSparkline, "bitcoin")
    return {"price_eur": a.price_eur, "change_24h_pct": a.change_24h_pct, "change_7d_pct": a.change_7d_pct, "at": a.price_retrieved_at,
            "trend": ((cycle.market or {}).get("btc_trend") or {}).get("state"), "series": line.points if line else []}


def overview(db: Session, user: User, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    cycle, rows, watched = latest_cycle(db), journal.entries(db, user), watchlist.items(db, user, now)
    return {
        "generated_at": now, "steps": steps(db, user, now, rows, watched, cycle), "goals": goals(db, user, now, rows),
        "streak": streak(db, user, now, rows), "coins": coins(db, user, now, cycle, watched), "ranking": ranking(db, cycle),
        "cards": {"paper": _paper_card(db, user), "portfolio": _portfolio_card(db, user), "btc": _btc_card(db, cycle)},
    }
