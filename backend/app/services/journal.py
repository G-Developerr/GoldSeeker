# ruff: noqa: E501
"""The owner's decision journal: why they bought, sold or stayed out, and how it went.

A thought counts only if it was written before the result was known: up to WRITE_WITHIN after the
decision, and it can be changed only for EDIT_WITHIN. Otherwise memory would rewrite it. What
happened next is measured exactly like the app's own signals (`outcomes.evaluate`: Binance, in
euro, next to Bitcoin). Nothing is sent to an AI, nothing here changes a limit or gives advice.

"Right" is about the direction of the price only: after a buy or a hold it rose, after a sale or
a "did not buy" it fell. Moves inside EVEN_PCT count for neither side (about what fees cost).
Unknown stays unknown, and few decisions get no verdict.
"""

from __future__ import annotations

import logging
import statistics
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.locks import journal_lock
from app.models import (
    AssetAssessment,
    DecisionEntry,
    PaperAccount,
    PaperTrade,
    PortfolioTransaction,
    ResearchCycle,
    SignalLedgerEntry,
    User,
)
from app.services import audit, benchmark, history, live_prices, outcomes

log = logging.getLogger("goldseeker.journal")

HORIZONS = (7, 30, 90)
WRITE_WITHIN = timedelta(hours=48)
EDIT_WITHIN = timedelta(hours=24)
PENDING_FOR = timedelta(days=7)
SYSTEM_AGE = timedelta(hours=24)
EVEN_PCT = 1.0
MIN_N = 8  # before that, how many were right is mostly luck
GOOD, BAD = 65.0, 35.0
MAX_REASONS = 3
TEXT_MAX = 2000

REASONS: dict[str, str] = {
    "signal": "Σήμα του GoldSeeker",
    "trend": "Η τάση της τιμής",
    "dip": "Είχε πέσει πολύ",
    "project": "Το ίδιο το project",
    "news": "Μια είδηση",
    "plan": "Το σταθερό μου πλάνο",
    "tip": "Το είπε κάποιος ή το είδα στα social",
    "fomo": "Φοβήθηκα μη χάσω την άνοδο",
    "fear": "Φοβήθηκα μεγαλύτερη πτώση",
    "target": "Έφτασε τον στόχο μου",
    "stop": "Έφτασε το όριο ζημιάς μου",
    "cash": "Χρειαζόμουν τα χρήματα",
    "other": "Άλλο",
}
SAME_IDEA = timedelta(minutes=10)  # a second press of the button is not a second decision
UNSCORED = "cash"  # not a view about the price, so the price cannot prove it right or wrong
CONFIDENCE = {1: "Χαμηλή", 2: "Μέτρια", 3: "Υψηλή"}
ACTIONS = {"buy": "Αγορά", "sell": "Πώληση", "skip": "Δεν αγόρασα", "hold": "Κράτησα"}
SOURCES = {"real": "Αληθινή", "paper": "Εικονική", "idea": "Χωρίς κίνηση"}
UP = ("buy", "hold")
MISSING = {
    "no_pair": "Η έρευνα δεν βρήκε τιμές αυτού του νομίσματος στην Binance",
    "candles_missing": "Λείπουν τιμές από την Binance",
    "provider_error": "Η Binance δεν έδωσε τιμές",
}


class JournalError(ValueError):
    pass


# ---------------------------------------------------------------- write


def _check(reasons: list[str], confidence: int, horizon: int) -> list[str]:
    picked = list(dict.fromkeys(reasons))
    if not 1 <= len(picked) <= MAX_REASONS or any(r not in REASONS for r in picked):
        raise JournalError(f"Διάλεξε από 1 έως {MAX_REASONS} λόγους")
    if confidence not in CONFIDENCE:
        raise JournalError("Διάλεξε βαθμό σιγουριάς")
    if horizon not in HORIZONS:
        raise JournalError("Διάλεξε πότε να το ξαναδούμε: σε 7, 30 ή 90 ημέρες")
    return picked


def _text(v: str | None) -> str | None:
    return (v or "").strip()[:TEXT_MAX] or None


