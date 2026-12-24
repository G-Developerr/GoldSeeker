# ruff: noqa: E501
"""Agent G: position sizing from the owner's limits, the stop and the venue's fees.

Deterministic. The suggested amount is the SMALLEST of:
  1. size so that hitting the stop loses at most the allowed risk, fees included
     (risk = min(max risk per position, what is left of the monthly loss limit), minus what the
     part of this coin already held would lose at the same stop);
  2. what is left of this month's crypto budget (+ an approved Opportunity Fund amount for
     this asset only);
  3. headroom under the maximum crypto exposure, counting the recorded holdings;
  4. concentration: at most MAX_ASSET_SHARE of crypto capital in one asset;
  5. correlation: at most MAX_CORRELATED_SHARE of crypto capital in assets moving together
     (correlation >= 0.8, unknown counts as correlated);
  6. volatility: a coin that moves twice as much as Bitcoin gets half of the smallest limit above. A calmer
     one gets nothing extra; an unknown one counts as twice as wild. This step can only lower the amount.
Blockers (no profile, reserve not complete, drawdown freeze, monthly loss reached, max open
positions, unknown fees, no stop) make the amount 0. AI output never changes any of this, and
the owner always buys by hand: nothing here places an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User, Venue
from app.schemas.finance import FinanceSummary, FinancialProfile
from app.services import correlation as corr_svc
from app.services import listings as listing_svc
from app.services import opportunity_fund as fund_svc
from app.services import portfolio as port_svc
from app.services import profile as profile_svc
from app.services import venues as venue_svc
from app.services.finance_engine import (
    compute_summary,
    position_size_for_stop,
    with_recorded_holdings,
)

ZERO = Decimal("0")
CENT = Decimal("0.01")
MAX_ASSET_SHARE = Decimal("0.40")
MAX_CORRELATED_SHARE = Decimal("0.60")
UNKNOWN_WILDNESS = Decimal("2")  # times Bitcoin
MIN_SENSIBLE_ORDER_EUR = Decimal("10")
HEAVY_FEES_PCT = Decimal("1.5")
USUAL_ORDER_EUR = Decimal("50")  # for comparing fees when the budget is not known
MIN_STOP_PCT = Decimal("1")
MAX_STOP_PCT = Decimal("25")

BLOCKER_EL = {
    "no_profile": "Δεν υπάρχει εγκεκριμένο οικονομικό προφίλ: δεν προτείνεται κανένα ποσό.",
    "paper_only": "Πρώτα το αποθεματικό έκτακτης ανάγκης: τώρα μόνο paper trading, πραγματικά χρήματα €0.",
    "deficit": "Τα έξοδα καλύπτουν ή ξεπερνούν το εισόδημα: δεν επενδύουμε τίποτα.",
    "drawdown_freeze": "Πάγωμα νέων αγορών: το χαρτοφυλάκιο έπεσε πάνω από το όριο πτώσης σου.",
    "exposure_full": "Η έκθεσή σου σε κρυπτό έφτασε το μέγιστο που όρισες: καμία νέα αγορά.",
    "no_budget": "Το μηνιαίο ποσό για κρυπτό στο οικονομικό σου προφίλ είναι €0.",
    "drawdown_unknown": "Άγνωστη τρέχουσα αξία χαρτοφυλακίου (λείπει ή είναι παλιά κάποια τιμή): δεν ελέγχεται το πάγωμα, άρα όχι νέα αγορά.",
    "monthly_loss_reached": "Έφτασες το μέγιστο μηνιαίο όριο ζημιάς: καμία νέα αγορά μέχρι τον επόμενο μήνα.",
    "max_positions": "Έχεις ήδη τον μέγιστο αριθμό ανοιχτών θέσεων του προφίλ σου.",
    "budget_used": "Ο μηνιαίος προϋπολογισμός για κρυπτό έχει εξαντληθεί.",
    "fees_unknown": "Άγνωστες χρεώσεις πλατφόρμας: δεν υπολογίζεται ποσό χωρίς αυτές.",
    "no_venue": "Δεν υπάρχει ενεργή πλατφόρμα αγοράς.",
    "no_price": "Άγνωστη τρέχουσα τιμή.",
    "no_stop": "Δεν υπάρχει επίπεδο ακύρωσης (stop) κάτω από την τιμή: χωρίς stop δεν υπολογίζεται θέση.",
    "nothing_left": "Τα όρια δεν αφήνουν κανένα ποσό για αυτή τη θέση.",
}

LIMIT_EL = {
    "risk": "Ρίσκο μέχρι το stop (με χρεώσεις και όσα έχεις ήδη)",
    "budget": "Υπόλοιπο μηνιαίου προϋπολογισμού",
    "exposure": "Περιθώριο μέγιστης έκθεσης σε κρυπτό",
    "concentration": f"Έως {int(MAX_ASSET_SHARE * 100)}% του κεφαλαίου σε ένα νόμισμα",
    "correlation": f"Έως {int(MAX_CORRELATED_SHARE * 100)}% σε νομίσματα που κινούνται μαζί",
    "volatility": "Λιγότερα σε νόμισμα με πιο απότομες κινήσεις από το Bitcoin",
}


def _m(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_DOWN)


def round_trip_pct(v: Venue) -> tuple[Decimal | None, Decimal]:
    """(round-trip fee % incl. spread estimate, minimum fee per trade). None = unknown fees."""
    order = "limit" if v.supports_limit_orders else "market"
    if v.fee_model == "flat":
        side = v.flat_fee_pct
    else:
        side = v.maker_fee_pct if order == "limit" else v.taker_fee_pct
    if side is None:
        return None, ZERO
    return side * 2 + (v.spread_estimate_pct or ZERO), v.min_fee_eur or ZERO


def stop_exit_pct(v: Venue) -> Decimal | None:
    """Like `round_trip_pct` when the position ends at its stop: a stop order sells at the market, so
    the way out pays the taker fee even where the owner buys with a limit order."""
    if v.fee_model == "flat":
        return round_trip_pct(v)[0]
    side_in = v.maker_fee_pct if v.supports_limit_orders else v.taker_fee_pct
    if side_in is None or v.taker_fee_pct is None:
        return None
    return side_in + v.taker_fee_pct + (v.spread_estimate_pct or ZERO)


@dataclass
class Context:
    user: User
    profile: FinancialProfile | None
    summary: FinanceSummary | None
    portfolio: dict[str, Any]
    fund: dict[str, Any] | None
    venues: list[Venue]
    active_venue: Venue | None
    venue_mode: str


def build_context(db: Session, user: User) -> Context:
    profile = profile_svc.get_active_profile(db, user)
    summary = compute_summary(profile) if profile else None
    port = port_svc.summary(db, user)
    if profile is not None and summary is not None:
        summary = with_recorded_holdings(profile, summary, port["_raw"]["held_value"])
    fund = None
    if summary is not None:
        fund = fund_svc.state(
            db, user, port_svc.transactions(db, user), summary.crypto_monthly_cap, summary.real_money_allowed
        )
    venues = [v for v in db.scalars(select(Venue).order_by(Venue.id)) if v.enabled]
    active = next((v for v in venues if v.is_active), None)
    return Context(user, profile, summary, port, fund, venues, active, venue_svc.get_mode(db))


def choose_venue(db: Session, ctx: Context, symbol: str, amount: Decimal = USUAL_ORDER_EUR) -> tuple[Venue | None, str]:
    """`amount` matters: a minimum fee can make the "cheap" venue the expensive one for a small order."""
    if ctx.venue_mode != "cheapest_enabled":
        return ctx.active_venue, "active"
    best: tuple[tuple[bool, Decimal], Venue] | None = None
    for v in ctx.venues:
        listed = listing_svc.get_listed(db, v.key)
        if listed is not None and symbol not in listed:
            continue
        e = venue_svc.estimate_round_trip(v, amount)
        if not e.known or e.round_trip_eur is None:
            continue
        rank = (e.reason == "spread_not_included", e.round_trip_eur)  # an unknown spread is a cost too
        if best is None or rank < best[0]:
            best = (rank, v)
    return (best[1], "cheapest") if best else (ctx.active_venue, "active")


def crypto_capital(ctx: Context) -> Decimal:
    raw = ctx.portfolio["_raw"]
    held = raw["value"] if raw["value"] is not None else sum((p.cost for p in raw["positions"]), ZERO)
    if not raw["recorded"] and ctx.profile is not None:  # the profile's figure only until the first record
        held = ctx.profile.crypto_holdings_value
    return held + budget_left(ctx)


def budget_left(ctx: Context) -> Decimal:
    if ctx.summary is None:
        return ZERO
    return max(ZERO, ctx.summary.crypto_monthly_cap - ctx.portfolio["_raw"]["regular_month"])


def fund_most(ctx: Context) -> Decimal:
    """One use of the Opportunity Fund: never more than it holds now, nor than one month's cap now."""
    if ctx.summary is None or ctx.fund is None:
        return ZERO
    return max(ZERO, min(Decimal(ctx.fund["balance_eur"]), ctx.summary.crypto_monthly_cap))


