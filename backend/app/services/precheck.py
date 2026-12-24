# ruff: noqa: E501
"""«Πριν αγοράσεις»: one coin and one amount against everything the app knows, before the owner buys.

It decides nothing new: the limits come from agent G (`sizing`), the plan checks from agent H
(`validator`), the fees from `scenarios`. So a coin gets the same answer here as in the
opportunities page. What is added is what neither of them says for a coin the research did not
pick: is the asked amount over the limit, did the price just run up, is this averaging down, did
the owner decide against it a few days ago.

It can only hold back. The best answer is "inside your limits", never "buy", and nothing is stored,
sent to an AI or ordered anywhere.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.format import eur
from app.core.timeutil import athens_local
from app.models import AssetAssessment, DecisionEntry, ResearchCycle, User
from app.services import (
    cooling,
    events,
    evidence,
    guard,
    live_prices,
    news,
    portfolio,
    scenarios,
    sizing,
    today,
    validator,
)
from app.services.filters import REASON_EL

ZERO = Decimal("0")
RAN_UP_24H, RAN_UP_7D = cooling.RAN_UP_24H, cooling.RAN_UP_7D
BELOW_COST = Decimal("0.90")  # buying more of something 10 % under what it cost
CHANGED_MIND = timedelta(days=14)

VERDICT = {
    "no": ("Όχι τώρα", "Κάτι από τα κόκκινα πρέπει να αλλάξει πρώτα."),
    "careful": ("Με προσοχή", "Δεν ξεπερνά τα όριά σου, αλλά διάβασε τα κίτρινα πριν αποφασίσεις."),
    "ok": ("Μέσα στα όριά σου", "Κανένας έλεγχος δεν βρήκε πρόβλημα. Δεν σημαίνει ότι θα ανέβει: η απόφαση είναι δική σου."),
}
# Filter reasons that say the coin itself is a problem. The rest only say what is not known or not picked.
HARD = {
    "stablecoin", "wrapped_or_derivative", "missing_data", "market_cap_too_small", "volume_too_low", "illiquid_for_size", "suspicious_volume",
    "extreme_24h_move", "not_on_venue", "wide_spread", "price_mismatch", "pegged_price", "empty_order_book",
}  # fmt: skip
UNKNOWN = {"no_candle_source", "candles_unavailable", "below_analysis_cap", "listing_sync_failed", "fx_unavailable", "spread_unknown", "btc_trend_unknown"}
SOFT = {
    "downtrend": "Η τιμή πέφτει εδώ και καιρό και δεν έχει γυρίσει ακόμα.",
    "overbought": "Ανέβηκε γρήγορα τις τελευταίες ημέρες (RSI πάνω από 75). Συχνά ακολουθεί πτώση.",
    "overextended": "Είναι πολύ πάνω από τον μέσο όρο των 50 ημερών: η είσοδος εδώ είναι ακριβή.",
    "extreme_volatility": "Κουνιέται πολύ περισσότερο από τα άλλα νομίσματα.",
}  # fmt: skip


class PrecheckError(ValueError):
    pass


def latest(db: Session, coingecko_id: str) -> tuple[AssetAssessment, ResearchCycle] | None:
    row = db.execute(
        select(AssetAssessment, ResearchCycle).join(ResearchCycle, ResearchCycle.id == AssetAssessment.cycle_id)
        .where(AssetAssessment.coingecko_id == coingecko_id, ResearchCycle.status.in_(("completed", "partial")))
        .order_by(AssetAssessment.cycle_id.desc()).limit(1)
    ).first()
    return (row[0], row[1]) if row else None


def _pct(v: float, digits: int = 1) -> str:
    return f"{v:.{digits}f}%".replace(".", ",")


def check(db: Session, user: User, coingecko_id: str, amount: Decimal, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    found = latest(db, coingecko_id)
    if found is None:
        raise PrecheckError("Δεν υπάρχει έρευνα για αυτό το νόμισμα ακόμα")
    if not ZERO < amount <= scenarios.MAX_AMOUNT:
        raise PrecheckError("Γράψε ένα ποσό σε ευρώ, π.χ. 50")
    a, cycle = found
    t = a.technical or {}
    stop, target = t.get("invalidation_eur"), t.get("resistance_eur")
    price, price_at = live_prices.of(a)
    ctx = sizing.build_context(db, user)
    size = sizing.size(db, ctx, symbol=a.symbol, coingecko_id=a.coingecko_id, entry_eur=price, stop_eur=stop)
    venue, _ = sizing.choose_venue(db, ctx, a.symbol, amount)
    sim = scenarios.simulate(venue, amount, entry=price, stop=stop, target=target) if venue is not None else {"known": False}
    # The fees of this amount: without a profile `size` has none, and a minimum fee weighs more on a small order.
    fee_pct = Decimal(sim["round_trip_cost_eur"]) / amount * 100 if sim["known"] else None
    plan = validator.validate(a, {**size, "effective_fee_pct": fee_pct, "round_trip_fee_pct": fee_pct})
    points: list[dict[str, str]] = []

    def say(level: str, text: str) -> None:
        if all(p["text"] != text for p in points):
            points.append({"level": level, "text": text})

    # --- the owner's limits
    for code, label in zip(size["blockers"], size["blockers_el"], strict=True):
        if code != "no_stop":  # said once, by the plan check below
            say("stop", label)
    allowed = Decimal(size["amount_eur"])
    if not size["blockers"]:
        if amount > allowed:
            why = next((x["label"] for x in size["limits"] if x["binding"]), "")
            say("stop", f"Ζητάς {eur(amount)}, αλλά το μέγιστο τώρα είναι {eur(allowed)}. Το κρατάει: {why}.")
        else:
            say("ok", f"Το ποσό χωράει στα όριά σου (έως {eur(allowed)}).")
    for code, label in zip(size["warnings"], size["warnings_el"], strict=True):
        # Those are about the maximum, not about this amount; the unknown spread is said next to the cost.
        if code not in ("small_order", "heavy_fees", "spread_unknown"):
            say("warn", label)

    # --- the plan itself, exactly as the opportunities page checks it
    for c in plan["checks"]:
        if c["code"] in ("owner_limits", "evidence") or (c["code"] == "risk_vetoes" and c["ok"] and a.evaluation is None):
            continue
        say("ok" if c["ok"] else "unknown" if c["ok"] is None else "stop", c["label"] + ".")
    # --- the coin
    reasons = list(dict.fromkeys([*(a.reasons or []), *(t.get("flags") or []), *(["not_on_venue"] if a.venue_available is False else [])]))
    for r in reasons:
        if r in HARD:
            say("stop", f"{REASON_EL.get(r, r)}.")
        elif r in UNKNOWN:
            say("unknown", f"{REASON_EL.get(r, r)}.")
        elif r in SOFT:
            say("warn", SOFT[r])
    seen: set[str] = set()
    for code, item in news.recent_risk(db, a.symbol, a.name):
        if code not in seen:  # Bitcoin and Ethereum are named in most thefts ("$5m in bitcoin stolen"): shown, not decisive
            critical = news.RISK_SEVERITY.get(code) == "critical" and a.coingecko_id not in today.MARKET_COINS
            say("stop" if critical else "warn", f"Είδηση κινδύνου ({news.RISK_LABEL.get(code, code)}): «{item.title}». Διάβασε αν αφορά το ίδιο το νόμισμα.")
            seen.add(code)
    pause = guard.pause_until(portfolio.transactions(db, user), now)
    if pause:
        say("warn", f"Οι τελευταίες πωλήσεις σου έκλεισαν με ζημιά, {guard.LOSSES_IN_A_ROW} ή περισσότερες στη σειρά. Περίμενε έως τις {athens_local(pause):%d/%m, %H:%M} πριν βάλεις νέα χρήματα.")
    over = guard.view(db, user, now)["at_stops"]["over"]
    if over:
        say("warn", "Αν χτυπούσαν μαζί όλα τα stop όσων ήδη έχεις, η ζημιά θα ξεπερνούσε το όριο του μήνα. Μην προσθέσεις τίποτα πριν μικρύνει.")
    if a.stage == "candidate" and a.status not in validator.UPGRADED:
        say("warn", "Είναι στους υποψηφίους της τελευταίας έρευνας, αλλά όχι στις επικυρωμένες ευκαιρίες: λείπει ακόμα κάποιος έλεγχος.")
    elif a.status not in validator.UPGRADED:
        say("warn", "Η έρευνα δεν το ξεχωρίζει τώρα: αν το πάρεις, είναι δική σου ιδέα και όχι σήμα της εφαρμογής.")
    if ((cycle.market or {}).get("btc_trend") or {}).get("state") == "below":
        say("warn", "Το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών. Σε τέτοιες περιόδους τα περισσότερα νομίσματα πέφτουν μαζί του.")
    day, week = a.change_24h_pct, a.change_7d_pct
    if cooling.ran_up(day, week):
        ran = f"{_pct(day or 0)} σε 24 ώρες" if (day or 0) >= RAN_UP_24H else f"{_pct(week or 0)} σε 7 ημέρες"
        say("warn", f"Ανέβηκε ήδη {ran}. Σκέψου αν το θέλεις επειδή αξίζει ή επειδή φοβάσαι μη χάσεις την άνοδο.")

    if coming := events.warning(now):
        say("warn", coming)

    # --- the owner's own history
    if waiting := cooling.open_for(db, user, a.coingecko_id, now):
        say("stop", cooling.words(waiting))
    held = next((p for p in ctx.portfolio["_raw"]["positions"] if p.symbol == a.symbol), None)
    if held is not None and price:
        avg = held.cost / held.quantity
        if Decimal(str(price)) < avg * BELOW_COST:
            say("warn", f"Το έχεις ήδη, με μέση τιμή {eur(avg)}. Αγοράζοντας κι άλλο ενώ πέφτει, μεγαλώνεις μια θέση που χάνει.")
    skipped = db.scalars(
        select(DecisionEntry).where(DecisionEntry.user_id == user.id, DecisionEntry.action == "skip", DecisionEntry.symbol == a.symbol,
                                    DecisionEntry.decided_at >= now - CHANGED_MIND).order_by(DecisionEntry.decided_at.desc()).limit(1)
    ).first()
    if skipped is not None:
        said = (skipped.data.get("text") or "").strip()
        say("warn", f"Στις {athens_local(skipped.decided_at):%d/%m} έγραψες ότι δεν το αγοράζεις{f': «{said[:120]}»' if said else ''}. Τι άλλαξε από τότε;")
    days = today.practice_days(db, user, now)
    if days is None or days < today.PRACTICE_DAYS:
        so_far = "δεν έχεις ανοίξει ακόμα εικονικό λογαριασμό" if days is None else f"είσαι στην ημέρα {days} από τις {today.PRACTICE_DAYS}"
        say("warn", f"Το πλάνο σου λέει πρώτα δύο μήνες με εικονικά χρήματα: {so_far}.")

    # --- what it costs
    numbers: dict[str, Any] = {"known": False}
    if sim["known"] and fee_pct is not None:
        net = {x["label"]: x["net_eur"] for x in sim["rows"]}
        numbers = {
            "known": True, "venue_name": sim["venue_name"], "round_trip_cost_eur": sim["round_trip_cost_eur"], "spread_included": sim["spread_included"],
            "breakeven_move_pct": sim["breakeven_move_pct"], "at_stop_eur": net.get(scenarios.AT_STOP), "at_target_eur": net.get(scenarios.AT_TARGET),
        }  # fmt: skip
        if fee_pct > sizing.HEAVY_FEES_PCT:
            say("warn", f"Οι χρεώσεις αγοράς και πώλησης είναι {eur(sim['round_trip_cost_eur'])}, δηλαδή {_pct(float(fee_pct))} του ποσού. Σε μικρά ποσά τρώνε το κέρδος.")
    if amount < sizing.MIN_SENSIBLE_ORDER_EUR:
        say("warn", sizing.WARNING_EL["small_order"])

    levels = {p["level"] for p in points}
    verdict = "no" if "stop" in levels else "careful" if levels & {"warn", "unknown"} else "ok"
    order = ("stop", "warn", "unknown", "ok")
    title, text = VERDICT[verdict]
    return {
        "symbol": a.symbol, "name": a.name, "coingecko_id": a.coingecko_id, "price_eur": price, "price_at": price_at,
        "amount_eur": str(amount), "allowed_eur": size["amount_eur"], "stop_eur": stop, "target_eur": target,
        "quantity": float(f"{amount / Decimal(str(price)):.6g}") if price else None,
        "verdict": verdict, "title": title, "text": text, "points": sorted(points, key=lambda p: order.index(p["level"])), "numbers": numbers,
        "wait": cooling.for_check(db, user, a.coingecko_id, day, week, now),
        "can_journal": a.candle_pair is not None,
        "evidence": evidence.similar(a, ((cycle.market or {}).get("btc_trend") or {}).get("state")),
    }