def _assessment(db: Session, coingecko_id: str, until: datetime | None = None) -> AssetAssessment | None:
    q = select(AssetAssessment).join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id).where(AssetAssessment.coingecko_id == coingecko_id)
    if until is not None:
        q = q.where(ResearchCycle.started_at <= until, ResearchCycle.started_at > until - SYSTEM_AGE)
    return db.scalars(q.order_by(AssetAssessment.cycle_id.desc()).limit(1)).first()


def _pair(db: Session, coingecko_id: str | None) -> str | None:
    found = live_prices.pair_of(db, coingecko_id) if coingecko_id else None
    return found[0] if found else benchmark.COIN_IDS.get(coingecko_id or "")


def _system(db: Session, coingecko_id: str | None, at: datetime) -> dict[str, Any] | None:
    """What the research said about the coin when the decision was made."""
    a = _assessment(db, coingecko_id, at) if coingecko_id else None
    if a is None:
        return None
    cycle = db.get(ResearchCycle, a.cycle_id)
    trend = ((cycle.market or {}).get("btc_trend") or {}).get("state") if cycle else None
    return {"status": a.status, "score": a.composite_score, "btc_trend": trend}


def create(
    db: Session, user: User, *, source: str, reasons: list[str], confidence: int, horizon_days: int,
    text: str | None = None, against: str | None = None, trade_id: int | None = None,
    action: str | None = None, coingecko_id: str | None = None, now: datetime | None = None,
) -> DecisionEntry:
    now = now or utcnow()
    picked = _check(reasons, confidence, horizon_days)
    tx_id = paper_id = None
    if source == "real":
        tx = db.get(PortfolioTransaction, trade_id) if trade_id else None
        if tx is None or tx.user_id != user.id:
            raise JournalError("Δεν βρέθηκε η κίνηση")
        action, symbol, cg, at, pair, tx_id = tx.kind, tx.symbol, tx.coingecko_id, tx.executed_at, _pair(db, tx.coingecko_id), tx.id
    elif source == "paper":
        t = db.get(PaperTrade, trade_id) if trade_id else None
        acc = db.get(PaperAccount, t.account_id) if t else None
        if t is None or acc is None or acc.user_id != user.id:
            raise JournalError("Δεν βρέθηκε η εικονική κίνηση")
        if t.reason != "manual":
            raise JournalError("Αυτή η θέση έκλεισε αυτόματα: δεν ήταν δική σου απόφαση")
        action, symbol, cg, at, pair, paper_id = t.kind, t.symbol, t.coingecko_id, t.executed_at, t.pair, t.id
    elif source == "idea":
        if action not in ("skip", "hold"):
            raise JournalError("Διάλεξε αν δεν αγόρασες ή αν κράτησες")
        found = live_prices.pair_of(db, coingecko_id) if coingecko_id else None
        if found is None:
            raise JournalError("Διάλεξε νόμισμα που έχει αναλύσει η έρευνα, για να μπορεί να μετρηθεί")
        symbol, cg, at, pair = found[1], coingecko_id, now, found[0]
        if db.scalar(select(DecisionEntry.id).where(
            DecisionEntry.user_id == user.id, DecisionEntry.source == "idea", DecisionEntry.action == action,
            DecisionEntry.coingecko_id == cg, DecisionEntry.created_at > now - SAME_IDEA,
        ).limit(1)):
            raise JournalError("Το έγραψες ήδη πριν από λίγο")
    else:
        raise JournalError("Άγνωστο είδος απόφασης")
    row = DecisionEntry(
        user_id=user.id, source=source, action=action, symbol=symbol, coingecko_id=cg, pair=pair, tx_id=tx_id, paper_trade_id=paper_id,
        decided_at=at, created_at=now, horizon_days=horizon_days, next_check_at=at + timedelta(days=HORIZONS[0]) + outcomes.SETTLE,
        data={"reasons": picked, "confidence": confidence, "text": _text(text), "against": _text(against), "lesson": None,
              "system": _system(db, cg, at), "results": {}},
    )
    db.add(row)
    audit.record(db, "journal.created", user_id=user.id, source=source, decision=action)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise JournalError("Έχεις ήδη γράψει γι' αυτή την κίνηση") from e
    return row