def monthly_loss_left(ctx: Context) -> Decimal:
    if ctx.summary is None:
        return ZERO
    realized = ctx.portfolio["_raw"]["realized_this_month"]
    return max(ZERO, ctx.summary.max_monthly_loss + min(ZERO, realized))


def held_loss_at(p: port_svc.Position | None, stop: Decimal, venue: Venue | None) -> Decimal:
    """What the part already held would lose if sold at `stop`, sell costs included (0 if it gains)."""
    if p is None or p.quantity <= 0:
        return ZERO
    proceeds = port_svc.money(p.quantity * stop)
    fee = port_svc._sell_fee(venue, proceeds, "market")  # noqa: SLF001 - a stop sells at the market
    return max(ZERO, p.cost - proceeds + (fee or ZERO))


def phase_blocker(s: FinanceSummary | None) -> str | None:
    """Why the profile itself allows no real money now."""
    if s is None:
        return "no_profile"
    if s.phase == "deficit":
        return "deficit"
    if s.phase != "invest":
        return "paper_only"
    if not s.real_money_allowed:
        return "exposure_full" if s.crypto_cap_reason == "max_crypto_exposure" else "no_budget"
    return None


def frozen(ctx: Context) -> list[str]:
    """What stops every new buy for now, whatever the coin."""
    out: list[str] = []
    if ctx.summary is None:
        return out
    dd = ctx.portfolio["drawdown"]
    if not dd["known"]:
        out.append("drawdown_unknown")
    elif dd["pct"] is not None and Decimal(str(dd["pct"])) >= ctx.summary.limits.drawdown_freeze_pct * 100:
        out.append("drawdown_freeze")
    if monthly_loss_left(ctx) <= 0:
        out.append("monthly_loss_reached")
    return out


