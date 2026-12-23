# ruff: noqa: E501
"""Phase 7: historical reports, month by month (Europe/Athens calendar).

Computed when asked from records that never change (research cycles, the signal ledger,
signal outcomes, paper trades, the owner's transactions, the Rule #1 spend ledger), so a
month's numbers stay the same unless the owner edits their own transactions.
Personal amounts are decrypted only for the owner's own request and never stored here.
Unknown stays unknown: a month without data shows None, not 0.
"""

from __future__ import annotations

import csv
import io
import statistics
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import month_key, month_start_utc
from app.models import (
    Notification,
    PaperAccount,
    PaperSnapshot,
    PortfolioSnapshot,
    ResearchCycle,
    SignalLedgerEntry,
    SignalOutcome,
    SpendLedgerEntry,
    User,
)
from app.services import outcomes
from app.services import paper as paper_svc
from app.services import portfolio as port

HORIZONS = (7, 30)
MONTHS_EL = ["Ιαν", "Φεβ", "Μαρ", "Απρ", "Μάι", "Ιούν", "Ιούλ", "Αύγ", "Σεπ", "Οκτ", "Νοε", "Δεκ"]


def _r(v: float | None, n: int = 2) -> float | None:
    return None if v is None else round(v, n)


def _spent(v: Decimal) -> str:
    """Every part of a cent that was paid is shown."""
    return str(port.shown(v) if port.shown(v) == v else v)


def _money(v: Decimal | None) -> str | None:
    return None if v is None else str(port.shown(v))


def _range(year: int) -> tuple[datetime, datetime]:
    return month_start_utc(f"{year}-01"), month_start_utc(f"{year + 1}-01")


def years(db: Session, user: User) -> list[int]:
    firsts = [
        db.scalar(select(ResearchCycle.started_at).order_by(ResearchCycle.started_at).limit(1)),
        db.scalar(select(SignalLedgerEntry.created_at).order_by(SignalLedgerEntry.created_at).limit(1)),
    ]
    txs = port.transactions(db, user)
    if txs:
        firsts.append(txs[0].executed_at)
    start = min((f for f in firsts if f is not None), default=utcnow())
    this = int(month_key(utcnow())[:4])
    return list(range(int(month_key(start)[:4]), this + 1))[::-1]


def _outcome_block(rows: list[tuple[SignalLedgerEntry, SignalOutcome]]) -> dict[str, Any]:
    done = [(s, o) for s, o in rows if o.status == "done" and o.return_eur_pct is not None]
    rets = [o.return_eur_pct for _, o in done]
    vs_btc = [o.return_eur_pct - o.btc_return_eur_pct for _, o in done if o.btc_return_eur_pct is not None]
    pairs = []
    for s, o in done:
        p = outcomes._confidence(s)  # noqa: SLF001 - same reading of the score as the accuracy page
        if p is not None:
            pairs.append((p, 1 if o.return_eur_pct > 0 else 0))
    b = outcomes.brier(pairs)
    return {
        "n": len(done),
        "unavailable": sum(1 for _, o in rows if o.status != "done"),
        "avg_return_eur_pct": _r(statistics.fmean(rets)) if rets else None,
        "median_return_eur_pct": _r(statistics.median(rets)) if rets else None,
        "win_rate_pct": _r(100 * sum(1 for r in rets if r > 0) / len(rets), 1) if rets else None,
        "avg_vs_btc_pct": _r(statistics.fmean(vs_btc)) if vs_btc else None,
        "beat_btc_pct": _r(100 * sum(1 for v in vs_btc if v > 0) / len(vs_btc), 1) if vs_btc else None,
        "brier": b["brier"],
        "brier_skill": b["skill"],
    }


def _paper_months(db: Session, user: User, start: datetime, end: datetime) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = defaultdict(lambda: {"trades": 0, "realized_eur": Decimal(0), "fees_eur": Decimal(0)})
    accounts = db.scalars(select(PaperAccount).where(PaperAccount.user_id == user.id)).all()
    for acc in accounts:
        rows = paper_svc.trades(db, acc)
        try:
            rp = port.replay([paper_svc._tx(t) for t in rows])  # noqa: SLF001
        except port.PortfolioError:
            return {}  # unknown, not a total that silently leaves an account out
        for t in rows:
            if start <= t.executed_at < end:
                m = out[month_key(t.executed_at)]
                m["trades"] += 1
                m["fees_eur"] += Decimal(str((t.data or {}).get("fee_eur", "0")))
        for r in rp.realized:
            if start <= r.at < end:
                out[r.month]["realized_eur"] += r.pnl
        snaps = db.scalars(select(PaperSnapshot).where(PaperSnapshot.account_id == acc.id).order_by(PaperSnapshot.day)).all()
        by_month: dict[str, list[PaperSnapshot]] = defaultdict(list)
        for s in snaps:
            by_month[s.day.strftime("%Y-%m")].append(s)
        for key, ss in by_month.items():
            m = out[key]
            first, last = Decimal(ss[0].data["equity"]), Decimal(ss[-1].data["equity"])
            # The month starts from the previous month's last reading when there is one.
            prev = [s for s in snaps if s.day < ss[0].day]
            base = Decimal(prev[-1].data["equity"]) if prev else Decimal(acc.data.get("start_eur", first))
            if base > 0:
                m["equity_start_eur"], m["equity_end_eur"] = base, last
                m["return_pct"] = float((last / base - 1) * 100)
    return out


