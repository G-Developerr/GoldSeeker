# ruff: noqa: E501
"""«Πριν πουλήσεις»: what a sale would bring at the last known price, before the owner makes it.

Arithmetic on the owner's own records: how much is sold, what reaches the pocket after the venue's costs, what
that part had cost, what stays, and what it does to the month's result. It does not say whether to sell, nothing
is stored and nothing is ordered. A cost that is not known gives no result instead of a guess.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import coin_price, eur
from app.core.timeutil import athens_local
from app.models import User
from app.services import guard, sizing, tax
from app.services import portfolio as port

ZERO = Decimal("0")
SMALL_LEFT = Decimal("10")  # what stays is worth less than this: selling it later costs more than usual
MOST = Decimal("1e15")


class PresellError(ValueError):
    pass


def coins(db: Session, user: User) -> list[dict[str, Any]]:
    """What there is to sell."""
    return [{"symbol": h["symbol"], "quantity": h["quantity"], "value_eur": h["value_eur"], "price_eur": h["price_eur"], "price_at": h["price_retrieved_at"], "price_stale": h["price_stale"]}
            for h in port.summary(db, user, record_snapshot=False)["holdings"]]


def check(
    db: Session, user: User, symbol: str, *, percent: Decimal | None = None, amount_eur: Decimal | None = None,
    quantity: Decimal | None = None, now: datetime | None = None,
) -> dict[str, Any]:
    if sum(x is not None for x in (percent, amount_eur, quantity)) != 1:
        raise PresellError("Διάλεξε πόσο: ποσοστό ή ποσό σε ευρώ")
    now = now or utcnow()
    symbol = symbol.upper()
    ctx = sizing.build_context(db, user)
    p = next((x for x in ctx.portfolio["_raw"]["positions"] if x.symbol == symbol), None)
    h = next((x for x in ctx.portfolio["holdings"] if x["symbol"] == symbol), None)
    if p is None or h is None:
        raise PresellError(f"Δεν έχεις {symbol} στις συναλλαγές σου")
    if not h["price_eur"]:
        raise PresellError(f"Δεν έχω τιμή για το {symbol} τώρα, άρα δεν μπορώ να υπολογίσω την πώληση")
    price = Decimal(str(h["price_eur"]))
    worth = p.quantity * price
    if percent is not None:
        if not ZERO < percent <= 100:
            raise PresellError("Το ποσοστό είναι από 1 έως 100")
        q = p.quantity * percent / 100
    elif amount_eur is not None:
        if amount_eur <= 0:
            raise PresellError("Γράψε ένα ποσό σε ευρώ, π.χ. 50")
        if amount_eur > port.money(worth):
            raise PresellError(f"Το {symbol} σου αξίζει τώρα {eur(port.money(worth))}, λιγότερο από {eur(amount_eur)}")
        q = min(p.quantity, amount_eur / price)
        if port.money(worth) - amount_eur < Decimal("0.01"):
            q = p.quantity
    else:
        assert quantity is not None
        if quantity <= 0:
            raise PresellError("Γράψε πόσα κομμάτια")
        if quantity > p.quantity + port.QTY_EPS:
            raise PresellError(f"Έχεις {port._fmt_qty(p.quantity)} {symbol}, λιγότερα από όσα ζητάς")  # noqa: SLF001
        q = min(quantity, p.quantity)

    everything = p.quantity - q <= port.QTY_EPS
    gross = port.money(q * price)
    if gross <= 0:
        raise PresellError("Τόσο λίγο δεν αξίζει ούτε ένα λεπτό του ευρώ")
    cost = p.cost if everything else p.cost * q / p.quantity
    venue = ctx.active_venue
    net = guard.net_of(q, float(price), venue)
    result = net - cost if net is not None else None
    left_q = ZERO if everything else p.quantity - q
    left_value = port.money(left_q * price)

    month = ctx.portfolio["_raw"]["realized_this_month"]
    month_after = month + result if result is not None else None
    room = sizing.monthly_loss_left(ctx) if ctx.summary else None
    points: list[dict[str, str]] = []

    def say(level: str, text: str) -> None:
        points.append({"level": level, "text": text})

    if h["price_stale"]:
        say("warn", "Η τιμή είναι παλιά. Κοίτα την τιμή στην πλατφόρμα σου πριν αποφασίσεις." + (f" Είναι από {athens_local(h['price_retrieved_at']):%d/%m, %H:%M}." if h["price_retrieved_at"] else ""))
    if net is None:
        say("unknown", f"Δεν ξέρω τι χρεώνει {venue.name if venue else 'η πλατφόρμα σου'}, άρα δεν υπολογίζω τι θα σου μείνει. Συμπλήρωσε τις χρεώσεις στις Πλατφόρμες.")
    elif venue is not None and venue.spread_estimate_pct is None:
        say("unknown", "Το spread της πλατφόρμας δεν είναι γνωστό, άρα θα πάρεις λίγο λιγότερα.")
    if result is not None and result < 0 and room is not None:
        # A month that is in profit so far takes the loss first, as the limit itself counts it.
        after = ctx.summary.max_monthly_loss + min(ZERO, month + result) if ctx.summary else ZERO
        if after < 0:
            say("warn", f"Η ζημιά αυτής της πώλησης περνά το όριο του μήνα (απομένουν {eur(room)}). Το όριο σταματά νέες αγορές, δεν σου απαγορεύει να πουλήσεις.")
        else:
            say("info", f"Χωράει στο όριο ζημιάς του μήνα: μετά θα απομένουν {eur(after)}.")
    # What the app's own rule says about this coin, as the guard page shows it.
    g = next((c for c in guard.view(db, user, now)["coins"] if c["symbol"] == symbol), None)
    if g and g["state"] == "broken":
        say("warn", "Το κινούμενο stop αυτής της αγοράς έσπασε: ο κανόνας της εφαρμογής λέει έξοδο. Αποφασίζεις εσύ.")
    elif g and g["state"] in ("ok", "near") and g["stop_eur"]:
        say("info", f"Το κινούμενο stop του κανόνα στέκει στα {coin_price(g['stop_eur'])}, {f'{g["room_pct"]:.1f}'.replace('.', ',')}% κάτω από την τιμή. Ο κανόνας δεν λέει έξοδο τώρα.")
    if net is not None and venue is not None and venue.supports_limit_orders and venue.fee_model != "flat":
        say("info", "Υπολογίζω άμεση πώληση (εντολή market). Με εντολή limit η χρέωση είναι συνήθως μικρότερη, αλλά μπορεί να μην εκτελεστεί.")
    if not everything and ZERO < left_value < SMALL_LEFT:
        say("info", f"Θα μείνουν μόνο {eur(left_value)}. Σε τόσο μικρό ποσό η επόμενη χρέωση ζυγίζει περισσότερο.")
    t = tax.of_sale(db, user, symbol, q, net, now)
    points += tax.words(t)
    return {
        "symbol": symbol, "coingecko_id": p.coingecko_id, "price_eur": float(price), "price_at": h["price_retrieved_at"], "price_stale": bool(h["price_stale"]),
        "everything": everything, "share_pct": float(round(q / p.quantity * 100, 1)), "quantity": port._fmt_qty(q.quantize(Decimal("1e-12"))),  # noqa: SLF001
        "gross_eur": str(gross), "costs_eur": str(gross - net) if net is not None else None, "net_eur": str(net) if net is not None else None,
        "cost_eur": str(port.shown(cost)), "result_eur": str(port.shown(result)) if result is not None else None,
        "result_pct": float(round(result / cost * 100, 1)) if result is not None and cost > 0 else None,
        "left": {"quantity": port._fmt_qty(left_q.quantize(Decimal("1e-12"))), "value_eur": str(left_value), "cost_eur": str(port.shown(p.cost - cost))},  # noqa: SLF001
        "month_eur": str(port.shown(month)), "month_after_eur": str(port.shown(month_after)) if month_after is not None else None,
        "venue_name": venue.name if venue else None, "tax": t, "points": points,
    }  # fmt: skip
