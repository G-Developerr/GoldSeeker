"""Deterministic personal-finance calculations.

Pure functions, no I/O, no AI. Every number the dashboard shows about the
owner's capacity to invest comes from here and is covered by unit tests.

Principles (from the product spec):
- Never treat the whole surplus as investable.
- Never invest emergency savings, borrowed money or money for essentials.
- While the emergency reserve is incomplete, real-money crypto is 0 (paper trading only).
"""

from __future__ import annotations

import math
from decimal import ROUND_DOWN, Decimal

from app.schemas.finance import FinanceSummary, FinancialProfile, Warning
from app.services.protection import RESERVE_BUILD_PCT, get_limits

ZERO = Decimal("0")
CENT = Decimal("0.01")


def _money(v: Decimal) -> Decimal:
    """Round DOWN to cents: limits are always rounded in the safe direction."""
    return v.quantize(CENT, rounding=ROUND_DOWN)


def _warn(code: str, severity: str, el: str, en: str) -> Warning:
    return Warning(code=code, severity=severity, message_el=el, message_en=en)  # type: ignore[arg-type]


def compute_summary(p: FinancialProfile) -> FinanceSummary:
    o = p.objectives
    limits = get_limits(o.protection_profile)
    warnings: list[Warning] = []

    income = sum((i.monthly_amount for i in p.income), ZERO)
    expenses = sum((e.monthly_amount for e in p.expenses), ZERO)
    essential = sum((e.monthly_amount for e in p.expenses if e.essential), ZERO)
    debt_payments = sum((li.monthly_payment for li in p.liabilities), ZERO)
    debt_balance = sum((li.balance for li in p.liabilities), ZERO)

    disposable = income - expenses - debt_payments

    emergency_target = (essential + debt_payments) * o.emergency_reserve_months + o.liquidity_needs_eur
    emergency_gap = max(ZERO, emergency_target - p.emergency_savings)

    # Exposure: crypto / (crypto + other liquid assets). Liabilities are not netted out
    # here; they are handled by the debt warning below.
    non_crypto = p.available_cash + p.emergency_savings + p.existing_investments
    total_assets = non_crypto + p.crypto_holdings_value
    exposure_pct = (
        (p.crypto_holdings_value / total_assets * 100) if total_assets > 0 else ZERO
    )
    max_exp = o.max_crypto_exposure_pct / 100
    if max_exp >= 1:
        headroom = Decimal("Infinity")
    else:
        headroom = max(
            ZERO, (max_exp * non_crypto - (1 - max_exp) * p.crypto_holdings_value) / (1 - max_exp)
        )

    reserve_contrib = ZERO
    months_to_reserve: int | None = None
    crypto_cap = ZERO
    max_loss = ZERO

    if income <= 0:
        warnings.append(
            _warn(
                "no_income",
                "critical",
                "Δεν έχει καταχωρηθεί εισόδημα. Καμία επένδυση δεν προτείνεται.",
                "No income recorded. No investment is suggested.",
            )
        )

    if disposable <= 0:
        phase = "deficit"
        cap_reason = "no_surplus"
        warnings.append(
            _warn(
                "deficit",
                "critical",
                "Τα έξοδα καλύπτουν ή ξεπερνούν το εισόδημα. Δεν επενδύουμε τίποτα.",
                "Expenses meet or exceed income. Nothing should be invested.",
            )
        )
    elif emergency_gap > 0:
        phase = "build_reserve"
        cap_reason = "emergency_reserve_incomplete"
        reserve_contrib = _money(min(emergency_gap, disposable * RESERVE_BUILD_PCT))
        months_to_reserve = math.ceil(emergency_gap / reserve_contrib) if reserve_contrib else None
        warnings.append(
            _warn(
                "build_reserve",
                "info",
                "Πρώτα συμπληρώνουμε το αποθεματικό έκτακτης ανάγκης. "
                "Μέχρι τότε μόνο paper trading.",
                "Emergency reserve comes first. Paper trading only until it is complete.",
            )
        )
    else:
        phase = "invest"
        surplus_cap = disposable * limits.contribution_pct_of_surplus
        crypto_cap = surplus_cap
        cap_reason = "protection_profile"
        if o.desired_monthly_investment is not None and o.desired_monthly_investment < crypto_cap:
            crypto_cap = o.desired_monthly_investment
            cap_reason = "owner_desired_amount"
        if headroom < crypto_cap:
            crypto_cap = headroom
            cap_reason = "max_crypto_exposure"
        crypto_cap = _money(max(ZERO, crypto_cap))

        max_loss = disposable * limits.monthly_loss_pct_of_surplus
        if o.max_acceptable_monthly_loss_eur is not None:
            max_loss = min(max_loss, o.max_acceptable_monthly_loss_eur)
        max_loss = _money(max_loss)

        if (
            o.desired_monthly_investment is not None
            and o.desired_monthly_investment > surplus_cap
        ):
            warnings.append(
                _warn(
                    "desired_above_cap",
                    "warning",
                    "Το ποσό που θέλεις να επενδύεις ξεπερνά το όριο προστασίας. "
                    "Χρησιμοποιείται το όριο.",
                    "Your desired monthly amount exceeds the protection limit; the limit applies.",
                )
            )

    if debt_balance > 0:
        warnings.append(
            _warn(
                "has_debt",
                "warning",
                "Υπάρχουν οφειλές. Η αποπληρωμή τους είναι συχνά η πιο σίγουρη «απόδοση».",
                "You have debts. Repaying them is often the most certain 'return'.",
            )
        )
    if exposure_pct > o.max_crypto_exposure_pct:
        warnings.append(
            _warn(
                "exposure_exceeded",
                "warning",
                "Η έκθεση σε κρυπτό ξεπερνά το μέγιστο που όρισες.",
                "Crypto exposure is above your configured maximum.",
            )
        )

    savings = disposable - reserve_contrib - crypto_cap if disposable > 0 else ZERO

    return FinanceSummary(
        monthly_income=_money(income),
        monthly_expenses=_money(expenses),
        essential_expenses=_money(essential),
        monthly_debt_payments=_money(debt_payments),
        disposable_income=_money(disposable),
        emergency_target=_money(emergency_target),
        emergency_savings=_money(p.emergency_savings),
        emergency_gap=_money(emergency_gap),
        phase=phase,  # type: ignore[arg-type]
        real_money_allowed=phase == "invest" and crypto_cap > 0,
        reserve_contribution_monthly=reserve_contrib,
        months_to_full_reserve=months_to_reserve,
        crypto_monthly_cap=crypto_cap,
        crypto_cap_reason=cap_reason,
        savings_monthly=_money(savings),
        max_monthly_loss=max_loss,
        crypto_exposure_pct=exposure_pct.quantize(Decimal("0.01")),
        max_crypto_exposure_pct=o.max_crypto_exposure_pct,
        exposure_headroom_eur=_money(headroom) if headroom.is_finite() else Decimal("999999999"),
        limits=limits,
        warnings=warnings,
    )


