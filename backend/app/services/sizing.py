# ruff: noqa: E501
"""Agent G: position sizing from the owner's limits, the stop and the venue's fees.

Deterministic. The suggested amount is the SMALLEST of:
  1. size so that hitting the stop loses at most the allowed risk, fees included
     (risk = min(max risk per position, what is left of the monthly loss limit));
  2. what is left of this month's crypto budget (+ an approved Opportunity Fund amount for
     this asset only);
  3. headroom under the maximum crypto exposure;
  4. concentration: at most MAX_ASSET_SHARE of crypto capital in one asset;
  5. correlation: at most MAX_CORRELATED_SHARE of crypto capital in assets moving together
     (correlation >= 0.8, unknown counts as correlated).
Blockers (no profile, reserve not complete, drawdown freeze, monthly loss reached, max open
positions, unknown fees, no stop) make the amount 0. AI output never changes any of this, and
the owner always buys by hand: nothing here places an order.
"""

from __future__ import annotations

from dataclasses import dataclass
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
from app.services.finance_engine import compute_summary, position_size_for_stop

ZERO = Decimal("0")
CENT = Decimal("0.01")
MAX_ASSET_SHARE = Decimal("0.40")
MAX_CORRELATED_SHARE = Decimal("0.60")
MIN_SENSIBLE_ORDER_EUR = Decimal("10")
HEAVY_FEES_PCT = Decimal("1.5")
MIN_STOP_PCT = Decimal("1")
MAX_STOP_PCT = Decimal("25")

