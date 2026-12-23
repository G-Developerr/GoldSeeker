"""Financial profile payload (stored encrypted) and computed summary."""

from __future__ import annotations

import re
from decimal import ROUND_DOWN, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

_MORE_THAN_2_DECIMALS = re.compile(r"\.\d{3,}$")


def _strict_money(v: object) -> object:
    """Refuse "1.200"-style input: in Greek that means 1200, never 1.20 €.

    Pydantic would otherwise normalise "1.200" to 1.2 and pass decimal_places=2.
    """
    if isinstance(v, str) and _MORE_THAN_2_DECIMALS.search(v.strip()):
        raise ValueError("Ποσό με περισσότερα από 2 δεκαδικά: γράψε π.χ. 1200 ή 1200,50")
    return v


Money = Annotated[Decimal, BeforeValidator(_strict_money)]
NonNeg = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)

# No default: a missing amount is unknown, and zero expenses would allow investing.
Amount = Field(ge=0, max_digits=14, decimal_places=2)

ProtectionProfileKey = Literal["very_conservative", "conservative", "balanced"]


class IncomeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=80)
    kind: Literal["salary", "freelance", "bonus", "other"] = "salary"
    monthly_amount: Money = Amount


class ExpenseItem(BaseModel):
    """Recurring monthly expense. Debt repayments go in `liabilities`, not here."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=80)
    category: Literal[
        "housing", "utilities", "food", "transport", "subscriptions", "family", "health", "other"
    ] = "other"
    monthly_amount: Money = Amount
    essential: bool = True


class Liability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=80)
    balance: Money = NonNeg
    monthly_payment: Money = NonNeg


class Objectives(BaseModel):
    model_config = ConfigDict(extra="forbid")
    desired_monthly_investment: Money | None = Field(default=None, ge=0, decimal_places=2)
    max_crypto_exposure_pct: Decimal = Field(default=Decimal("30"), gt=0, le=100)
    profit_target_eur: Money | None = Field(default=None, ge=0, decimal_places=2)
    profit_target_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    horizon: Literal["weeks", "months", "years"] = "months"
    protection_profile: ProtectionProfileKey = "conservative"
    max_acceptable_monthly_loss_eur: Money | None = Field(default=None, ge=0, decimal_places=2)
    emergency_reserve_months: int = Field(default=3, ge=1, le=24)
    # Extra cash that must always stay liquid, on top of the emergency reserve.
    liquidity_needs_eur: Money = NonNeg

    @field_validator("max_crypto_exposure_pct")
    @classmethod
    def _two_decimals(cls, v: Decimal) -> Decimal:
        """Rounded down, not refused: a profile saved earlier with more digits must still open."""
        return max(Decimal("0.01"), v.quantize(Decimal("0.01"), rounding=ROUND_DOWN))


class FinancialProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: Literal["EUR"] = "EUR"
    employment_status: str | None = Field(default=None, max_length=60)
    occupation: str | None = Field(default=None, max_length=80)
    income: list[IncomeItem] = Field(default_factory=list, max_length=30)
    expenses: list[ExpenseItem] = Field(default_factory=list, max_length=60)
    liabilities: list[Liability] = Field(default_factory=list, max_length=30)
    available_cash: Money = NonNeg
    emergency_savings: Money = NonNeg
    existing_investments: Money = NonNeg
    crypto_holdings_value: Money = NonNeg
    objectives: Objectives = Field(default_factory=Objectives)


class ActualExpense(BaseModel):
    """What was really paid. None = not written yet, which is not the same as zero."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=80)
    category: Literal[
        "housing", "utilities", "food", "transport", "subscriptions", "family", "health", "debt", "other"
    ] = "other"
    amount: Money | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)


class MonthActual(BaseModel):
    model_config = ConfigDict(extra="forbid")
    income: Money | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    expenses: list[ActualExpense] = Field(default_factory=list, max_length=100)


class Warning(BaseModel):
    code: str
    severity: Literal["info", "warning", "critical"]
    message_el: str
    message_en: str


class ProtectionLimits(BaseModel):
    key: ProtectionProfileKey
    contribution_pct_of_surplus: Decimal
    monthly_loss_pct_of_surplus: Decimal
    max_risk_per_position_pct: Decimal
    drawdown_freeze_pct: Decimal
    max_open_positions: int


class FinanceSummary(BaseModel):
    currency: Literal["EUR"] = "EUR"
    monthly_income: Money
    monthly_expenses: Money
    essential_expenses: Money
    monthly_debt_payments: Money
    disposable_income: Money
    emergency_target: Money
    emergency_savings: Money
    emergency_gap: Money
    phase: Literal["deficit", "build_reserve", "invest"]
    real_money_allowed: bool
    reserve_contribution_monthly: Money
    months_to_full_reserve: int | None
    crypto_monthly_cap: Money
    crypto_cap_reason: str
    savings_monthly: Money
    max_monthly_loss: Money
    crypto_exposure_pct: Decimal
    max_crypto_exposure_pct: Decimal
    exposure_headroom_eur: Money
    limits: ProtectionLimits
    warnings: list[Warning]