def _portfolio_months(db: Session, user: User, start: datetime, end: datetime) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = defaultdict(lambda: {"buys": 0, "sells": 0, "invested_eur": Decimal(0), "received_eur": Decimal(0), "realized_eur": Decimal(0), "fees_eur": Decimal(0)})
    txs = port.transactions(db, user)
    try:
        rp = port.replay(txs)
    except port.PortfolioError:
        return {}
    for t in txs:
        if not start <= t.executed_at < end:
            continue
        m = out[month_key(t.executed_at)]
        m["fees_eur"] += t.fee_eur
        if t.kind == "buy":
            m["buys"] += 1
            m["invested_eur"] += Decimal(0) if t.exchanged else t.cash  # an exchange is not new money
        else:
            m["sells"] += 1
            m["received_eur"] += t.cash
    for r in rp.realized:
        if start <= r.at < end:
            out[r.month]["realized_eur"] += r.pnl
    snaps = db.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.user_id == user.id).order_by(PortfolioSnapshot.day)).all()
    for s in snaps:
        key = s.day.strftime("%Y-%m")
        if key in out or start <= month_start_utc(key) < end:
            out[key]["value_end_eur"] = Decimal(s.data.get("value", "0"))  # last reading of the month wins
    return out


def monthly(db: Session, user: User, year: int) -> dict[str, Any]:
    start, end = _range(year)
    now = utcnow()
    current = month_key(now)

    cycles = db.scalars(select(ResearchCycle).where(ResearchCycle.started_at >= start, ResearchCycle.started_at < end)).all()
    all_signals = list(db.scalars(select(SignalLedgerEntry).where(SignalLedgerEntry.created_at < end).order_by(SignalLedgerEntry.created_at)).all())
    episodes = outcomes.episode_ids(all_signals)
    signals = [s for s in all_signals if s.created_at >= start]
    ids = [s.id for s in signals]
    outs = db.scalars(select(SignalOutcome).where(SignalOutcome.signal_id.in_(ids), SignalOutcome.horizon_days.in_(HORIZONS))).all() if ids else []
    by_sig = {s.id: s for s in signals}
    spends = db.scalars(select(SpendLedgerEntry).where(SpendLedgerEntry.created_at >= start, SpendLedgerEntry.created_at < end)).all()
    notes = db.scalars(select(Notification.created_at).where(Notification.user_id == user.id, Notification.created_at >= start, Notification.created_at < end)).all()
    paper_m = _paper_months(db, user, start, end)
    port_m = _portfolio_months(db, user, start, end)

    months = []
    for i in range(12):
        key = f"{year}-{i + 1:02d}"
        if key > current:
            break
        m_cycles = [c for c in cycles if month_key(c.started_at) == key]
        m_signals = [s for s in signals if month_key(s.created_at) == key]
        m_ep = [s for s in m_signals if s.id in episodes]
        by_status: dict[str, int] = defaultdict(int)
        for s in m_signals:
            by_status[s.status] += 1
        horizon = {}
        for h in HORIZONS:
            rows = [(by_sig[o.signal_id], o) for o in outs if o.horizon_days == h and o.signal_id in by_sig
                    and month_key(by_sig[o.signal_id].created_at) == key and o.signal_id in episodes]
            horizon[str(h)] = _outcome_block(rows)
        pm, rm = paper_m.get(key), port_m.get(key)
        spent = sum((e.amount_eur for e in spends if month_key(e.created_at) == key), Decimal(0))
        months.append({
            "month": key,
            "label": f"{MONTHS_EL[i]} {year}",
            "partial": key == current,
            "cycles": {"total": len(m_cycles), "completed": sum(1 for c in m_cycles if c.status == "completed"),
                       "partial": sum(1 for c in m_cycles if c.status == "partial"),
                       "failed": sum(1 for c in m_cycles if c.status == "failed")},
            "signals": {"total": len(m_signals), "episodes": len(m_ep), "by_status": dict(by_status)},
            "outcomes": horizon,
            "paper": None if pm is None else {
                "trades": pm["trades"], "realized_eur": _money(pm["realized_eur"]), "fees_eur": _money(pm["fees_eur"]),
                "equity_start_eur": _money(pm.get("equity_start_eur")), "equity_end_eur": _money(pm.get("equity_end_eur")),
                "return_pct": _r(pm.get("return_pct")),
            },
            "portfolio": None if rm is None else {
                "buys": rm["buys"], "sells": rm["sells"], "invested_eur": _money(rm["invested_eur"]),
                "received_eur": _money(rm["received_eur"]), "realized_eur": _money(rm["realized_eur"]),
                "fees_eur": _money(rm["fees_eur"]), "value_end_eur": _money(rm.get("value_end_eur")),
            },
            "spend_eur": _spent(spent),
            "notifications": sum(1 for t in notes if month_key(t) == key),
        })

    year_rows = [(by_sig[o.signal_id], o) for o in outs if o.signal_id in by_sig and o.signal_id in episodes]
    totals = {
        "cycles": sum(m["cycles"]["total"] for m in months),
        "cycles_failed": sum(m["cycles"]["failed"] for m in months),
        "signals": sum(m["signals"]["total"] for m in months),
        "episodes": sum(m["signals"]["episodes"] for m in months),
        "outcomes": {str(h): _outcome_block([(s, o) for s, o in year_rows if o.horizon_days == h]) for h in HORIZONS},
        "paper_realized_eur": _money(sum((p["realized_eur"] for p in paper_m.values()), Decimal(0))) if paper_m else None,
        "portfolio_realized_eur": _money(sum((p["realized_eur"] for p in port_m.values()), Decimal(0))) if port_m else None,
        "portfolio_invested_eur": _money(sum((p["invested_eur"] for p in port_m.values()), Decimal(0))) if port_m else None,
        "spend_eur": _spent(sum((e.amount_eur for e in spends), Decimal(0))),
    }
    return {"year": year, "years": years(db, user), "months": months, "totals": totals, "horizons": list(HORIZONS),
            "generated_at": now}