BLOCKER_EL = {
    "no_profile": "Δεν υπάρχει εγκεκριμένο οικονομικό προφίλ: δεν προτείνεται κανένα ποσό.",
    "paper_only": "Πρώτα το αποθεματικό έκτακτης ανάγκης: τώρα μόνο paper trading, πραγματικά χρήματα €0.",
    "deficit": "Τα έξοδα καλύπτουν ή ξεπερνούν το εισόδημα: δεν επενδύουμε τίποτα.",
    "drawdown_freeze": "Πάγωμα νέων αγορών: το χαρτοφυλάκιο έπεσε πάνω από το όριο πτώσης σου.",
    "drawdown_unknown": "Άγνωστη τρέχουσα αξία χαρτοφυλακίου (λείπει τιμή): δεν ελέγχεται το πάγωμα, άρα όχι νέα αγορά.",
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
    "risk": "Ρίσκο μέχρι το stop (με χρεώσεις)",
    "budget": "Υπόλοιπο μηνιαίου προϋπολογισμού",
    "exposure": "Περιθώριο μέγιστης έκθεσης σε κρυπτό",
    "concentration": f"Έως {int(MAX_ASSET_SHARE * 100)}% του κεφαλαίου σε ένα νόμισμα",
    "correlation": f"Έως {int(MAX_CORRELATED_SHARE * 100)}% σε νομίσματα που κινούνται μαζί",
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
    fund = None
    if summary is not None:
        fund = fund_svc.state(
            db, user, port_svc.transactions(db, user), summary.crypto_monthly_cap, summary.real_money_allowed
        )
    venues = [v for v in db.scalars(select(Venue).order_by(Venue.id)) if v.enabled]
    active = next((v for v in venues if v.is_active), None)
    return Context(user, profile, summary, port, fund, venues, active, venue_svc.get_mode(db))


def choose_venue(db: Session, ctx: Context, symbol: str) -> tuple[Venue | None, str]:
    if ctx.venue_mode != "cheapest_enabled":
        return ctx.active_venue, "active"
    best: tuple[Decimal, Venue] | None = None
    for v in ctx.venues:
        listed = listing_svc.get_listed(db, v.key)
        if listed is not None and symbol not in listed:
            continue
        pct, _ = round_trip_pct(v)
        if pct is not None and (best is None or pct < best[0]):
            best = (pct, v)
    return (best[1], "cheapest") if best else (ctx.active_venue, "active")


def crypto_capital(ctx: Context) -> Decimal:
    raw = ctx.portfolio["_raw"]
    held = raw["value"] if raw["value"] is not None else sum((p.cost for p in raw["positions"]), ZERO)
    if not raw["positions"] and ctx.profile is not None:
        held = ctx.profile.crypto_holdings_value
    return held + budget_left(ctx)


def budget_left(ctx: Context) -> Decimal:
    if ctx.summary is None:
        return ZERO
    return max(ZERO, ctx.summary.crypto_monthly_cap - ctx.portfolio["_raw"]["regular_month"])


def monthly_loss_left(ctx: Context) -> Decimal:
    if ctx.summary is None:
        return ZERO
    realized = ctx.portfolio["_raw"]["realized_this_month"]
    return max(ZERO, ctx.summary.max_monthly_loss + min(ZERO, realized))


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
    venue, venue_basis = choose_venue(db, ctx, symbol)
    s = ctx.summary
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
        "risk_budget_eur": None,
        "capital_eur": None,
        "fund_extra_eur": None,
    }
    if s is None:
        blockers.append("no_profile")
    elif s.phase == "deficit":
        blockers.append("deficit")
    elif not s.real_money_allowed:
        blockers.append("paper_only")
    if venue is None:
        blockers.append("no_venue")
    if entry_eur is None or entry_eur <= 0:
        blockers.append("no_price")
    if stop_eur is None or entry_eur is None or stop_eur <= 0 or stop_eur >= entry_eur:
        blockers.append("no_stop")
    if s is None or blockers and blockers[0] in ("no_profile", "deficit", "paper_only"):
        return _labelled(out)

    limits = s.limits
    dd = ctx.portfolio["drawdown"]
    if not dd["known"]:
        blockers.append("drawdown_unknown")
    elif dd["pct"] is not None and Decimal(str(dd["pct"])) >= limits.drawdown_freeze_pct * 100:
        blockers.append("drawdown_freeze")
    loss_left = monthly_loss_left(ctx)
    if loss_left <= 0:
        blockers.append("monthly_loss_reached")
    held = {p.symbol: p for p in ctx.portfolio["_raw"]["positions"]}
    if symbol not in held and len(held) >= limits.max_open_positions:
        blockers.append("max_positions")

    rt_pct, min_fee = (None, ZERO)
    if venue is not None:
        rt_pct, min_fee = round_trip_pct(venue)
        if rt_pct is None:
            blockers.append("fees_unknown")
    out["round_trip_fee_pct"] = str(rt_pct) if rt_pct is not None else None

    capital = crypto_capital(ctx)
    out["capital_eur"] = str(_m(capital))
    left = budget_left(ctx)
    approval = fund_svc.active_approval(db, ctx.user, symbol)
    extra = Decimal(approval.data["amount_eur"]) if approval else ZERO
    out["fund_extra_eur"] = str(extra) if approval else None
    if left + extra <= 0:
        blockers.append("budget_used")

    if blockers or entry_eur is None or stop_eur is None or rt_pct is None:
        return _labelled(out)

    entry, stop = Decimal(str(entry_eur)), Decimal(str(stop_eur))
    stop_pct = (entry - stop) / entry * 100
    out["stop_pct"] = float(round(stop_pct, 2))
    risk = min(_m(capital * limits.max_risk_per_position_pct), loss_left)
    out["risk_budget_eur"] = str(_m(risk))

    candidates: dict[str, Decimal] = {
        "risk": position_size_for_stop(risk, entry, stop, rt_pct, min_fee),
        "budget": _m(left + extra),
        "exposure": _m(s.exposure_headroom_eur),
    }
    asset_cost = held[symbol].cost if symbol in held else ZERO
    candidates["concentration"] = _m(max(ZERO, capital * MAX_ASSET_SHARE - asset_cost))

    hist = corr_svc.histories(db, [x for x in [coingecko_id, *(p.coingecko_id for p in held.values())] if x])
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
    fee_cost = amount * rt_pct / 100 + 2 * min_fee
    out["loss_at_stop_eur"] = str((amount * stop_pct / 100 + fee_cost).quantize(CENT))
    if amount < MIN_SENSIBLE_ORDER_EUR:
        warnings.append("small_order")
    if amount > 0 and fee_cost / amount * 100 > HEAVY_FEES_PCT:
        warnings.append("heavy_fees")
    if stop_pct < MIN_STOP_PCT:
        warnings.append("stop_too_close")
    if approval:
        warnings.append("uses_fund")
    return _labelled(out)


WARNING_EL = {
    "correlation_unknown": "Δεν ξέρουμε τη συσχέτιση με κάποιο νόμισμα που ήδη έχεις: μετράει ως «κινείται μαζί» (ασφαλής πλευρά).",
    "small_order": f"Πολύ μικρό ποσό (κάτω από €{MIN_SENSIBLE_ORDER_EUR}): οι ελάχιστες χρεώσεις και τα όρια παραγγελίας μπορεί να μην το επιτρέπουν.",
    "heavy_fees": f"Οι χρεώσεις ξεπερνούν το {HEAVY_FEES_PCT}% του ποσού: σε τόσο μικρή θέση τρώνε μεγάλο μέρος του κέρδους.",
    "stop_too_close": "Το stop είναι πολύ κοντά: ο θόρυβος της αγοράς μπορεί να το «χτυπήσει» χωρίς λόγο.",
    "uses_fund": "Περιλαμβάνει ποσό από το Ταμείο Ευκαιριών που ενέκρινες για αυτό το νόμισμα. Τα όρια ρίσκου δεν αλλάζουν.",
}


def _labelled(out: dict[str, Any]) -> dict[str, Any]:
    out["blockers_el"] = [BLOCKER_EL.get(b, b) for b in out["blockers"]]
    out["warnings_el"] = [WARNING_EL.get(w, w) for w in out["warnings"]]
    return out