def _own(db: Session, user: User, entry_id: int) -> DecisionEntry:
    row = db.get(DecisionEntry, entry_id, populate_existing=True)
    if row is None or row.user_id != user.id:
        raise LookupError("Δεν βρέθηκε η καταχώριση")
    return row


def _open(r: DecisionEntry, now: datetime) -> bool:
    return now < r.created_at + EDIT_WITHIN and not r.data["results"]


def update(db: Session, user: User, entry_id: int, changes: dict[str, Any], now: datetime | None = None) -> DecisionEntry:
    """`lesson` can be written at any time; the thought itself only while it is still fresh."""
    now = now or utcnow()
    with journal_lock:
        r = _own(db, user, entry_id)
        d = dict(r.data)
        thought = {k: v for k, v in changes.items() if k in ("reasons", "confidence", "horizon_days", "text", "against")}
        if thought:
            if not _open(r, now):
                raise JournalError("Η σκέψη κλείδωσε. Αλλάζει μόνο το πρώτο 24ωρο, ώστε να μη διορθώνεται αφού φανεί το αποτέλεσμα.")
            horizon = thought.get("horizon_days", r.horizon_days)
            d["reasons"] = _check(thought.get("reasons", d["reasons"]), thought.get("confidence", d["confidence"]), horizon)
            d["confidence"] = thought.get("confidence", d["confidence"])
            r.horizon_days = horizon
            for k in ("text", "against"):
                if k in thought:
                    d[k] = _text(thought[k])
        if "lesson" in changes:
            d["lesson"] = _text(changes["lesson"])
        r.data = d
        db.commit()
    return r


def relink(db: Session, user: User, added: list[PortfolioTransaction]) -> None:
    """A trade is corrected by deleting it and adding it again: its thought, already written, goes to the new one.
    The caller commits."""
    lost = [r for r in entries(db, user) if r.source == "real" and r.tx_id is None]
    for t in added:
        near = [r for r in lost if r.symbol == t.symbol and r.action == t.kind and abs(r.decided_at - t.executed_at) <= WRITE_WITHIN]
        if near:
            r = min(near, key=lambda r: abs(r.decided_at - t.executed_at))
            r.tx_id = t.id
            lost.remove(r)
            pair = _pair(db, t.coingecko_id)
            if (r.decided_at, r.coingecko_id, r.pair) != (t.executed_at, t.coingecko_id, pair):
                # The correction moved the decision: what was measured belongs to the wrong day or coin.
                r.decided_at, r.coingecko_id, r.pair = t.executed_at, t.coingecko_id, pair
                r.next_check_at = t.executed_at + timedelta(days=HORIZONS[0]) + outcomes.SETTLE
                r.data = {**r.data, "system": _system(db, t.coingecko_id, t.executed_at), "results": {}}


def delete(db: Session, user: User, entry_id: int) -> None:
    with journal_lock:
        r = _own(db, user, entry_id)
        db.delete(r)
        audit.record(db, "journal.deleted", user_id=user.id, source=r.source)
        db.commit()


# ---------------------------------------------------------------- measure


def _next(r: DecisionEntry, results: dict[str, Any]) -> datetime | None:
    left = [h for h in HORIZONS if str(h) not in results]
    return r.decided_at + timedelta(days=left[0]) + outcomes.SETTLE if left else None


def _measure(r: DecisionEntry, horizon: int, source: history.CandleSource, now: datetime, final: bool = False) -> dict[str, Any] | None:
    """Same measurement as a published signal; the stand-in row never reaches the database."""
    basis = {"levels_basis": f"binance:{r.pair}"} if r.pair else {}
    o = outcomes.evaluate(SignalLedgerEntry(id=0, created_at=r.decided_at, thesis=basis), horizon, source, now, final)
    if o is None:
        return None
    if o.status != "done" or o.return_eur_pct is None:
        return {"status": "unavailable", "reason": o.reason or "candles_missing"}
    btc = None if r.pair == outcomes.BENCHMARKS["btc"] else o.btc_return_eur_pct
    return {"status": "done", "return_pct": round(o.return_eur_pct, 2), "btc_pct": None if btc is None else round(btc, 2),
            "worst_pct": round(o.mae_pct, 2) if o.mae_pct is not None else None, "best_pct": round(o.mfe_pct, 2) if o.mfe_pct is not None else None}


