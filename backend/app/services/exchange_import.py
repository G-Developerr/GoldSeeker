# ruff: noqa: E501
"""Trades from Binance and Kraken (CSV), read into the rows of services/revolut_import.py.

- Binance "Spot trade history", in its two public layouts. Kraken "Trades". Their times are UTC.
- A trade against a coin (SOL for USDT, SOL for BTC) is two movements: one coin comes, the other goes. Both are
  shown, both in euro at the market rate of that hour (Binance's public candles), and they are imported together:
  with only one of them the portfolio would keep coins that were spent. No rate, no import.
- A fee taken in a third coin (BNB) is a third movement: that coin left too.
- Trades against dollars or another state currency are refused: there is no exact free rate, so the owner writes them.
"""

from __future__ import annotations

import bisect
import csv
import io
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from app.core.db import utcnow
from app.providers.base import ProviderError
from app.providers.binance import Binance
from app.services.revolut_import import FIAT, HEADER_SCAN, MAX_ROWS, ImportFileError, Row

LEG = 1_000_000  # the other movements of line n are lines n + LEG and n + 2·LEG
MAX_RATE_REQUESTS = 60
HOUR = timedelta(hours=1)
INVERSE = {"USDT", "USDC"}  # Binance quotes these as EURUSDT, EURUSDC
STATE = FIAT | {"JPY", "CAD", "AUD", "TRY", "BRL", "UAH", "ZAR", "ARS", "AED"}
QUOTES = ("USDT", "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "EUR", "USD", "GBP", "CHF", "AUD", "CAD", "JPY", "TRY", "BRL", "BTC", "ETH", "BNB")
KRAKEN_NAMES = {"XBT": "BTC", "XDG": "DOGE"}
# Only these ever had an extra X in front; XAUT and XDCE are the real names of other coins.
KRAKEN_OLD = {"XXBT", "XETH", "XXRP", "XLTC", "XXLM", "XXMR", "XZEC", "XETC", "XREP", "XMLN", "XXDG"}

BINANCE = {"date(utc)", "pair", "side", "price", "executed", "amount", "fee"}
BINANCE_OLD = {"date(utc)", "market", "type", "price", "amount", "total", "fee", "fee coin"}
KRAKEN = {"txid", "pair", "time", "type", "price", "cost", "fee", "vol"}
WRONG = (  # (columns of another export of the same exchange, what to do)
    ({"refid", "asset", "balance"}, "Αυτό είναι το αρχείο «Ledgers» της Kraken. Διάλεξε «Trades» στην εξαγωγή."),
    ({"operation", "coin", "change"}, "Αυτό είναι το «Transaction History» της Binance. Χρειάζεται το «Trade History» από το Spot."),
)


@dataclass
class Trade:
    line: int
    side: str
    base: str
    quote: str
    quantity: Decimal
    price: Decimal  # in the quote currency
    total: Decimal
    fee: Decimal
    fee_coin: str
    at: datetime


Rates = Callable[[str, list[datetime]], dict[datetime, Decimal]]


def number(text: str) -> Decimal | None:
    """English numbers only, as both exchanges write them: 1,234.5"""
    t = text.strip()
    if not re.fullmatch(r"-?(\d+|\d{1,3}(,\d{3})+)(\.\d+)?([eE]-?\d{1,2})?", t):
        return None
    try:
        return Decimal(t.replace(",", ""))
    except InvalidOperation:
        return None


def _time(text: str) -> datetime | None:
    try:
        at = datetime.fromisoformat(text.strip())
    except ValueError:
        return None
    return at.replace(tzinfo=UTC) if at.tzinfo is None and re.match(r"\d{4}-\d\d-\d\d[ T]\d", text.strip()) else None


def _amount(text: str, coin: str) -> Decimal | None:
    return number(text.strip()[: -len(coin)]) if text.strip().upper().endswith(coin) else None


def _split_by_units(pair: str, executed: str, amount: str) -> tuple[str, str] | None:
    """The file proves the two coins itself: "0.5SOL" and "75EUR" of SOLEUR (also for 1INCH and the like)."""
    for i in range(1, len(pair)):
        base, quote = pair[:i], pair[i:]
        if _amount(executed, base) is not None and _amount(amount, quote) is not None:
            return base, quote
    return None


def _split_by_name(pair: str) -> tuple[str, str] | None:
    q = next((q for q in QUOTES if pair.endswith(q) and len(pair) > len(q)), None)
    return (pair[: -len(q)], q) if q else None


def _kraken_coin(name: str) -> str:
    if name in KRAKEN_OLD or (len(name) == 4 and name[0] == "Z" and name[1:] in STATE):
        name = name[1:]
    return KRAKEN_NAMES.get(name, name)


def _kraken_pair(pair: str) -> tuple[str, str] | None:
    if "/" in pair:
        a, _, b = pair.partition("/")
        return (_kraken_coin(a), _kraken_coin(b)) if a and b else None
    if re.fullmatch(r"X[A-Z]{3}[XZ][A-Z]{3}", pair):  # XXBTZEUR
        return _kraken_coin(pair[:4]), _kraken_coin(pair[4:])
    q = next((q for q in (*QUOTES, "XBT") if pair.endswith(q) and len(pair) > len(q)), None)
    return (_kraken_coin(pair[: -len(q)]), _kraken_coin(q)) if q else None


def _binance_row(line: int, c: dict[str, str]) -> Trade | str:
    pair = c["pair"].upper().replace("/", "")
    split = _split_by_units(pair, c["executed"], c["amount"])
    if split is None:
        return "bad_number"
    base, quote = split
    m = re.fullmatch(r"([\d.,]+(?:E-?\d+)?)\s*([A-Z0-9]*[A-Z][A-Z0-9]*)", c["fee"].strip().upper())
    coin = next((k for k in (base, quote, "BNB") if c["fee"].strip().upper().endswith(k)), m[2] if m else "")
    fee = _amount(c["fee"], coin) if coin else number(c["fee"])
    if not c["fee"].strip() or (not coin and fee != 0):
        return "missing_fee"
    return trade(line, c["side"], base, quote, _amount(c["executed"], base), number(c["price"]), _amount(c["amount"], quote), fee, coin or quote, c["date(utc)"])


def _binance_old_row(line: int, c: dict[str, str]) -> Trade | str:
    split = _split_by_name(c["market"].upper())
    if split is None:
        return "bad_symbol"
    if not c["fee"].strip() or not c["fee coin"].strip():
        return "missing_fee"
    return trade(line, c["type"], *split, number(c["amount"]), number(c["price"]), number(c["total"]), number(c["fee"]), c["fee coin"].strip().upper(), c["date(utc)"])


def _kraken_row(line: int, c: dict[str, str]) -> Trade | str:
    split = _kraken_pair(c["pair"].upper())
    if split is None:
        return "bad_symbol"
    if (margin := number(c.get("margin") or "0")) is None or margin != 0:
        return "margin"
    if not c["fee"].strip():
        return "missing_fee"
    return trade(line, c["type"], *split, number(c["vol"]), number(c["price"]), number(c["cost"]), number(c["fee"]), split[1], c["time"])


def trade(
    line: int, side: str, base: str, quote: str, qty: Decimal | None, price: Decimal | None, total: Decimal | None, fee: Decimal | None, fee_coin: str, when: str | datetime,
) -> Trade | str:  # fmt: skip
    side = side.strip().lower()
    if side not in ("buy", "sell"):
        return "unknown_type"
    if not all(re.fullmatch(r"[A-Z0-9._\-]{1,24}", s) for s in (base, quote, fee_coin)):
        return "bad_symbol"
    if base in STATE:
        return "fiat"
    if qty is None or price is None or total is None or fee is None or qty <= 0 or price <= 0 or total <= 0 or fee < 0:
        return "bad_number"
    if qty > Decimal("1e15") or not Decimal("1e-15") <= price <= Decimal("1e9"):
        return "bad_number"
    at = _time(when) if isinstance(when, str) else when
    if at is None or at.year < 2009:
        return "bad_date"
    if at > utcnow() + timedelta(minutes=5):
        return "future_date"
    if abs(qty * price - total) > max(total / 200, Decimal("0.02")):
        return "inconsistent"
    if quote in STATE and quote != "EUR":
        return "foreign_currency"
    return Trade(line, side, base, quote, qty, price, total, fee, fee_coin, at)


# ---------------------------------------------------------------- euro rates


def market_rates(binance: Binance, most: int = MAX_RATE_REQUESTS) -> Rates:
    """Price of a coin in euro in the hour of each trade, from Binance's public history."""
    asked = 0

    def rates(coin: str, times: list[datetime]) -> dict[datetime, Decimal]:
        nonlocal asked
        pair, inverse = (f"EUR{coin}", True) if coin in INVERSE else (f"{coin}EUR", False)
        found: dict[datetime, Decimal] = {}
        left = sorted({t.replace(minute=0, second=0, microsecond=0) for t in times})
        while left:
            if asked >= most:
                raise ImportFileError("Οι συναλλαγές χρειάζονται πάρα πολλές ισοτιμίες. Κάνε εξαγωγή για μικρότερο διάστημα.")
            asked += 1
            try:
                candles = binance.klines(pair, "1h", 1000, start=left[0], end=left[0] + 1000 * HOUR)
            except ProviderError:
                break
            for k in candles:
                price = Decimal(str(k.close))
                found[k.open_time] = 1 / price if inverse else price
            left = left[bisect.bisect_left(left, left[0] + 1000 * HOUR) :]
        return found

    return rates


def _hour(t: datetime) -> datetime:
    return t.replace(minute=0, second=0, microsecond=0)


def _movements(t: Trade, venue: str, text: str, eur: Callable[[str], Decimal | None]) -> list[Row]:
    """The trade as buys and sells in euro. Money in and money out agree to the cent."""

    def row(leg: int, kind: str, coin: str, qty: Decimal, price: Decimal, fee: Decimal) -> Row:
        r = Row(t.line + leg * LEG, text, coin, kind=kind, quantity=qty, executed_at=t.at, venue=venue, group=t.line, exchanged=t.quote != "EUR")
        r.price_eur, r.fee_eur = _clean(price), _clean(fee)
        return r

    def failed(reason: str) -> list[Row]:
        return [Row(t.line, text, t.base, kind=t.side, quantity=t.quantity, executed_at=t.at, venue=venue).fail(reason)]

    rate = Decimal(1) if t.quote == "EUR" else eur(t.quote)
    if rate is None:
        return failed("no_rate")
    unit = t.total / t.quantity * rate
    buy = t.side == "buy"
    if t.fee_coin == t.base:
        fee_rate = unit
    elif t.fee_coin == t.quote:
        fee_rate = rate
    else:
        found = eur(t.fee_coin) if t.fee and t.fee_coin not in STATE else Decimal(1) if t.fee_coin == "EUR" or not t.fee else None
        if found is None:
            return failed("no_rate")
        fee_rate = found
    fee_eur = t.fee * fee_rate
    qty = t.quantity
    if t.fee_coin == t.base:  # fewer coins came in, or more went out
        qty = t.quantity - t.fee if buy else t.quantity + t.fee
    if qty <= 0:
        return failed("bad_number")
    out = [row(0, t.side, t.base, qty, unit, fee_eur)]
    if t.quote != "EUR":
        other = t.total
        if t.fee_coin == t.quote:
            other = t.total + t.fee if buy else t.total - t.fee
        if other <= 0:
            return failed("bad_number")
        out.append(row(1, "sell" if buy else "buy", t.quote, other, rate, Decimal(0)))
    if t.fee and t.fee_coin not in (t.base, t.quote) and t.fee_coin not in STATE:
        out.append(row(2, "sell", t.fee_coin, t.fee, fee_rate, Decimal(0)))
    return out


def _clean(v: Decimal) -> Decimal:
    return Decimal(f"{v.quantize(Decimal('1e-12')).normalize():f}")


# ---------------------------------------------------------------- file

FORMATS = ((BINANCE, "binance", _binance_row), (BINANCE_OLD, "binance", _binance_old_row), (KRAKEN, "kraken", _kraken_row))


def _header(text: str) -> tuple[str, list[str], int] | None:
    """Delimiter, column names and the line of the header."""
    for n, line in enumerate(text.splitlines()[:HEADER_SCAN]):
        for delim in (",", ";", "\t"):
            names = [c.strip().strip('"').lower() for c in line.split(delim)]
            for columns, advice in WRONG:
                if columns <= set(names):
                    raise ImportFileError(advice)
            if any(columns <= set(names) for columns, *_ in FORMATS):
                return delim, names, n
    return None


def parse(text: str, rates: Rates) -> list[Row] | None:
    """None when this is not a file of Binance or Kraken."""
    head = _header(text)
    if head is None:
        return None
    delim, names, skip = head
    venue, read = next((v, f) for columns, v, f in FORMATS if columns <= set(names))
    lines = text.splitlines()[skip + 1 :]
    if len(lines) >= LEG:
        raise ImportFileError("Το αρχείο έχει πάρα πολλές γραμμές")
    results: list[tuple[int, dict[str, str], Trade | str]] = []
    try:
        for n, cells in enumerate(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim), skip + 2):
            if not any(c.strip() for c in cells):
                continue
            c = {k: (cells[i].strip() if i < len(cells) else "") for i, k in enumerate(names)}
            results.append((n, c, read(n, c)))
            if len(results) > MAX_ROWS:
                raise ImportFileError(f"Το αρχείο έχει πάνω από {MAX_ROWS} κινήσεις: κάνε εξαγωγή για μικρότερο διάστημα")
    except csv.Error as e:
        raise ImportFileError("Το CSV είναι κατεστραμμένο ή δεν διαβάζεται") from e

    said = [(n, (c.get("pair") or c.get("market") or "").upper()[:24], (c.get("side") or c.get("type") or "")[:10], t) for n, c, t in results]
    return rows_of(said, venue, rates)


def rows_of(trades: list[tuple[int, str, str, Trade | str]], venue: str, rates: Rates) -> list[Row]:
    """(line, pair, side as written, the trade or why it was refused) as movements in euro."""
    wanted: dict[str, list[datetime]] = defaultdict(list)
    for *_, t in trades:
        if isinstance(t, Trade):
            for coin in {t.quote, t.fee_coin} - {t.base, "EUR"} - STATE:
                if coin == t.quote or t.fee:
                    wanted[coin].append(t.at)
    found = {coin: rates(coin, times) for coin, times in wanted.items()}

    out: list[Row] = []
    for n, pair, kind, t in trades:
        if isinstance(t, str):
            out.append(Row(n, f"{kind} {pair}".strip(), pair, venue=venue).fail(t, "skipped" if t == "fiat" else "error"))
        else:
            at = _hour(t.at)
            out.extend(_movements(t, venue, pair, lambda coin, at=at: found.get(coin, {}).get(at)))  # type: ignore[misc]
    return out
