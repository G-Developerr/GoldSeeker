"""Capital protection profiles: hard limits enforced in code.

No AI agent, recommendation or "very confident" signal can raise these limits.
Only the owner can switch profiles, and only via an approved financial profile.
"""

from decimal import Decimal

from app.schemas.finance import ProtectionLimits, ProtectionProfileKey

PROFILES: dict[str, ProtectionLimits] = {
    "very_conservative": ProtectionLimits(
        key="very_conservative",
        contribution_pct_of_surplus=Decimal("0.20"),
        monthly_loss_pct_of_surplus=Decimal("0.02"),
        max_risk_per_position_pct=Decimal("0.01"),
        drawdown_freeze_pct=Decimal("0.08"),
        max_open_positions=3,
    ),
    "conservative": ProtectionLimits(
        key="conservative",
        contribution_pct_of_surplus=Decimal("0.30"),
        monthly_loss_pct_of_surplus=Decimal("0.03"),
        max_risk_per_position_pct=Decimal("0.015"),
        drawdown_freeze_pct=Decimal("0.10"),
        max_open_positions=5,
    ),
    "balanced": ProtectionLimits(
        key="balanced",
        contribution_pct_of_surplus=Decimal("0.40"),
        monthly_loss_pct_of_surplus=Decimal("0.05"),
        max_risk_per_position_pct=Decimal("0.02"),
        drawdown_freeze_pct=Decimal("0.15"),
        max_open_positions=7,
    ),
}

# Share of the monthly surplus that goes to the emergency reserve while it is being built.
RESERVE_BUILD_PCT = Decimal("0.50")


def get_limits(key: ProtectionProfileKey) -> ProtectionLimits:
    return PROFILES[key]
