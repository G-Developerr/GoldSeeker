# ruff: noqa: E501
"""Αυτόματος πιλότος, only with virtual money: every new signal becomes a paper position by itself.

Off until the owner turns it on, and only for the open paper account. The app's rule then manages the position
(services/rule.py). No real order can come out of here: this module knows nothing but `paper`.

How much: 1 % of the account may be lost at the stop, costs included, and never more than a fifth of the account in
one coin; five positions at most. The same for every signal, whatever its score, so that the result says something about
the signals and not about luck with the amounts.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.locks import paper_lock
from app.models import PaperAccount, PaperTrade, SignalLedgerEntry, User
from app.services import audit, outcomes, paper, portfolio
from app.services.finance_engine import position_size_for_stop

log = logging.getLogger("goldseeker.autopaper")

RISK = Decimal("0.01")
MOST_IN_ONE = Decimal("0.20")
MOST_OPEN = 5
FRESH = timedelta(hours=3)  # an older signal had another price
NOTE = "Αυτόματος πιλότος"


def state(acc: PaperAccount | None) -> dict[str, Any]:
    kept = ((acc.data or {}).get("auto") or {}) if acc else {}
    return {"on": bool(kept.get("on")), "since": kept.get("since"), "last": kept.get("last"), "risk_pct": float(RISK * 100), "most_open": MOST_OPEN}


def _keep(db: Session, acc: PaperAccount, **changes: Any) -> None:
    with paper_lock:
        db.refresh(acc)
        acc.data = {**acc.data, "auto": {**((acc.data or {}).get("auto") or {}), **changes}}
        db.commit()


def switch(db: Session, user: User, on: bool, now: datetime | None = None) -> None:
    acc = paper.active_account(db, user)
    if acc is None:
        raise paper.PaperError("Άνοιξε πρώτα εικονικό λογαριασμό")
    audit.record(db, "paper.auto_on" if on else "paper.auto_off", user_id=user.id)
    # Signals from before the switch are not bought: their price is gone.
    _keep(db, acc, on=on, since=(now or utcnow()).isoformat())


def amount(equity: Decimal, cash: Decimal, price: Decimal, stop: Decimal, cost: Decimal, min_fee: Decimal = Decimal("0")) -> Decimal:
    """`cost`: share of the money that the way in and out takes. `min_fee`: the least that each of the two costs, in euro."""
    if equity <= 0 or price <= 0 or not 0 < stop < price:
        return Decimal("0")
    risked = position_size_for_stop(equity * RISK, price, stop, cost * 100, min_fee)
    return portfolio.money(max(Decimal("0"), min(risked, equity * MOST_IN_ONE, cash * (1 - cost) - min_fee)))


def _cost(venue: Any) -> Decimal | None:
    from app.services import sizing

    return sizing.stop_exit_pct(venue) if venue is not None else None


def run(db: Session, user: User, src: paper.PriceSource, now: datetime | None = None) -> list[PaperTrade]:
    """After a scan: buys the new signals. Commits."""
    now = now or utcnow()
    acc = paper.active_account(db, user)
    s = state(acc)
    if acc is None or not s["on"]:
        return []
    since = max(datetime.fromisoformat(s["since"]), now - FRESH)
    every = list(db.scalars(select(SignalLedgerEntry)))
    done = {t.signal_id for t in paper.trades(db, acc) if t.signal_id}
    ideas = outcomes.episode_ids(every)
    new = sorted((x for x in every if x.created_at >= since and x.id in ideas and x.id not in done), key=lambda x: (-x.technical_score, x.id))
    bought: list[PaperTrade] = []
    why: str | None = None
    for sig in new:
        view = paper.summary(db, user, src, record_snapshot=False)
        if view is None or view["equity_eur"] is None:
            why = "Δεν υπήρχαν τιμές για να μετρηθεί ο λογαριασμός"
            break
        if len(view["positions"]) >= MOST_OPEN:
            why = f"Υπήρχαν ήδη {MOST_OPEN} ανοιχτές θέσεις"
            break
        if any(p["coingecko_id"] == sig.coingecko_id or p["symbol"] == sig.symbol for p in view["positions"]):
            continue
        venue = paper._venue(db, acc)  # noqa: SLF001
        cost = _cost(venue)
        if venue is None or cost is None:
            why = "Άγνωστες χρεώσεις πλατφόρμας"
            break
        try:
            pair, _ = paper._pair_for(db, sig.coingecko_id)  # noqa: SLF001
            price = paper.price_eur(src, pair)
            if price is None or not sig.invalidation:
                raise paper.PaperError("Λείπει η τιμή ή το stop")
            stop = Decimal(str(sig.invalidation))
            put = amount(Decimal(view["equity_eur"]), Decimal(view["cash_eur"]), price, stop, cost / 100, venue.min_fee_eur or Decimal("0"))
            bought.append(paper.buy(db, user, src, coingecko_id=sig.coingecko_id, amount_eur=put, stop_eur=stop, signal_id=sig.id, note=NOTE, follow_rule=True, reason="auto"))
        except paper.PaperError as e:
            why = f"{sig.symbol}: {e}"
            log.info("Signal %s was not bought on paper", sig.id)
    if new:
        _keep(db, acc, last={"at": now.isoformat(), "bought": [t.symbol for t in bought], "why": why})
    return bought
