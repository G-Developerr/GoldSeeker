# ruff: noqa: E501
"""The yearly statement for the owner's accountant: what was bought and sold in one calendar year.

Records only, no tax advice: the app does not know which rule applies to the owner, so the result
of every sale is worked out in both usual ways (average cost and first in, first out) and nothing
is called "taxable". Only trades the owner recorded are here; paper trades never are.

Every amount is rounded to the cent on its own row and the totals add up those rows, so whoever
checks the statement with a calculator finds the same figures.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_local, month_start_utc
from app.models import User, Venue
from app.services import portfolio as port

ZERO = Decimal("0")
CENT = Decimal("0.01")
METHODS = {"average": "Μέσο κόστος", "fifo": "FIFO (πρώτα πωλούνται οι παλιότερες μονάδες)"}


def _c(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP) + ZERO  # + 0: never "-0.00"


@dataclass
class Lots:
    """First in, first out. Buy fees are part of the cost, like in the average-cost replay."""

    lots: list[list[Decimal]] = field(default_factory=list)  # [quantity, cost]

    def buy(self, quantity: Decimal, cost: Decimal) -> None:
        self.lots.append([quantity, cost])

    def sell(self, quantity: Decimal) -> Decimal:
        cost, left = ZERO, quantity
        while left > 0 and self.lots:
            q, c = self.lots[0]
            if q <= left + port.QTY_EPS:
                cost += c
                left -= q
                self.lots.pop(0)
            else:
                part = c * left / q
                self.lots[0] = [q - left, c - part]
                cost += part
                left = ZERO
        return cost

    @property
    def cost(self) -> Decimal:
        return sum((c for _, c in self.lots), ZERO)


def years(txs: list[port.Tx], now: datetime) -> list[int]:
    this = athens_local(now).year
    first = min((athens_local(t.executed_at).year for t in txs), default=this)
    return list(range(min(first, this), this + 1))[::-1]


def _holdings(rp: port.Replay, lots: dict[str, Lots]) -> list[dict[str, str]]:
    return [
        {"symbol": s, "quantity": port._fmt_qty(p.quantity), "cost_average_eur": str(_c(p.cost)), "cost_fifo_eur": str(_c(lots[s].cost))}  # noqa: SLF001
        for s, p in sorted(rp.positions.items()) if p.quantity > 0
    ]


def _lots(txs: list[port.Tx]) -> tuple[dict[str, Lots], dict[int, Decimal]]:
    """What is left after `txs`, and the first-in-first-out cost of every sale among them."""
    lots: dict[str, Lots] = {}
    costs: dict[int, Decimal] = {}
    held: dict[str, Decimal] = {}
    for t in txs:
        book = lots.setdefault(t.symbol, Lots())
        if t.kind == "buy":
            book.buy(t.quantity, t.cash)
            held[t.symbol] = held.get(t.symbol, ZERO) + t.quantity
            continue
        costs[t.id] = book.sell(t.quantity)
        held[t.symbol] -= t.quantity
        if held[t.symbol] <= port.QTY_EPS:  # dust left by rounding: the position is closed
            held[t.symbol], lots[t.symbol] = ZERO, Lots()
    return lots, costs


def build(db: Session, user: User, year: int, now: datetime | None = None) -> dict[str, Any]:
    """Raises PortfolioError when the records do not add up (a sale of more than was held)."""
    now = now or utcnow()
    start, end = month_start_utc(f"{year}-01"), month_start_utc(f"{year + 1}-01")
    txs = sorted(port.transactions(db, user), key=lambda t: (t.executed_at, t.id))
    until = [t for t in txs if t.executed_at < end]
    before = [t for t in txs if t.executed_at < start]
    rp = port.replay(until)
    average = {r.tx_id: r for r in rp.realized}
    lots, fifo = _lots(until)
    names = {v.key: v.name for v in db.scalars(select(Venue)).all()}

    rows: list[dict[str, Any]] = []
    coins: dict[str, dict[str, Decimal]] = {}
    totals = {k: ZERO for k in ("bought_eur", "sold_eur", "fees_eur", "cost_average_eur", "cost_fifo_eur", "result_average_eur", "result_fifo_eur",
                                "gains_average_eur", "losses_average_eur", "gains_fifo_eur", "losses_fifo_eur")}
    buys = sells = 0
    for t in until:
        if t.executed_at < start:
            continue
        cash = _c(t.cash)
        row: dict[str, Any] = {
            "id": t.id, "at": t.executed_at, "kind": t.kind, "symbol": t.symbol, "quantity": port._fmt_qty(t.quantity), "price_eur": str(t.price_eur),  # noqa: SLF001
            "fee_eur": str(_c(t.fee_eur)), "total_eur": str(cash), "venue": names.get(t.venue_key or "", t.venue_key),
            "cost_average_eur": None, "result_average_eur": None, "cost_fifo_eur": None, "result_fifo_eur": None,
        }
        c = coins.setdefault(t.symbol, {k: ZERO for k in ("bought_eur", "sold_eur", "fees_eur", "result_average_eur", "result_fifo_eur")})
        totals["fees_eur"] += _c(t.fee_eur)
        c["fees_eur"] += _c(t.fee_eur)
        if t.kind == "buy":
            buys += 1
            totals["bought_eur"] += cash
            c["bought_eur"] += cash
        else:
            sells += 1
            totals["sold_eur"] += cash
            c["sold_eur"] += cash
            for method, cost in (("average", _c(average[t.id].cost)), ("fifo", _c(fifo[t.id]))):
                result = cash - cost
                row[f"cost_{method}_eur"], row[f"result_{method}_eur"] = str(cost), str(result)
                totals[f"cost_{method}_eur"] += cost
                totals[f"result_{method}_eur"] += result
                totals[f"{'gains' if result > 0 else 'losses'}_{method}_eur"] += result
                c[f"result_{method}_eur"] += result
        rows.append(row)

    warnings = []
    in_progress = now < end
    if in_progress:
        warnings.append("Η χρονιά δεν έχει κλείσει ακόμα: οι αριθμοί θα αλλάξουν.")
    if n := sum(1 for t in until if t.executed_at >= start and not t.venue_key):
        warnings.append(f"{'1 κίνηση δεν έχει' if n == 1 else f'{n} κινήσεις δεν έχουν'} πλατφόρμα. Συμπλήρωσέ την αν τη ζητήσει ο λογιστής.")
    if n := sum(1 for t in until if t.executed_at >= start and t.fee_eur == 0):
        warnings.append(f"{'1 κίνηση είναι' if n == 1 else f'{n} κινήσεις είναι'} με μηδενική χρέωση. Έλεγξε αν όντως δεν πλήρωσες.")
    return {
        "year": year, "years": years(txs, now), "in_progress": in_progress, "generated_at": now, "buys": buys, "sells": sells,
        "totals": {k: str(v) for k, v in totals.items()}, "rows": rows,
        "coins": [{"symbol": s, **{k: str(v) for k, v in c.items()}} for s, c in sorted(coins.items())],
        "opening": _holdings(port.replay(before), _lots(before)[0]), "closing": _holdings(rp, lots),
        "methods": METHODS, "warnings": warnings,
        "not_included": ["Εικονικές κινήσεις (paper trading)", "Κινήσεις που δεν έχεις καταχωρίσει στο Χαρτοφυλάκιο",
                         "Ανταλλαγές κρυπτό με κρυπτό, staking, airdrops και μεταφορές, αν δεν τις έγραψες ως αγορά και πώληση"],
    }


def _num(v: str | None) -> str:
    """Greek Excel: decimal comma; empty for "does not apply"."""
    return "" if v is None else v.replace(".", ",")


def to_csv(s: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    t = s["totals"]
    w.writerow(["GoldSeeker", f"Κινήσεις κρυπτονομισμάτων {s['year']}", "Ποσά σε ευρώ, ώρα Ελλάδας"])
    w.writerow([])
    w.writerow(["Ημερομηνία", "Κίνηση", "Νόμισμα", "Ποσότητα", "Τιμή μονάδας €", "Προμήθεια €", "Σύνολο με προμήθεια €", "Πλατφόρμα",
                "Κόστος πώλησης (μέσο κόστος) €", "Αποτέλεσμα (μέσο κόστος) €", "Κόστος πώλησης (FIFO) €", "Αποτέλεσμα (FIFO) €"])
    for r in s["rows"]:
        w.writerow([athens_local(r["at"]).strftime("%d/%m/%Y %H:%M"), "Αγορά" if r["kind"] == "buy" else "Πώληση", port._safe_cell(r["symbol"]),  # noqa: SLF001
                    _num(r["quantity"]), _num(r["price_eur"]), _num(r["fee_eur"]), _num(r["total_eur"]), port._safe_cell(r["venue"] or ""),  # noqa: SLF001
                    *(_num(r[k]) for k in ("cost_average_eur", "result_average_eur", "cost_fifo_eur", "result_fifo_eur"))])
    w.writerow([])
    w.writerow(["Σύνολα έτους"])
    for label, key in (("Αγορές με προμήθειες", "bought_eur"), ("Πωλήσεις μετά τις προμήθειες", "sold_eur"), ("Προμήθειες", "fees_eur"),
                       ("Αποτέλεσμα πωλήσεων, μέσο κόστος", "result_average_eur"), ("  κέρδη", "gains_average_eur"), ("  ζημιές", "losses_average_eur"),
                       ("Αποτέλεσμα πωλήσεων, FIFO", "result_fifo_eur"), ("  κέρδη", "gains_fifo_eur"), ("  ζημιές", "losses_fifo_eur")):
        w.writerow([label, _num(t[key])])
    for title, key in ((f"Υπόλοιπα στην αρχή του {s['year']}", "opening"), ("Υπόλοιπα μέχρι σήμερα" if s["in_progress"] else f"Υπόλοιπα στο τέλος του {s['year']}", "closing")):
        w.writerow([])
        w.writerow([title, "Ποσότητα", "Κόστος (μέσο κόστος) €", "Κόστος (FIFO) €"])
        for h in s[key]:
            w.writerow([port._safe_cell(h["symbol"]), _num(h["quantity"]), _num(h["cost_average_eur"]), _num(h["cost_fifo_eur"])])  # noqa: SLF001
    w.writerow([])
    w.writerow(["Σημειώσεις"])
    for line in [*s["warnings"], *(f"Δεν περιλαμβάνονται: {x}" for x in s["not_included"]),
                 "Η κατάσταση βγαίνει από όσα κατέγραψε ο χρήστης. Δεν είναι φορολογική συμβουλή ούτε έγγραφο της πλατφόρμας."]:
        w.writerow([line])
    return "\ufeff" + buf.getvalue()  # BOM: Excel opens Greek text correctly
