from decimal import Decimal as D

import pytest

from app.schemas.finance import ExpenseItem, FinancialProfile, IncomeItem, Liability, Objectives
from app.services.finance_engine import compute_summary, position_size_for_stop


def profile(income="2000", expenses="750", savings="1000", **obj) -> FinancialProfile:
    return FinancialProfile(
        income=[IncomeItem(label="Salary", monthly_amount=D(income))],
        expenses=[ExpenseItem(label="Living", monthly_amount=D(expenses))],
        emergency_savings=D(savings),
        objectives=Objectives(**obj),
    )


def test_build_reserve_phase_blocks_real_money():
    s = compute_summary(profile())
    assert s.disposable_income == D("1250.00")
    assert s.emergency_target == D("2250.00")  # 3 months x 750
    assert s.emergency_gap == D("1250.00")
    assert s.phase == "build_reserve"
    assert s.reserve_contribution_monthly == D("625.00")  # 50% of surplus
    assert s.months_to_full_reserve == 2
    assert s.crypto_monthly_cap == D("0")
    assert s.real_money_allowed is False
    assert s.max_monthly_loss == D("0")
    assert s.savings_monthly == D("625.00")


def test_invest_phase_conservative_caps_at_30pct_of_surplus():
    s = compute_summary(profile(savings="2250"))
    assert s.phase == "invest"
    assert s.crypto_monthly_cap == D("375.00")
    assert s.crypto_cap_reason == "protection_profile"
    assert s.max_monthly_loss == D("37.50")  # 3% of 1250
    assert s.real_money_allowed is True
    assert s.savings_monthly == D("875.00")


def test_desired_above_cap_uses_cap_and_warns():
    s = compute_summary(profile(savings="2250", desired_monthly_investment=D("750")))
    assert s.crypto_monthly_cap == D("375.00")
    assert any(w.code == "desired_above_cap" for w in s.warnings)


def test_desired_below_cap_is_respected():
    s = compute_summary(profile(savings="2250", desired_monthly_investment=D("50")))
    assert s.crypto_monthly_cap == D("50.00")
    assert s.crypto_cap_reason == "owner_desired_amount"


def test_profiles_differ():
    vc = compute_summary(profile(savings="2250", protection_profile="very_conservative"))
    bal = compute_summary(profile(savings="2250", protection_profile="balanced"))
    assert vc.crypto_monthly_cap == D("250.00")
    assert bal.crypto_monthly_cap == D("500.00")
    assert vc.limits.max_risk_per_position_pct < bal.limits.max_risk_per_position_pct


def test_owner_max_loss_lower_than_profile_wins():
    s = compute_summary(profile(savings="2250", max_acceptable_monthly_loss_eur=D("10")))
    assert s.max_monthly_loss == D("10.00")


def test_deficit_means_nothing_invested():
    s = compute_summary(profile(income="2000", expenses="2125", savings="5000"))
    assert s.phase == "deficit"
    assert s.crypto_monthly_cap == D("0")
    assert s.savings_monthly == D("0")
    assert any(w.code == "deficit" for w in s.warnings)


def test_no_income_is_critical():
    s = compute_summary(FinancialProfile())
    assert s.phase == "deficit"
    assert {w.code for w in s.warnings} >= {"no_income", "deficit"}


def test_debt_payments_reduce_surplus_and_raise_reserve():
    p = profile(savings="5000")
    p.liabilities.append(Liability(label="Loan", balance=D("2500"), monthly_payment=D("250")))
    s = compute_summary(p)
    assert s.disposable_income == D("1000.00")
    assert s.emergency_target == D("3000.00")  # (750 + 250) x 3
    assert any(w.code == "has_debt" for w in s.warnings)


def test_non_essential_expenses_not_in_reserve_target():
    p = profile(savings="2250")
    p.expenses.append(ExpenseItem(label="Netflix", monthly_amount=D("15"), essential=False))
    s = compute_summary(p)
    assert s.emergency_target == D("2250.00")
    assert s.disposable_income == D("1235.00")


def test_exposure_cap_limits_contribution():
    p = profile(savings="2250", max_crypto_exposure_pct=D("10"))
    p.crypto_holdings_value = D("225")  # 225 / (2250+225) ~ 9.09%; headroom = 0.1/0.9*2250 - 225 = 25
    s = compute_summary(p)
    assert s.crypto_monthly_cap == D("25.00")
    assert s.crypto_cap_reason == "max_crypto_exposure"


def test_liquidity_needs_added_to_reserve():
    s = compute_summary(profile(savings="2250", liquidity_needs_eur=D("500")))
    assert s.emergency_target == D("2750.00")
    assert s.phase == "build_reserve"


def test_position_size_respects_max_loss_with_fees():
    size = position_size_for_stop(D("4"), entry=D("100"), stop=D("95"), round_trip_fee_pct=D("0.2"))
    # loss fraction = 5% + 0.2% = 5.2% -> 4 / 0.052 = 76.92
    assert size == D("76.92")
    assert size * (D("0.05") + D("0.002")) <= D("4")


def test_position_size_rejects_bad_stop():
    with pytest.raises(ValueError):
        position_size_for_stop(D("4"), entry=D("100"), stop=D("100"), round_trip_fee_pct=D("0"))


def test_position_size_accounts_for_minimum_fees():
    # 20 € max loss, 5 % stop, 1.49 % per side, 0.99 € minimum fee per trade.
    size = position_size_for_stop(
        D("20"), entry=D("100"), stop=D("95"), round_trip_fee_pct=D("2.98"), min_fee_eur=D("0.99")
    )
    worst = size * D("0.05") + 2 * max(size * D("0.0149"), D("0.99"))
    assert worst <= D("20")
    assert position_size_for_stop(D("1.5"), D("100"), D("95"), D("0"), min_fee_eur=D("0.99")) == D("0")