def due(db: Session, now: datetime) -> list[int]:
    return list(db.scalars(select(DecisionEntry.id).where(DecisionEntry.next_check_at <= now).order_by(DecisionEntry.next_check_at)).all())


def _measure_due(db: Session, entry_id: int, source: history.CandleSource, now: datetime, probe: int) -> tuple[DecisionEntry, bool] | None:
    """Everything due for one entry. Returns it with whether its own review day was reached now.
    None: Binance does not answer at all, so nothing can be learnt in this round."""
    r = db.get(DecisionEntry, entry_id, populate_existing=True)
    if r is None:
        return None
    if r.pair is None:
        r.pair = _pair(db, r.coingecko_id)
    pair, new, dead = r.pair, {}, False
    failing = dict(r.data.get("failing") or {})
    first = dict(failing)
    for h in HORIZONS:
        when = r.decided_at + timedelta(days=h) + outcomes.SETTLE
        if str(h) in r.data["results"] or when > now:
            continue
        try:
            got = _measure(r, h, source, now)
        except outcomes.RequestFailed:
            # A different window each time, so a cached answer never stands in for a live one.
            start = now - timedelta(days=3 + probe)
            dead = history.safe(lambda t=start: source(outcomes.BENCHMARKS["btc"], "1d", t, now)) is None
            # Three days from the first failure, not from the review day: the computer may have been off until now.
            if dead or now < datetime.fromisoformat(failing.setdefault(str(h), now.isoformat())) + outcomes.GIVE_UP_AFTER:
                break
            got = _measure(r, h, source, now, final=True)
        if got is None:
            break
        if got.get("reason") == "no_pair" and now < datetime.fromisoformat(failing.setdefault(str(h), now.isoformat())) + outcomes.GIVE_UP_AFTER:
            break  # the next scans may find where it trades
        new[str(h)] = got
        failing.pop(str(h), None)
    if not new and failing == first:
        return None if dead else (r, False)
    with journal_lock:  # the owner may have written a lesson, or deleted the entry, in the meantime
        db.expire_all()
        r = db.get(DecisionEntry, entry_id, populate_existing=True)
        if r is None:
            return None
        results = {**r.data["results"], **new}
        r.pair, r.data, r.next_check_at = pair, {**r.data, "results": results, "failing": failing}, _next(r, results)
        db.commit()
    return r, str(r.horizon_days) in new and new[str(r.horizon_days)]["status"] == "done"


def run(db: Session, source: history.CandleSource, now: datetime | None = None) -> list[DecisionEntry]:
    """Measure what is due. Returns the entries whose own review day was measured now."""
    now = now or utcnow()
    ready = []
    for n, entry_id in enumerate(due(db, now)[: outcomes.BATCH]):
        got = _measure_due(db, entry_id, source, now, n)
        if got is None:
            if db.get(DecisionEntry, entry_id) is None:
                continue
            log.info("Binance does not answer: the journal waits")
            break
        if got[1]:
            ready.append(got[0])
    return ready


# ---------------------------------------------------------------- read


def side(action: str, return_pct: float) -> float:
    """The move seen from the decision: positive when it went the way the owner expected."""
    return return_pct if action in UP else -return_pct


def verdict(action: str, result: dict[str, Any] | None) -> str | None:
    if not result or result["status"] != "done":
        return None
    v = side(action, result["return_pct"])
    return "right" if v > EVEN_PCT else "wrong" if v < -EVEN_PCT else "even"


def _late(r: DecisionEntry) -> bool:
    return r.created_at - r.decided_at > WRITE_WITHIN


def _trade_deleted(r: DecisionEntry) -> bool:
    return r.source != "idea" and r.tx_id is None and r.paper_trade_id is None


