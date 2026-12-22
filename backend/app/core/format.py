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
        # Four significant digits, at least two decimals. Decimal never writes 3.34e-06.
        whole, _, dec = f"{Decimal(f'{f:.4g}'):f}".partition(".")
        s = f"{whole},{dec.rstrip('0').ljust(2, '0')}"
    return f"{s} €"
