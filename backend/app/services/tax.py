# ruff: noqa: E501
"""The Greek tax on crypto gains from 1 January 2027 (law 5354/2026, article 42B of the income tax code), as an estimate.

Checked against the text of the article as the tax authority circulated it (Ο.3056/2026, read on 2026-12-24).
- 10% on the year's net result of sales, after losses carried from older years. If what is left is up to 500 € nothing is due
  (paragraph 7); above it all of it is taxed, not only what is over.
- A year's loss above 500 € is carried for five years and set against gains only (paragraph 4).
- The day of the sale counts, not the day of the purchase. Cost is the average purchase price with the fees in it.
- One coin given for another is not a sale (paragraph 2). That the new coin takes over the cost of the old one follows
  from it, but the law does not spell it out (SWAPS_TAXED).
- A purchase nobody can prove counts as if it had cost nothing. So next to the estimate stands the one with only the
  purchases that have a paper in the owner's folder (services/proofs.py).
Arithmetic on the owner's own records. It is not tax advice, and nothing here is sent anywhere.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.timeutil import athens_local
from app.models import User
from app.services import portfolio as port

ZERO = Decimal(0)
START_YEAR = 2027
RATE = Decimal("0.10")
FREE = Decimal(500)
CARRY_YEARS = 5
SWAPS_TAXED = False
NEAR = Decimal(400)  # from here on it is worth a word
WORSE_UNTIL = port.shown(FREE / (1 - RATE))  # between 500 and this gain, less stays than with exactly 500
LAW = "ν. 5354/2026, άρθρο 42Β του Κώδικα Φορολογίας Εισοδήματος (εγκύκλιος Ο.3056/2026)"
AMNESTY = "9/11/2027"  # article 49: twelve months from the law's publication


@dataclass
class Sale:
    tx_id: int
    at: datetime
    symbol: str
    quantity: Decimal
    received: Decimal  # after the fee
    cost: Decimal
    swap: bool = False

    @property
    def gain(self) -> Decimal:
        """As shown: whoever checks with a calculator finds the same."""
        return port.shown(self.received) - port.shown(self.cost)


@dataclass
class Held:
    quantity: Decimal = ZERO
    cost: Decimal = ZERO


@dataclass
class Book:
    sales: list[Sale]
    held: dict[str, Held]
    handed: dict[int, Decimal]  # purchase paid with another coin -> the cost it took over


def _swaps(txs: list[port.Tx]) -> dict[int, int]:
    """buy -> the sale of the same moment that paid for it. The nearest in value; a fee paid in a third coin is not it."""
    out: dict[int, int] = {}
    used: set[int] = set()
    for b in txs:
        if b.kind != "buy" or not b.exchanged:
            continue
        at_once = [s for s in txs if s.kind == "sell" and s.executed_at == b.executed_at and s.symbol != b.symbol and s.id not in used]
        if at_once:
            s = min(at_once, key=lambda s: abs(s.gross - b.gross))
            out[b.id] = s.id
            used.add(s.id)
    return out


def book(txs: list[port.Tx], proven: Collection[int] | None = None) -> Book:
    """Average cost over time. With `proven`, every other purchase counts as if it had cost nothing."""
    txs = sorted(txs, key=lambda t: (t.executed_at, t.id))
    pays = {} if SWAPS_TAXED else _swaps(txs)
    paid_with = set(pays.values())
    held: dict[str, Held] = {}
    sales: list[Sale] = []
    passed: dict[int, Decimal] = {}  # sale of a swap -> the cost it hands over
    handed: dict[int, Decimal] = {}
    done: set[int] = set()
    by_id = {t.id: t for t in txs}

    def sell(t: port.Tx) -> None:
        if t.id in done:
            return
        done.add(t.id)
        h = held.setdefault(t.symbol, Held())
        q = min(t.quantity, h.quantity)
        cost = h.cost * q / h.quantity if h.quantity > 0 else ZERO
        h.quantity, h.cost = h.quantity - q, h.cost - cost
        if h.quantity <= port.QTY_EPS:
            h.quantity, h.cost = ZERO, ZERO
        if t.id in paid_with:
            passed[t.id] = cost
        sales.append(Sale(t.id, t.executed_at, t.symbol, t.quantity, t.cash, cost, t.id in paid_with))

    for t in txs:
        if t.kind == "sell":
            sell(t)
            continue
        h = held.setdefault(t.symbol, Held())
        if t.id in pays:
            sell(by_id[pays[t.id]])  # of the same moment: its cost must be known first
            cost = handed[t.id] = passed[pays[t.id]]
        else:
            cost = t.cash if proven is None or t.id in proven else ZERO
        h.quantity += t.quantity
        h.cost += cost
    return Book(sales, held, handed)


def due(net: Decimal) -> Decimal:
    return port.shown(net * RATE) if net > FREE else ZERO


def _year(at: datetime) -> int:
    return athens_local(at).year


def _nets(b: Book) -> dict[int, Decimal]:
    out: dict[int, Decimal] = {}
    for s in b.sales:
        if not s.swap and _year(s.at) >= START_YEAR:
            out[_year(s.at)] = out.get(_year(s.at), ZERO) + s.gain
    return out


def carried_into(nets: dict[int, Decimal], year: int) -> Decimal:
    """Losses of the five years before, minus what gains have used up already. Oldest first."""
    left: dict[int, Decimal] = {}
    for y in range(START_YEAR, year):
        net = nets.get(y, ZERO)
        if net < -FREE:
            left[y] = -net
        elif net > 0:
            for old in sorted(k for k in left if y - k <= CARRY_YEARS):
                take = min(left[old], net)
                left[old] -= take
                net -= take
    return sum((v for y, v in left.items() if year - y <= CARRY_YEARS), ZERO)


def base(net: Decimal, carried: Decimal) -> Decimal:
    """What is compared with the 500 €: the year's net gain after the losses of older years."""
    return max(ZERO, net - carried) if net > 0 else net