def wildness(coin: dict[date, float] | None, btc: dict[date, float] | None) -> dict[str, float | None]:
    """How much the coin's price moves around, on its own and in "times Bitcoin". None = not known."""
    own, base = corr_svc.yearly_volatility(coin), corr_svc.yearly_volatility(btc)
    return {
        "yearly_pct": round(own * 100, 1) if own is not None else None,
        "btc_yearly_pct": round(base * 100, 1) if base is not None else None,
        "times": round(own / base, 2) if own is not None and base else None,
    }


def size(
    db: Session,
    ctx: Context,
    *,
    symbol: str,
    coingecko_id: str | None,
    entry_eur: float | None,
    stop_eur: float | None,
) -> dict[str, Any]:
    symbol = symbol.upper()
    blockers: list[str] = []
    warnings: list[str] = []
    s = ctx.summary
    venue, venue_basis = choose_venue(db, ctx, symbol, budget_left(ctx) or USUAL_ORDER_EUR)
    out: dict[str, Any] = {
        "symbol": symbol,
        "amount_eur": "0.00",
        "venue_key": venue.key if venue else None,
        "venue_name": venue.name if venue else None,
        "venue_basis": venue_basis,
        "limits": [],
        "binding": None,
        "blockers": blockers,
        "warnings": warnings,
        "stop_pct": None,
        "loss_at_stop_eur": None,
        "round_trip_fee_pct": None,
        "effective_fee_pct": None,
        "held_loss_at_stop_eur": None,
        "risk_budget_eur": None,
        "capital_eur": None,
        "fund_extra_eur": None,
        "volatility": None,
    }
    not_now = phase_blocker(s)
    if not_now:
        blockers.append(not_now)
    if venue is None:
        blockers.append("no_venue")
    if entry_eur is None or entry_eur <= 0:
        blockers.append("no_price")
    if stop_eur is None or entry_eur is None or stop_eur <= 0 or stop_eur >= entry_eur:
        blockers.append("no_stop")
    if s is None or not_now:
        return _labelled(out)

    limits = s.limits
    blockers += frozen(ctx)
    loss_left = monthly_loss_left(ctx)
    held = {p.symbol: p for p in ctx.portfolio["_raw"]["positions"]}
    if symbol not in held and len(held) >= limits.max_open_positions:
        blockers.append("max_positions")

    rt_pct, min_fee, stop_fees = (None, ZERO, None)
    if venue is not None:
        rt_pct, min_fee = round_trip_pct(venue)
        stop_fees = stop_exit_pct(venue)
        if rt_pct is None or stop_fees is None:
            blockers.append("fees_unknown")
        if venue.spread_estimate_pct is None:
            warnings.append("spread_unknown")
    out["round_trip_fee_pct"] = str(rt_pct) if rt_pct is not None else None

    capital = crypto_capital(ctx)
    out["capital_eur"] = str(_m(capital))
    left = budget_left(ctx)
    approval = fund_svc.active_approval(db, ctx.user, symbol)
    extra = min(Decimal(approval.data["amount_eur"]), fund_most(ctx)) if approval else ZERO
    out["fund_extra_eur"] = str(extra) if approval else None
    # A buy is recorded either as a regular one or from the fund, never half and half: the larger of the two.
    budget = max(left, extra)
    if budget <= 0:
        blockers.append("budget_used")

    if blockers or entry_eur is None or stop_eur is None or rt_pct is None or stop_fees is None:
        return _labelled(out)

    entry, stop = Decimal(str(entry_eur)), Decimal(str(stop_eur))
    stop_pct = (entry - stop) / entry * 100
    out["stop_pct"] = float(round(stop_pct, 2))
    held_loss = held_loss_at(held.get(symbol), stop, venue)
    out["held_loss_at_stop_eur"] = str(_m(held_loss)) if symbol in held else None
    risk = max(ZERO, min(_m(capital * limits.max_risk_per_position_pct), loss_left) - held_loss)
    out["risk_budget_eur"] = str(_m(risk))

    candidates: dict[str, Decimal] = {
        "risk": position_size_for_stop(risk, entry, stop, stop_fees, min_fee),
        "budget": _m(budget),
        "exposure": _m(s.exposure_headroom_eur),
    }
    asset_cost = held[symbol].cost if symbol in held else ZERO
    candidates["concentration"] = _m(max(ZERO, capital * MAX_ASSET_SHARE - asset_cost))

    hist = corr_svc.histories(db, [x for x in ["bitcoin", coingecko_id, *(p.coingecko_id for p in held.values())] if x])
    correlated = []
    clustered = ZERO
    for p in held.values():
        if p.symbol == symbol:
            continue
        r = corr_svc.correlation(hist.get(coingecko_id or ""), hist.get(p.coingecko_id or ""))
        if r is None or r >= corr_svc.HIGH_CORRELATION:
            correlated.append({"symbol": p.symbol, "correlation": r})
            clustered += p.cost
    if any(c["correlation"] is None for c in correlated):
        warnings.append("correlation_unknown")
    candidates["correlation"] = _m(max(ZERO, capital * MAX_CORRELATED_SHARE - clustered - asset_cost))
    out["correlated_with"] = correlated

    wild = wildness(hist.get(coingecko_id or ""), hist.get("bitcoin"))
    out["volatility"] = wild
    times = UNKNOWN_WILDNESS if wild["times"] is None else Decimal(str(wild["times"]))
    if wild["times"] is None:
        warnings.append("volatility_unknown")
    if times > 1:
        candidates["volatility"] = _m(max(ZERO, min(candidates.values())) / times)
    binding = min(candidates, key=lambda k: candidates[k])
    amount = _m(max(ZERO, candidates[binding]))
    out["limits"] = [
        {"code": k, "label": LIMIT_EL[k], "max_eur": str(v), "binding": k == binding} for k, v in candidates.items()
    ]
    out["binding"] = binding
    if amount <= 0:
        blockers.append("nothing_left")
        return _labelled(out)
    out["amount_eur"] = str(amount)
    fee_cost = amount * stop_fees / 100 + 2 * min_fee
    out["loss_at_stop_eur"] = str((amount * stop_pct / 100 + fee_cost).quantize(CENT))
    if venue is not None:
        real_cost = venue_svc.estimate_round_trip(venue, amount).round_trip_pct
        out["effective_fee_pct"] = str(real_cost) if real_cost is not None else None
    if amount < MIN_SENSIBLE_ORDER_EUR:
        warnings.append("small_order")
    if amount > 0 and fee_cost / amount * 100 > HEAVY_FEES_PCT:
        warnings.append("heavy_fees")
    if stop_pct < MIN_STOP_PCT:
        warnings.append("stop_too_close")
    if amount > left:  # what the month itself leaves would not cover it
        warnings.append("uses_fund")
    return _labelled(out)