def _why_not(r: DecisionEntry) -> str | None:
    """Why an entry is left out of the statistics (None: it counts)."""
    if _trade_deleted(r):
        return "Η κίνηση διαγράφηκε από τα αρχεία σου."
    if _late(r):
        return "Γράφτηκε πάνω από 48 ώρες μετά την κίνηση, όταν φαινόταν ήδη πού πάει η τιμή."
    if UNSCORED in r.data["reasons"]:
        return "Χρειαζόσουν τα χρήματα: δεν ήταν πρόβλεψη για την τιμή."
    return None


def out(r: DecisionEntry, now: datetime) -> dict[str, Any]:
    d = r.data
    results = []
    for h in HORIZONS:
        got = d["results"].get(str(h))
        results.append({"days": h, "due_at": r.decided_at + timedelta(days=h), **(got or {"status": "waiting"}), "verdict": verdict(r.action, got)})
        if got and got.get("reason"):
            results[-1]["reason"] = MISSING.get(got["reason"], "Άγνωστο")
    return {
        "id": r.id, "source": r.source, "action": r.action, "symbol": r.symbol, "coingecko_id": r.coingecko_id,
        "decided_at": r.decided_at, "created_at": r.created_at, "horizon_days": r.horizon_days,
        "trade_deleted": _trade_deleted(r),
        "reasons": d["reasons"], "confidence": d["confidence"], "text": d["text"], "against": d["against"], "lesson": d["lesson"],
        "system": d["system"], "results": results, "editable": _open(r, now), "not_counted": _why_not(r),
    }


def entries(db: Session, user: User) -> list[DecisionEntry]:
    return list(db.scalars(select(DecisionEntry).where(DecisionEntry.user_id == user.id)
                           .order_by(DecisionEntry.decided_at.desc(), DecisionEntry.id.desc())).all())


def pending(db: Session, user: User, now: datetime | None = None) -> list[dict[str, Any]]:
    """Recent trades the owner made without writing why, newest first."""
    now = now or utcnow()
    since = now - PENDING_FOR
    out_: list[dict[str, Any]] = []

    def add(source: str, t: PortfolioTransaction | PaperTrade) -> None:
        out_.append({"source": source, "trade_id": t.id, "action": t.kind, "symbol": t.symbol, "decided_at": t.executed_at,
                     "counts_until": t.executed_at + WRITE_WITHIN})

    done = {link for r in entries(db, user) for link in (("real", r.tx_id), ("paper", r.paper_trade_id))}
    for tx in db.scalars(select(PortfolioTransaction).where(PortfolioTransaction.user_id == user.id, PortfolioTransaction.executed_at > since)).all():
        if ("real", tx.id) not in done:
            add("real", tx)
    q = select(PaperTrade).join(PaperAccount, PaperAccount.id == PaperTrade.account_id)
    for t in db.scalars(q.where(PaperAccount.user_id == user.id, PaperTrade.reason == "manual", PaperTrade.executed_at > since)).all():
        if ("paper", t.id) not in done:
            add("paper", t)
    return sorted(out_, key=lambda x: x["decided_at"], reverse=True)


def _group(rows: Iterable[DecisionEntry]) -> dict[str, Any]:
    scored = [(r, r.data["results"][str(r.horizon_days)]) for r in rows]
    marks = [verdict(r.action, res) for r, res in scored]
    right, wrong = marks.count("right"), marks.count("wrong")
    moves = [side(r.action, res["return_pct"]) for r, res in scored]
    vs_btc = [side(r.action, res["return_pct"] - res["btc_pct"]) for r, res in scored if res["btc_pct"] is not None]
    decided = right + wrong
    share = 100 * right / decided if decided else None
    state = "early" if decided < MIN_N or share is None else "good" if share >= GOOD else "bad" if share <= BAD else "mixed"
    return {"n": len(scored), "right": right, "wrong": wrong, "even": marks.count("even"),
            "right_pct": None if share is None else round(share, 1), "avg_move_pct": round(statistics.fmean(moves), 2) if moves else None,
            "avg_vs_btc_pct": round(statistics.fmean(vs_btc), 2) if vs_btc else None, "state": state}


