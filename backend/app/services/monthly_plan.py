# ruff: noqa: E501
"""«Μηνιαίο πλάνο»: the same purchase of Bitcoin and Ethereum every month, made by the owner.

- Only Bitcoin and Ethereum: only these were measured (docs/SIGNAL_STUDY.md, 0.33.0). In the past, instalments usually
  earned less than buying everything at once and lost much less in the bad years. One purchase a month did as well as
  four smaller ones.
- The plan never raises a limit. What it shows for this month is the smallest of the plan, what is left of the month's cap
  and what services/sizing.py allows for that coin now. When a limit stops purchases, the plan stops with it.
- It reminds once a month and never buys. The message that leaves the app has no amount.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.timeutil import athens_local, athens_to_utc, month_key, next_month
from app.models import AssetAssessment, MonthlyPlan, ResearchCycle, User
from app.services import audit, channels, events, live_prices, notifications, sizing
from app.services import portfolio as port

ZERO, CENT = Decimal(0), Decimal("0.01")
COINS = (("BTC", "bitcoin"), ("ETH", "ethereum"))
HOUR = 10  # Athens
LAST_DAY = 28  # every month has it
LEAST = Decimal("5")
MOST = Decimal("100000")
MONTHS_SHOWN = 12
DONE = Decimal("0.95")  # of the part: a fee or a rounding does not leave a month open

# docs/SIGNAL_STUDY.md, 0.33.0: 2,759 start days, June 2018 to 20 December 2025, held for 12 months, half BTC half ETH.
STUDY = {
    "starts": 2759, "beats_pct": 37, "when_bad_pct": 81,
    "once": {"median_pct": 31.5, "worst_pct": -76.5, "loss_share_pct": 33}, "monthly": {"median_pct": 22.4, "worst_pct": -60.2, "loss_share_pct": 30},
}  # fmt: skip


def thousands(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class PlanError(ValueError):
    pass


def get(db: Session, user: User) -> MonthlyPlan | None:
    return db.scalars(select(MonthlyPlan).where(MonthlyPlan.user_id == user.id)).first()


def save(db: Session, user: User, monthly: Decimal, btc_pct: int, day: int, now: datetime | None = None) -> MonthlyPlan:
    now = now or utcnow()
    if not LEAST <= monthly <= MOST:
        raise PlanError(f"Το μηνιαίο ποσό είναι από {eur(LEAST)}")
    if not 0 <= btc_pct <= 100:
        raise PlanError("Το μερίδιο του Bitcoin είναι από 0% έως 100%")
    if not 1 <= day <= LAST_DAY:
        raise PlanError(f"Διάλεξε ημέρα από 1 έως {LAST_DAY}, που υπάρχει σε κάθε μήνα")
    s = sizing.build_context(db, user).summary
    if s is not None and s.phase == "invest" and monthly > s.crypto_monthly_cap:
        raise PlanError(f"Το πλάνο δεν μπορεί να ξεπερνά το μηνιαίο όριό σου για κρυπτονομίσματα ({eur(s.crypto_monthly_cap)})")
    p = get(db, user)
    # A plan made after this month's day starts from the next one: nobody is told at once about a day that passed.
    passed = athens_local(now) >= _at(month_key(now), day)
    if p is None:
        p = MonthlyPlan(user_id=user.id, created_at=now, told_month=month_key(now) if passed else None, data={})
        db.add(p)
    elif p.data.get("day") != day and passed:
        p.told_month = month_key(now)
    p.data = {**p.data, "monthly_eur": str(monthly.quantize(CENT)), "btc_pct": btc_pct, "day": day, "since": p.data.get("since") or month_key(now)}
    p.updated_at = now  # a paused plan stays paused: it has its own button
    audit.record(db, "plan.saved", user_id=user.id)
    db.commit()
    return p


def pause(db: Session, user: User, active: bool, now: datetime | None = None) -> None:
    p = get(db, user)
    if p is None:
        raise PlanError("Δεν έχεις φτιάξει πλάνο")
    now = now or utcnow()
    if active and not p.active and athens_local(now) >= _at(month_key(now), p.data["day"]):
        # The day passed while it was paused: the next one is told.
        p.told_month, p.data = month_key(now), {**p.data, "skip": month_key(now)}
    p.active = active
    db.commit()


def remove(db: Session, user: User) -> None:
    if p := get(db, user):
        db.delete(p)
        db.commit()


def _at(month: str, day: int) -> datetime:
    """Local time of the reminder in that month."""
    y, m = (int(x) for x in month.split("-"))
    return datetime.combine(datetime(y, m, day), time(HOUR))


def next_date(p: MonthlyPlan, now: datetime) -> datetime:
    month = month_key(now)
    day = p.data["day"]
    if athens_local(now) >= _at(month, day) or p.told_month == month:
        month = next_month(month)
    return athens_to_utc(_at(month, day))


def _bought(txs: list[port.Tx], month: str) -> dict[str, Decimal]:
    out = {s: ZERO for s, _ in COINS}
    for t in txs:
        # New money only: a coin paid with another coin was not this month's instalment.
        if t.kind == "buy" and t.symbol in out and not t.exchanged and not t.from_fund and month_key(t.executed_at) == month:
            out[t.symbol] += t.cash
    return out


def _latest(db: Session, coin: str) -> AssetAssessment | None:
    return db.scalars(select(AssetAssessment).join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id).where(
        AssetAssessment.coingecko_id == coin, ResearchCycle.status.in_(("completed", "partial"))).order_by(AssetAssessment.cycle_id.desc()).limit(1)).first()


def _after(ctx: sizing.Context, parts: list[dict[str, Any]]) -> sizing.Context:
    """The limits as they would stand once the parts before this one are bought: one more position, one more coin that
    moves together with it, less room in total."""
    bought = [x for x in parts if Decimal(x["fits_eur"]) > 0]
    if not bought or ctx.summary is None:
        return ctx
    raw = ctx.portfolio["_raw"]
    held = {p.symbol: replace(p) for p in raw["positions"]}
    for x in bought:
        p = held.setdefault(x["symbol"], port.Position(x["symbol"], x["coingecko_id"]))
        p.cost += Decimal(x["fits_eur"])
    spent = sum((Decimal(x["fits_eur"]) for x in bought), ZERO)
    summary = ctx.summary.model_copy(update={"exposure_headroom_eur": max(ZERO, ctx.summary.exposure_headroom_eur - spent)})
    return replace(ctx, summary=summary, portfolio={**ctx.portfolio, "_raw": {
        **raw, "positions": list(held.values()), "recorded": True, "regular_month": raw["regular_month"] + spent,
        "value": raw["value"] + spent if raw["value"] is not None else None,
    }})


def this_month(db: Session, user: User, p: MonthlyPlan, now: datetime) -> dict[str, Any]:
    """How much of the plan fits now, coin by coin, and which limit holds the rest."""
    ctx = sizing.build_context(db, user)
    monthly, btc = Decimal(p.data["monthly_eur"]), Decimal(p.data["btc_pct"]) / 100
    planned = {"BTC": (monthly * btc).quantize(CENT), "ETH": ZERO}
    planned["ETH"] = monthly - planned["BTC"]
    bought = _bought(port.transactions(db, user), month_key(now))
    reasons = [sizing.phase_blocker(ctx.summary)] if sizing.phase_blocker(ctx.summary) else sizing.frozen(ctx)
    stopped = [sizing.BLOCKER_EL.get(b, b) for b in reasons if b]
    left = sizing.budget_left(ctx)
    room = left  # the coins share the month's cap
    parts = []
    for symbol, coin in COINS:
        if planned[symbol] <= 0:
            continue
        a = _latest(db, coin)
        price, price_at = live_prices.of(a) if a else (None, None)
        want = max(ZERO, planned[symbol] - bought[symbol])
        done = bought[symbol] >= planned[symbol] * DONE
        fits, why = ZERO, []
        if not done and not stopped:
            size = sizing.size(db, _after(ctx, parts), symbol=symbol, coingecko_id=coin, entry_eur=price, stop_eur=(a.technical or {}).get("invalidation_eur") if a else None)
            why = list(size["blockers_el"])
            allowed = min(Decimal(size["amount_eur"]), left)
            fits = max(ZERO, min(want, allowed, room)).quantize(CENT, ROUND_DOWN)
            if not why and fits < want:
                binding = next((x["label"] for x in size["limits"] if x["binding"]), None)
                why = [binding if fits == Decimal(size["amount_eur"]) and binding else "Το υπόλοιπο του μήνα δεν φτάνει και για τα δύο"]
            room -= fits
        parts.append({
            "symbol": symbol, "coingecko_id": coin, "planned_eur": str(planned[symbol]), "bought_eur": str(port.money(bought[symbol])), "done": done,
            "fits_eur": str(fits), "why": why, "price_eur": price, "price_at": price_at,
            "quantity": float(f"{fits / Decimal(str(price)):.6g}") if price and fits > 0 else None, "small": ZERO < fits < sizing.MIN_SENSIBLE_ORDER_EUR,
        })  # fmt: skip
    return {"month": month_key(now), "parts": parts, "stopped": stopped, "done": all(x["done"] for x in parts), "fits_eur": str(sum((Decimal(x["fits_eur"]) for x in parts), ZERO))}


def history(db: Session, user: User, p: MonthlyPlan, now: datetime) -> list[dict[str, Any]]:
    """What was bought of the two coins in each month of the plan, newest first."""
    txs, month, out = port.transactions(db, user), p.data["since"], []
    while month <= month_key(now):
        b = _bought(txs, month)
        out.append({"month": month, "bought_eur": str(port.money(sum(b.values(), ZERO)))})
        month = next_month(month)
    return out[::-1][:MONTHS_SHOWN]


def view(db: Session, user: User, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    s = sizing.build_context(db, user).summary
    p = get(db, user)
    out: dict[str, Any] = {"study": STUDY, "cap_eur": str(s.crypto_monthly_cap) if s else None, "real_money": sizing.phase_blocker(s) is None, "last_day": LAST_DAY, "plan": None}
    if p is not None:
        out["plan"] = {
            "monthly_eur": p.data["monthly_eur"], "btc_pct": p.data["btc_pct"], "day": p.data["day"], "active": p.active,
            "next_at": next_date(p, now) if p.active else None, "now": this_month(db, user, p, now), "history": history(db, user, p, now),
        }  # fmt: skip
    return out


def waiting(db: Session, user: User, now: datetime) -> bool:
    """The day of this month came, something fits and it has not been bought yet."""
    p = get(db, user)
    if p is None or not p.active or p.data["since"] > month_key(now) or p.data.get("skip") == month_key(now) or athens_local(now) < _at(month_key(now), p.data["day"]):
        return False
    if p.told_month == month_key(now) and p.data["since"] == month_key(now) and athens_local(p.created_at) >= _at(month_key(now), p.data["day"]):
        return False  # made after this month's day
    m = this_month(db, user, p, now)
    return not m["done"] and Decimal(m["fits_eur"]) > 0


def run(db: Session, now: datetime, factory: channels.ChannelFactory = channels.default_factory) -> int:
    """On the day, at 10:00. With the computer off, as soon as it opens in the same month."""
    told = 0
    for p in db.scalars(select(MonthlyPlan).where(MonthlyPlan.active.is_(True))).all():
        month = month_key(now)
        user = db.get(User, p.user_id)
        if user is None or p.told_month == month or athens_local(now) < _at(month, p.data["day"]):
            continue
        m = this_month(db, user, p, now)
        if not m["done"]:
            if Decimal(m["fits_eur"]) > 0:
                title, body = "Ήρθε η μέρα του μηνιαίου σου πλάνου", "Δες πόσο χωράει σήμερα στα όριά σου. Η αγορά γίνεται μόνο από εσένα."
                if soon := events.warning(now):
                    body += f" {soon}"
            else:
                title, body = "Μηνιαίο πλάνο: αυτόν τον μήνα περιμένει", "Κάποιο όριό σου δεν αφήνει αγορά τώρα. Δες ποιο, μέσα στην εφαρμογή."
            notifications.notify(db, user, "patience", f"plan:{month}", title, body, link="/plan", window=timedelta(days=40), factory=factory, now=now)
            told += 1
        p.told_month = month
        db.commit()
    return told
