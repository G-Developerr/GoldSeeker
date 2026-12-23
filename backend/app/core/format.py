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


def coin_price(v: float | Decimal | str | None) -> str:
    """A coin's price or a price level: between 1 € and 10 € a cent is too coarse (1,2345 €, not 1,23 €)."""
    if v is None or not 1 <= abs(float(v)) < 10:
        return eur(v)
    whole, _, dec = f"{float(v):.4f}".partition(".")
    return f"{whole},{dec.rstrip('0').ljust(2, '0')} €"