def stats(rows: list[DecisionEntry]) -> dict[str, Any]:
    """How the owner's decisions went, each at the horizon chosen when it was written."""
    counted = [r for r in rows if _why_not(r) is None]
    done = [r for r in counted if (r.data["results"].get(str(r.horizon_days)) or {}).get("status") == "done"]
    waiting = [r for r in counted if str(r.horizon_days) not in r.data["results"]]

    def split(keys: Iterable[Any], has: Any) -> list[dict[str, Any]]:
        got = [(k, [r for r in done if has(r, k)]) for k in keys]
        return [{"key": str(k), **_group(rs)} for k, rs in got if rs]

    by_reason = split(REASONS, lambda r, k: k in r.data["reasons"])
    by_reason.sort(key=lambda g: (g["state"] == "early", -(g["right_pct"] or 0), -g["n"]))
    total = _group(done)
    s = {"total": total, "by_reason": by_reason, "by_confidence": split(CONFIDENCE, lambda r, k: r.data["confidence"] == k),
         "by_action": split(ACTIONS, lambda r, k: r.action == k), "by_source": split(SOURCES, lambda r, k: r.source == k),
         "entries": len(rows), "waiting": len(waiting), "not_counted": len(rows) - len(counted),
         "next_at": min((r.decided_at + timedelta(days=r.horizon_days) for r in waiting), default=None), "min_n": MIN_N}
    return {**s, "lines": lines(s)}


def _n(v: float) -> str:
    return f"{v:+.1f}%".replace(".", ",")


def lines(s: dict[str, Any]) -> list[str]:
    """What the numbers say, in words. Never "buy" or "sell"."""
    t = s["total"]
    if t["n"] == 0:
        return ["Δεν έχει κλείσει ακόμα ο χρόνος καμίας απόφασης." if s["waiting"] else "Δεν υπάρχει ακόμα απόφαση που να μετράει."]
    out_ = [f"Από {_count(t['n'])} που μετρήθηκαν: {tally(t['right'], t['wrong'], t['even'])}."]
    if t["state"] == "early":
        out_.append(f"Είναι νωρίς για συμπέρασμα: χρειάζονται τουλάχιστον {MIN_N} που να κινήθηκαν καθαρά.")
    for g in s["by_reason"]:
        name, of = REASONS[g["key"]], f"{_right(g['right'])} στις {g['right'] + g['wrong']}, μέση κίνηση {_n(g['avg_move_pct'])} προς τη μεριά σου"
        if g["state"] == "good":
            out_.append(f"«{name}»: σου βγαίνει μέχρι τώρα ({of}).")
        elif g["state"] == "bad":
            out_.append(f"«{name}»: δεν σου βγαίνει μέχρι τώρα ({of}).")
    sure = {g["key"]: g for g in s["by_confidence"] if g["state"] != "early"}
    if "3" in sure and "1" in sure:
        hi, lo = sure["3"]["right_pct"], sure["1"]["right_pct"]
        out_.append(f"Με υψηλή σιγουριά βγήκε σωστό το {hi:.0f}%, με χαμηλή το {lo:.0f}%." + (" Η σιγουριά σου δεν δείχνει κάτι μέχρι τώρα." if hi <= lo else ""))
    return out_


def _right(n: int) -> str:
    return "1 σωστή" if n == 1 else f"{n} σωστές"


def tally(right: int, wrong: int, even: int) -> str:
    return f"{_right(right)}, {wrong} λάθος, {even} χωρίς ουσιαστική κίνηση"


def _count(n: int) -> str:
    return "1 απόφαση" if n == 1 else f"{n} αποφάσεις"


def overview(db: Session, user: User, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    rows = entries(db, user)
    return {
        "entries": [out(r, now) for r in rows], "pending": pending(db, user, now), "stats": stats(rows),
        "options": {"reasons": REASONS, "confidence": {str(k): v for k, v in CONFIDENCE.items()}, "actions": ACTIONS, "sources": SOURCES,
                    "horizons": list(HORIZONS), "max_reasons": MAX_REASONS, "even_pct": EVEN_PCT},
    }