CSV_COLUMNS = [
    ("Μήνας", lambda m: m["month"]),
    ("Κύκλοι", lambda m: m["cycles"]["total"]),
    ("Κύκλοι που απέτυχαν", lambda m: m["cycles"]["failed"]),
    ("Σήματα", lambda m: m["signals"]["total"]),
    ("Επεισόδια", lambda m: m["signals"]["episodes"]),
    ("7ημ. μετρήσεις", lambda m: m["outcomes"]["7"]["n"]),
    ("7ημ. μέση απόδοση %", lambda m: m["outcomes"]["7"]["avg_return_eur_pct"]),
    ("7ημ. κερδοφόρα %", lambda m: m["outcomes"]["7"]["win_rate_pct"]),
    ("30ημ. μετρήσεις", lambda m: m["outcomes"]["30"]["n"]),
    ("30ημ. μέση απόδοση %", lambda m: m["outcomes"]["30"]["avg_return_eur_pct"]),
    ("30ημ. κερδοφόρα %", lambda m: m["outcomes"]["30"]["win_rate_pct"]),
    ("30ημ. vs BTC %", lambda m: m["outcomes"]["30"]["avg_vs_btc_pct"]),
    ("30ημ. Brier", lambda m: m["outcomes"]["30"]["brier"]),
    ("Paper απόδοση %", lambda m: (m["paper"] or {}).get("return_pct")),
    ("Paper πραγματοποιημένο €", lambda m: (m["paper"] or {}).get("realized_eur")),
    ("Αγορές", lambda m: (m["portfolio"] or {}).get("buys")),
    ("Πωλήσεις", lambda m: (m["portfolio"] or {}).get("sells")),
    ("Επενδύθηκαν €", lambda m: (m["portfolio"] or {}).get("invested_eur")),
    ("Πραγματοποιημένο €", lambda m: (m["portfolio"] or {}).get("realized_eur")),
    ("Χρεώσεις €", lambda m: (m["portfolio"] or {}).get("fees_eur")),
    ("Αξία χαρτοφυλακίου τέλος μήνα €", lambda m: (m["portfolio"] or {}).get("value_end_eur")),
    ("Έξοδα Κανόνα #1 €", lambda m: m["spend_eur"]),
]


def _cell(v: Any) -> str:
    """Greek Excel: decimal comma; empty for unknown."""
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v}".replace(".", ",")
    if isinstance(v, str):
        try:
            Decimal(v)
        except ArithmeticError:
            return v
        return v.replace(".", ",")
    return str(v)


def to_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow([c for c, _ in CSV_COLUMNS])
    for m in report["months"]:
        w.writerow([_cell(f(m)) for _, f in CSV_COLUMNS])
    return "\ufeff" + buf.getvalue()  # BOM: Excel opens Greek text correctly