def stands(net: Decimal) -> str:
    if net > FREE:
        return "over"
    return "near" if net >= NEAR else "under"


def build(db: Session, user: User, year: int | None = None, now: datetime | None = None) -> dict[str, Any]:
    from app.services import proofs

    now = now or utcnow()
    this = athens_local(now).year
    year = year or max(this, START_YEAR)
    txs = port.transactions(db, user)
    papers = proofs.covered(db, user)
    b, strict = book(txs), book(txs, papers)
    nets, strict_nets = _nets(b), _nets(strict)
    net, strict_net = nets.get(year, ZERO), strict_nets.get(year, ZERO)
    carried = carried_into(nets, year)
    counts, strict_counts = base(net, carried), base(strict_net, carried_into(strict_nets, year))
    swapped = {} if SWAPS_TAXED else _swaps(txs)
    missing = [t for t in txs if t.kind == "buy" and t.id not in papers and t.id not in swapped]
    rows = [s for s in b.sales if _year(s.at) == year]
    return {
        "year": year, "years": list(range(START_YEAR, max(this, START_YEAR) + 1))[::-1], "started": this >= START_YEAR, "in_progress": this <= year,
        "sales": [{"id": s.tx_id, "at": s.at, "symbol": s.symbol, "quantity": port._fmt_qty(s.quantity), "received_eur": str(port.shown(s.received)),  # noqa: SLF001
                   "cost_eur": str(port.shown(s.cost)), "gain_eur": None if s.swap else str(s.gain), "swap": s.swap} for s in rows][::-1],
        "gain_eur": str(net), "counts_eur": str(counts), "state": stands(counts), "room_eur": str(max(ZERO, FREE + carried - net)), "tax_eur": str(due(counts)),
        "used_losses_eur": str(max(ZERO, net - counts)), "older_losses_eur": str(carried), "carry_eur": str(-net) if net < -FREE else "0",
        "share_pct": float(round(min(Decimal(100), max(ZERO, counts / FREE * 100)), 1)),
        "without_papers": {"gain_eur": str(strict_net), "tax_eur": str(due(strict_counts)), "differs": strict_net != net or due(strict_counts) != due(counts)},
        "buys": sum(t.kind == "buy" for t in txs) - len(swapped), "missing_papers": len(missing),
        "rule": {"rate_pct": int(RATE * 100), "free_eur": str(FREE), "worse_until_eur": str(WORSE_UNTIL), "carry_years": CARRY_YEARS, "start_year": START_YEAR, "amnesty": AMNESTY, "law": LAW, "swaps_taxed": SWAPS_TAXED},
    }  # fmt: skip


def _with(b: Book, symbol: str, quantity: Decimal, net_eur: Decimal, year: int) -> tuple[Decimal, Decimal, Decimal]:
    """(net of the year before this sale, its own gain, older losses)"""
    h, nets = b.held.get(symbol) or Held(), _nets(b)
    cost = h.cost * min(quantity, h.quantity) / h.quantity if h.quantity > 0 else ZERO
    return nets.get(year, ZERO), port.shown(net_eur) - port.shown(cost), carried_into(nets, year)


