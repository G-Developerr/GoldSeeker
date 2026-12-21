from decimal import Decimal as D

import pytest

from app.schemas.finance import ExpenseItem, FinancialProfile, IncomeItem, Liability, Objectives
from app.services.finance_engine import compute_summary, position_size_for_stop


def profile(income="800", expenses="300", savings="400", **obj) -> FinancialProfile:
    return FinancialProfile(
        income=[IncomeItem(label="Salary", monthly_amount=D(income))],
        expenses=[ExpenseItem(label="Living", monthly_amount=D(expenses))],
        emergency_savings=D(savings),
        objectives=Objectives(**obj),
    )


def test_build_reserve_phase_blocks_real_money():
    s = compute_summary(profile())
    assert s.disposable_income == D("500.00")
    assert s.emergency_target == D("900.00")  # 3 months x 300
    assert s.emergency_gap == D("500.00")
    assert s.phase == "build_reserve"
    assert s.reserve_contribution_monthly == D("250.00")  # 50% of surplus
    assert s.months_to_full_reserve == 2
    assert s.crypto_monthly_cap == D("0")
    assert s.real_money_allowed is False
    assert s.max_monthly_loss == D("0")
    assert s.savings_monthly == D("250.00")


def test_invest_phase_conservative_caps_at_30pct_of_surplus():
    s = compute_summary(profile(savings="900"))
    assert s.phase == "invest"
    assert s.crypto_monthly_cap == D("150.00")
    assert s.crypto_cap_reason == "protection_profile"
    assert s.max_monthly_loss == D("15.00")  # 3% of 500
    assert s.real_money_allowed is True
    assert s.savings_monthly == D("350.00")


def test_desired_above_cap_uses_cap_and_warns():
    s = compute_summary(profile(savings="900", desired_monthly_investment=D("300")))
    assert s.crypto_monthly_cap == D("150.00")
    assert any(w.code == "desired_above_cap" for w in s.warnings)


def test_desired_below_cap_is_respected():
    s = compute_summary(profile(savings="900", desired_monthly_investment=D("50")))
    assert s.crypto_monthly_cap == D("50.00")
    assert s.crypto_cap_reason == "owner_desired_amount"


def test_profiles_differ():
    vc = compute_summary(profile(savings="900", protection_profile="very_conservative"))
    bal = compute_summary(profile(savings="900", protection_profile="balanced"))
    assert vc.crypto_monthly_cap == D("100.00")
    assert bal.crypto_monthly_cap == D("200.00")
    assert vc.limits.max_risk_per_position_pct < bal.limits.max_risk_per_position_pct


def test_owner_max_loss_lower_than_profile_wins():
    s = compute_summary(profile(savings="900", max_acceptable_monthly_loss_eur=D("10")))
    assert s.max_monthly_loss == D("10.00")


def test_deficit_means_nothing_invested():
    s = compute_summary(profile(income="800", expenses="850", savings="5000"))
    assert s.phase == "deficit"
    assert s.crypto_monthly_cap == D("0")
    assert s.savings_monthly == D("0")
    assert any(w.code == "deficit" for w in s.warnings)


def test_no_income_is_critical():
    s = compute_summary(FinancialProfile())
    assert s.phase == "deficit"
    assert {w.code for w in s.warnings} >= {"no_income", "deficit"}


def test_debt_payments_reduce_surplus_and_raise_reserve():
    p = profile(savings="2000")
    p.liabilities.append(Liability(label="Loan", balance=D("1000"), monthly_payment=D("100")))
    s = compute_summary(p)
    assert s.disposable_income == D("400.00")
    assert s.emergency_target == D("1200.00")  # (300 + 100) x 3
    assert any(w.code == "has_debt" for w in s.warnings)


def test_non_essential_expenses_not_in_reserve_target():
    p = profile(savings="900")
    p.expenses.append(ExpenseItem(label="Netflix", monthly_amount=D("15"), essential=False))
    s = compute_summary(p)
    assert s.emergency_target == D("900.00")
    assert s.disposable_income == D("485.00")


def test_exposure_cap_limits_contribution():
    p = profile(savings="900", max_crypto_exposure_pct=D("10"))
    p.crypto_holdings_value = D("90")  # 90 / (900+90) ~ 9.09%; headroom = 0.1/0.9*900 - 90 = 10
    s = compute_summary(p)
    assert s.crypto_monthly_cap == D("10.00")
    assert s.crypto_cap_reason == "max_crypto_exposure"


def test_liquidity_needs_added_to_reserve():
    s = compute_summary(profile(savings="900", liquidity_needs_eur=D("200")))
    assert s.emergency_target == D("1100.00")
    assert s.phase == "build_reserve"


def test_position_size_respects_max_loss_with_fees():
    size = position_size_for_stop(D("4"), entry=D("100"), stop=D("95"), round_trip_fee_pct=D("0.2"))
    # loss fraction = 5% + 0.2% = 5.2% -> 4 / 0.052 = 76.92
    assert size == D("76.92")
    assert size * (D("0.05") + D("0.002")) <= D("4")


def test_position_size_rejects_bad_stop():
    with pytest.raises(ValueError):
        position_size_for_stop(D("4"), entry=D("100"), stop=D("100"), round_trip_fee_pct=D("0"))
