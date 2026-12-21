"""Greek number formatting for text the app writes itself (notifications, report lines)."""

from __future__ import annotations

from decimal import Decimal


def eur(v: float | Decimal | str | None) -> str:
    """41834.5 -> "41.834,50 €"; small prices keep their precision (0,0001234 €)."""
    if v is None:
        return "άγνωστη"
    f = float(v)
    if abs(f) >= 1:
        s = f"{f:,.2f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    else:
        s = f"{f:.6g}".replace(".", ",")
    return f"{s} €"