WARNING_EL = {
    "spread_unknown": "Δεν ξέρουμε το spread της πλατφόρμας σου και δεν το μετράμε: το πραγματικό κόστος και η ζημιά στο stop θα είναι λίγο μεγαλύτερα. Μπορείς να το συμπληρώσεις στις Πλατφόρμες Αγοράς.",
    "correlation_unknown": "Δεν ξέρουμε τη συσχέτιση με κάποιο νόμισμα που ήδη έχεις: μετράει ως «κινείται μαζί» (ασφαλής πλευρά).",
    "volatility_unknown": "Δεν ξέρουμε πόσο απότομα κινείται αυτό το νόμισμα σε σχέση με το Bitcoin: μετράει σαν διπλάσια απότομο, άρα το μισό ποσό (ασφαλής πλευρά).",
    "small_order": f"Πολύ μικρό ποσό (κάτω από {MIN_SENSIBLE_ORDER_EUR} €): οι ελάχιστες χρεώσεις και τα όρια παραγγελίας μπορεί να μην το επιτρέπουν.",
    "heavy_fees": f"Οι χρεώσεις ξεπερνούν το {HEAVY_FEES_PCT}% του ποσού: σε τόσο μικρή θέση τρώνε μεγάλο μέρος του κέρδους.",
    "stop_too_close": "Το stop είναι πολύ κοντά: ο θόρυβος της αγοράς μπορεί να το «χτυπήσει» χωρίς λόγο.",
    "uses_fund": "Το ποσό είναι από το Ταμείο Ευκαιριών που ενέκρινες για αυτό το νόμισμα: γράψε την αγορά ως αγορά από το Ταμείο. Τα όρια ρίσκου δεν αλλάζουν.",
}


def _labelled(out: dict[str, Any]) -> dict[str, Any]:
    out["blockers_el"] = [BLOCKER_EL.get(b, b) for b in out["blockers"]]
    out["warnings_el"] = [WARNING_EL.get(w, w) for w in out["warnings"]]
    return out