def max_position_risk_eur(crypto_capital: Decimal, risk_pct: Decimal) -> Decimal:
    """Maximum euros a single position may lose (stop-loss distance x size)."""
    return _money(max(ZERO, crypto_capital) * risk_pct)


def position_size_for_stop(
    max_loss_eur: Decimal,
    entry: Decimal,
    stop: Decimal,
    round_trip_fee_pct: Decimal,
    min_fee_eur: Decimal = Decimal("0"),
) -> Decimal:
    """Position size (EUR) such that hitting the stop loses at most `max_loss_eur`, fees included.

    loss_fraction = (entry - stop) / entry + fees. With a minimum fee per trade, both
    minimum fees are also set aside up front (buy + sell), which can only make the size
    smaller: size = (max_loss - 2 * min_fee) / loss_fraction, never below 0.
    """
    if entry <= 0 or stop <= 0 or stop >= entry:
        raise ValueError("Το stop πρέπει να είναι θετικό και κάτω από την τιμή εισόδου")
    if min_fee_eur < 0:
        raise ValueError("Η ελάχιστη χρέωση δεν μπορεί να είναι αρνητική")
    budget = max_loss_eur - 2 * min_fee_eur
    if budget <= 0:
        return _money(Decimal("0"))  # fixed fees alone would exceed the allowed loss
    loss_fraction = (entry - stop) / entry + round_trip_fee_pct / 100
    return _money(budget / loss_fraction)