def of_sale(db: Session, user: User, symbol: str, quantity: Decimal, net_eur: Decimal | None, now: datetime | None = None) -> dict[str, Any] | None:
    """What this sale would do to the year's tax. None when what reaches the pocket is not known."""
    from app.services import proofs

    now = now or utcnow()
    year = athens_local(now).year
    if net_eur is None:
        return None
    if year < START_YEAR:
        return {"started": False, "start_year": START_YEAR}
    txs = port.transactions(db, user)
    b = book(txs)
    h = b.held.get(symbol)
    if h is None or h.quantity <= 0:
        return None
    net, gain, carried = _with(b, symbol, quantity, net_eur, year)
    s_net, s_gain, s_carried = _with(book(txs, proofs.covered(db, user)), symbol, quantity, net_eur, year)
    strict = due(base(s_net + s_gain, s_carried))
    before, after = base(net, carried), base(net + gain, carried)
    old, new = due(before), due(after)
    out: dict[str, Any] = {
        "started": True, "start_year": START_YEAR, "year": year, "gain_eur": str(gain), "before_eur": str(before), "after_eur": str(after), "free_eur": str(FREE),
        "tax_before_eur": str(old), "tax_after_eur": str(new), "extra_eur": str(new - old), "crosses": before <= FREE < after,
        "room_eur": str(max(ZERO, FREE + carried - net - gain)), "most_quantity": None, "most_pct": None,
        "without_papers_eur": str(strict) if strict > new else None,
    }  # fmt: skip
    if out["crosses"] and gain > 0:
        # The part of this sale that stays under the line: a little less than it, for the roundings and the price.
        share = max(ZERO, (FREE + carried - net) * Decimal("0.99") - Decimal("0.05")) / gain
        q = quantity * share
        out["most_quantity"] = port._fmt_qty(q.quantize(Decimal("1e-8"), rounding="ROUND_DOWN"))  # noqa: SLF001
        out["most_pct"] = float(round(share * 100, 1))
    return out


def words(t: dict[str, Any] | None) -> list[dict[str, str]]:
    """The points of «Πριν πουλήσεις»."""
    if t is None:
        return []
    if not t["started"]:
        return [{"level": "info", "text": f"Ο νέος φόρος {int(RATE * 100)}% αφορά πωλήσεις από 1/1/{START_YEAR}. Για κέρδη από παλιότερες πωλήσεις υπάρχει δήλωση χωρίς πρόστιμα έως {AMNESTY}: ρώτα τον λογιστή σου."}]
    papers = [{"level": "warn", "text": f"Κάποιες αγορές σου δεν έχουν αποδεικτικό στον φάκελο. Χωρίς αυτό ο φόρος του {t['year']} θα έβγαινε περίπου {eur(Decimal(t['without_papers_eur']))}."}] if t["without_papers_eur"] else []
    return [*_words(t), *papers]


def _words(t: dict[str, Any]) -> list[dict[str, str]]:
    d = {k: Decimal(t[k]) for k in ("after_eur", "extra_eur", "tax_after_eur", "room_eur")}
    if t["crosses"]:
        text = f"Με αυτή την πώληση το κέρδος του {t['year']} περνά τα {eur(FREE)} και φορολογείται ολόκληρο: περίπου {eur(d['tax_after_eur'])}."
        if t["most_pct"] and t["most_pct"] >= 1:
            text += f" Αν πουλήσεις έως {t['most_quantity'].replace('.', ',')} κομμάτια στην τωρινή τιμή, μένεις από κάτω."
        return [{"level": "warn", "text": text}]
    if d["extra_eur"] > 0:
        return [{"level": "info", "text": f"Ο φόρος του {t['year']} θα αυξηθεί περίπου κατά {eur(d['extra_eur'])} (σύνολο {eur(d['tax_after_eur'])})."}]
    if d["extra_eur"] < 0:
        return [{"level": "info", "text": f"Η ζημιά μειώνει τον φόρο του {t['year']} περίπου κατά {eur(-d['extra_eur'])}."}]
    if d["tax_after_eur"] > 0:
        return []
    return [{"level": "info", "text": f"Χωρίς φόρο: το κέρδος του {t['year']} μένει έως {eur(FREE)}. Απομένουν {eur(d['room_eur'])}."}]
