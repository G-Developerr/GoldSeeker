# ruff: noqa: E501
"""Import buys and sells from a CSV into the portfolio: the Revolut X account statement (read here), or the
trades of Binance and Kraken (services/exchange_import.py). The file itself shows which one it is.

Revolut publishes no specification: the format below comes from public samples and open-source
parsers (docs/REVOLUT_IMPORT.md). Header: Symbol, Type, Quantity, Price, Value, Fees, Date. The file
follows the language of the Revolut app, so numbers, months and types may be localised; English and
Greek are understood. Anything not understood is shown to the owner with the reason and is never
imported or guessed: an unknown type, an ambiguous number or date, a missing fee, a currency other
than the euro.

- Only buys and sells are imported. Transfers, staking and rewards are listed as skipped.
- Dates have no time zone in the file: they are read as Europe/Athens.
- The file has no row id. A row is a duplicate when the portfolio already has the same coin, side and
  quantity within a minute; each recorded transaction can match one row only, so two equal fills in
  the same file are both kept.
- Nothing is stored between preview and import: the browser sends the file again with the chosen
  lines. The file may carry the holder's name and address, so its text is never logged. It is kept,
  encrypted, only when the owner asks for it as proof of the purchases (services/proofs.py).
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.locks import money_lock
from app.core.timeutil import athens_to_utc
from app.models import AssetAssessment, PortfolioTransaction, User, Venue
from app.providers.binance import Binance
from app.services import audit, journal
from app.services import portfolio as port

VENUE_KEY = "revolut_x"
VENUE_EL = {"revolut_x": "Revolut X", "binance": "Binance", "kraken": "Kraken"}
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
HEADER_SCAN = 40  # lines: the statement may start with the holder's details
ZERO = Decimal("0")

COLUMNS = {
    "symbol": {"symbol", "συμβολο"},
    "type": {"type", "τυπος"},
    "quantity": {"quantity", "ποσοτητα"},
    "price": {"price", "τιμη"},
    "value": {"value", "αξια"},
    "fees": {"fees", "fee", "χρεωσεις", "χρεωση", "προμηθειες", "προμηθεια", "τελη"},
    "date": {"date", "ημερομηνια"},
}
BUY, SELL = {"buy", "αγορα"}, {"sell", "πωληση"}
SKIP_TYPES = {
    "send": "transfer", "αποστολη": "transfer", "receive": "transfer", "ληψη": "transfer", "παραλαβη": "transfer",
    "stake": "staking", "unstake": "staking",
    "staking reward": "reward", "learn reward": "reward", "reward": "reward",
    "other": "other", "αλλο": "other",
}
FIAT = {"EUR", "USD", "GBP", "CHF", "PLN", "SEK", "NOK", "DKK", "CZK", "RON", "HUF", "BGN"}
CURRENCIES = {"€": "EUR", "$": "USD", "£": "GBP", "ZŁ": "PLN", "US$": "USD"}
MONTHS = (
    ("jan", "ιαν"), ("feb", "φεβ"), ("mar", "μαρ"), ("apr", "απρ"), ("may", "μαι"), ("jun", "ιουν"),
    ("jul", "ιουλ"), ("aug", "αυγ"), ("sep", "σεπ"), ("oct", "οκτ"), ("nov", "νοε"), ("dec", "δεκ"),
)
REASON_EL = {
    "duplicate": "Υπάρχει ήδη στο χαρτοφυλάκιο",
    "possible_duplicate": "Μοιάζει με κίνηση που έχεις ήδη γράψει: διάλεξέ την μόνο αν είναι άλλη",
    "transfer": "Μεταφορά νομισμάτων: δεν είναι αγορά ή πώληση",
    "staking": "Staking: δεν είναι αγορά ή πώληση",
    "reward": "Ανταμοιβή: δεν είναι αγορά",
    "other": "Κατάθεση, ανάληψη ή άλλη κίνηση μετρητών",
    "fiat": "Κίνηση μετρητών, όχι κρυπτονομίσματος",
    "unknown_type": "Άγνωστο είδος κίνησης",
    "bad_symbol": "Μη έγκυρο σύμβολο νομίσματος",
    "bad_number": "Δεν διαβάζεται με βεβαιότητα κάποιος αριθμός",
    "bad_date": "Δεν διαβάζεται με βεβαιότητα η ημερομηνία ή η ώρα",
    "future_date": "Η ημερομηνία είναι στο μέλλον",
    "missing_fee": "Λείπει η χρέωση: γράψε την κίνηση με το χέρι",
    "foreign_currency": "Τα ποσά δεν είναι σε ευρώ: γράψε την κίνηση με το χέρι, με το ποσό σε ευρώ",
    "unknown_currency": "Δεν φαίνεται το νόμισμα των ποσών",
    "no_rate": "Δεν βρέθηκε ισοτιμία σε ευρώ για εκείνη την ώρα. Δοκίμασε ξανά αργότερα ή γράψε την κίνηση με το χέρι",
    "no_fee_given": "Το Revolut X δεν έδωσε τη χρέωση. Δες την εκεί και γράψε την κίνηση με το χέρι",
    "margin": "Συναλλαγή με μόχλευση (margin): δεν μπαίνει στο χαρτοφυλάκιο",
    "inconsistent": "Ποσότητα × τιμή δεν συμφωνεί με την αξία",
    "oversell": "Πουλάς περισσότερα από όσα ξέρει η εφαρμογή (ίσως ήρθαν από μεταφορά ή staking): καταχώρισε πρώτα πώς τα απέκτησες",
}


class ImportFileError(ValueError):
    pass


@dataclass
class Row:
    line: int
    type_text: str
    symbol: str
    status: str = "new"  # new | possible_duplicate | duplicate | skipped | error
    reason: str | None = None
    kind: str | None = None
    quantity: Decimal | None = None
    price_eur: Decimal | None = None
    fee_eur: Decimal | None = None
    executed_at: datetime | None = None
    coingecko_id: str | None = None
    name: str | None = None
    venue: str = VENUE_KEY
    group: int | None = None  # movements of one trade: they go in together
    exchanged: bool = False  # paid with a coin, not with euro
    ref: str | None = None  # the exchange's own number of the order, when it gave one

    def fail(self, reason: str, status: str = "error") -> Row:
        self.status, self.reason = status, reason
        return self

    def tx(self, tx_id: int) -> port.Tx:
        assert self.kind and self.quantity is not None and self.price_eur is not None
        assert self.fee_eur is not None and self.executed_at is not None
        return port.Tx(tx_id, self.kind, self.symbol, self.coingecko_id, self.venue, self.executed_at, self.quantity, self.price_eur, self.fee_eur, None, False, self.kind == "buy" and self.exchanged)


# ---------------------------------------------------------------- text, numbers, dates


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s.strip().lower())
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c)))


NUMBER = re.compile(r"[-−]?\d[\d.,'’\s]*")


def split_amount(raw: str) -> tuple[str, str]:
    """("€35,761.54") -> ("35,761.54", "EUR"). The currency is "" when none is shown."""
    text = re.sub(r"[\u00a0\u202f\u2009]", " ", raw).strip()
    m = NUMBER.search(text)
    if not m:
        return "", ""
    cur = (text[: m.start()] + text[m.end() :]).strip().upper()
    return re.sub(r"[\s'’]", "", m.group()).replace("−", "-"), CURRENCIES.get(cur, cur)


def own_separator(num: str) -> str | None:
    """The decimal separator this number proves by itself. None: nothing to prove, or ambiguous."""
    dots, commas = num.count("."), num.count(",")
    if dots and commas:
        return "." if num.rfind(".") > num.rfind(",") else ","
    if not dots and not commas:
        return None
    sep, other = (".", ",") if dots else (",", ".")
    if dots + commas > 1:
        return other  # repeated: a thousands separator
    whole, frac = num.lstrip("-").split(sep)
    return sep if len(frac) != 3 or whole in ("", "0") or len(whole) > 3 else None


def parse_number(num: str, file_sep: str | None) -> Decimal | None:
    if not num:
        return None
    if "." in num or "," in num:
        sep = own_separator(num) or file_sep
        if sep is None:
            return None  # "1,234" with no other evidence in the file
        num = num.replace("," if sep == "." else ".", "").replace(sep, ".")
    try:
        return Decimal(num)
    except InvalidOperation:
        return None


TIME = r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([a-zα-ω.]{2,5})?$"
DATES = (
    (re.compile(r"^(\d{4})-(\d{2})-(\d{2})[t ,]+" + TIME), "ymd"),
    (re.compile(r"^(\d{1,2})\.? ([a-zα-ω]+)\.? (\d{4}),? " + TIME), "dMy"),
    (re.compile(r"^([a-zα-ω]+)\.? (\d{1,2}),? (\d{4}),? " + TIME), "Mdy"),
    (re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}),? " + TIME), "num"),
)


def _month(word: str) -> int | None:
    return next((i for i, names in enumerate(MONTHS, 1) if word.startswith(names)), None)


def parse_date(raw: str, day_first: bool | None) -> datetime | None:
    """Naive local time, or None when anything about it is uncertain."""
    text = _norm(raw)
    for rx, order in DATES:
        m = rx.match(text)
        if not m:
            continue
        a, b, c, hh, mm, ss, half = m.groups()
        if order == "ymd":
            y, mo, d = int(a), int(b), int(c)
        elif order == "dMy":
            y, mo, d = int(c), _month(b) or 0, int(a)
        elif order == "Mdy":
            y, mo, d = int(c), _month(a) or 0, int(b)
        elif day_first is None:
            return None
        else:
            y, (d, mo) = int(c), (int(a), int(b)) if day_first else (int(b), int(a))
        h = int(hh)
        if half:
            half = half.replace(".", "")
            if half not in ("am", "pm", "πμ", "μμ") or not 1 <= h <= 12:
                return None
            h = h % 12 + (12 if half in ("pm", "μμ") else 0)
        try:
            return datetime(y, mo, d, h, int(mm), int(ss or 0))
        except ValueError:
            return None
    return None


def _day_first(dates: list[str], greek: bool) -> bool | None:
    """Order of all-number dates, from the file itself: a first or second part above 12 proves it."""
    first = second = False
    for raw in dates:
        m = DATES[3][0].match(_norm(raw))
        if m:
            first, second = first or int(m[1]) > 12, second or int(m[2]) > 12
    if first and second:
        return None
    return True if first or (greek and not second) else False if second else None


# ---------------------------------------------------------------- file


def _decode(raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise ImportFileError("Το αρχείο είναι πολύ μεγάλο (όριο 2 MB)")
    if raw[:4] == b"PK\x03\x04" or raw[:4] == b"\xd0\xcf\x11\xe0":
        raise ImportFileError("Αυτό είναι αρχείο Excel. Άνοιξέ το, κάνε «Αποθήκευση ως» CSV (UTF-8) και διάλεξε το νέο αρχείο.")
    if raw[:4] == b"%PDF":
        raise ImportFileError("Αυτό είναι PDF. Στο Revolut X διάλεξε εξαγωγή σε Excel / CSV.")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "cp1253")
    for enc in encodings:
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text
    raise ImportFileError("Το αρχείο δεν είναι κείμενο CSV")


def _table(text: str) -> tuple[dict[str, int], list[tuple[int, list[str]]]]:
    """Column positions and the data rows with their line numbers."""
    for delim in (",", ";", "\t"):
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        cols: dict[str, int] | None = None
        rows: list[tuple[int, list[str]]] = []
        try:
            for i, cells in enumerate(reader):
                if cols is None:
                    if i >= HEADER_SCAN:
                        break
                    found = {k: next((n for n, c in enumerate(cells) if _norm(c) in names), None) for k, names in COLUMNS.items()}
                    if all(v is not None for v in found.values()):
                        cols = {k: v for k, v in found.items() if v is not None}
                    continue
                if any(c.strip() for c in cells):
                    rows.append((reader.line_num, cells))
                    if len(rows) > MAX_ROWS:
                        raise ImportFileError(f"Το αρχείο έχει πάνω από {MAX_ROWS} κινήσεις: κάνε εξαγωγή για μικρότερο διάστημα")
        except csv.Error as e:
            raise ImportFileError("Το CSV είναι κατεστραμμένο ή δεν διαβάζεται") from e
        if cols is not None:
            return cols, rows
    if "started date" in text[:2000].lower():
        raise ImportFileError("Αυτό είναι το αντίγραφο της εφαρμογής Revolut (τράπεζα). Χρειάζεται το αντίγραφο από το Revolut X.")
    raise ImportFileError(
        "Δεν βρέθηκαν οι στήλες του Revolut X (Symbol, Type, Quantity, Price, Value, Fees, Date), ούτε των Binance και Kraken. "
        "Αν η εφαρμογή Revolut X είναι σε άλλη γλώσσα, βάλε τη στα αγγλικά και κάνε ξανά εξαγωγή."
    )


def _type_key(raw: str) -> str:
    return _norm(re.split(r"\s[—–-]\s", raw)[0])  # "Buy — Revolut X"


def _price(qty: Decimal, price: Decimal | None, value: Decimal | None, fee: Decimal) -> Decimal | None:
    """Price per unit, from the less rounded of price and value / quantity. None if they disagree."""
    if price is None or price <= 0:
        return value / qty if value is not None and value > 0 else None
    if value is None or value <= 0:
        return price
    unit = Decimal(1).scaleb(int(price.as_tuple().exponent))
    gap = abs(qty * price - value)
    slack = qty * unit + Decimal("0.02")
    if gap > slack:
        # Some exports show the value with the fee in it: then the price is the clean figure.
        return price if fee > 0 and abs(gap - fee) <= slack else None
    return price if unit / price <= Decimal("0.01") / value else value / qty


def parse(raw: bytes) -> list[Row]:
    return _parse_text(_decode(raw))


def _parse_text(text: str) -> list[Row]:
    cols, data = _table(text)
    width = max(cols.values())
    cells = [(line, {k: (c[i].strip() if i < len(c) else "") for k, i in cols.items()}) for line, c in data if len(c) > width // 2]
    seps = {own_separator(split_amount(c[k])[0]) for _, c in cells for k in ("quantity", "price", "value", "fees")} - {None}
    file_sep = seps.pop() if len(seps) == 1 else None
    greek = any(re.search(r"[α-ω]", _norm(c["type"])) for _, c in cells)
    day_first = _day_first([c["date"] for _, c in cells], greek)
    limit = utcnow() + timedelta(minutes=5)

    out = []
    for line, c in cells:
        r = Row(line, c["type"][:40], c["symbol"].upper()[:24])
        out.append(r)
        t = _type_key(c["type"])
        if t in SKIP_TYPES:
            r.fail(SKIP_TYPES[t], "skipped")
            continue
        if t not in BUY | SELL:
            r.fail("unknown_type")
            continue
        r.kind = "buy" if t in BUY else "sell"
        if not re.fullmatch(r"[A-Z0-9._\-]{1,24}", r.symbol):
            r.fail("bad_symbol")
            continue
        if r.symbol in FIAT:
            r.fail("fiat", "skipped")
            continue
        local = parse_date(c["date"], day_first)
        if local is None or local.year < 2009:
            r.fail("bad_date")
            continue
        r.executed_at = athens_to_utc(local)
        if r.executed_at > limit:
            r.fail("future_date")
            continue
        q_text, q_unit = split_amount(c["quantity"])
        qty = parse_number(q_text, file_sep)
        if qty is None or qty == 0 or q_unit not in ("", r.symbol):
            r.fail("bad_number")
            continue
        r.quantity = abs(qty)  # some exports show sells as negative
        parts = {k: split_amount(c[k]) for k in ("price", "value", "fees")}
        nums = {k: parse_number(n, file_sep) for k, (n, _) in parts.items()}
        if any(c[k] and nums[k] is None for k in parts) or (nums["price"] is None and nums["value"] is None):
            r.fail("bad_number")
            continue
        if nums["fees"] is None:
            r.fail("missing_fee")
            continue
        money = {k: abs(v) for k, v in nums.items() if v is not None}
        currencies = {parts[k][1] for k, v in money.items() if v != 0}
        if currencies != {"EUR"}:
            r.fail("unknown_currency" if "" in currencies or not currencies else "foreign_currency")
            continue
        price = _price(r.quantity, money.get("price"), money.get("value"), money["fees"])
        if price is None:
            r.fail("inconsistent")
            continue
        if r.quantity > Decimal("1e15") or not Decimal("1e-12") <= price <= Decimal("1e9") or money["fees"] > Decimal("1e7"):
            r.fail("bad_number")
            continue
        r.price_eur, r.fee_eur = Decimal(f"{price.quantize(Decimal('1e-12')).normalize():f}"), money["fees"]
    return out


# ---------------------------------------------------------------- against the portfolio


def _order(r: Row) -> tuple[datetime, bool, int]:
    assert r.executed_at is not None
    return r.executed_at, r.kind == "sell", r.line  # a buy and a sell in the same second: the buy first


def _duplicates(rows: list[Row], existing: list[port.Tx]) -> None:
    left = list(existing)
    for exact in (True, False):
        for r in rows:
            if r.status != "new" or r.quantity is None or r.executed_at is None:
                continue
            for t in left:
                if t.symbol != r.symbol or t.kind != r.kind or (r.ref and t.ref):  # two known orders: compared by number
                    continue
                apart, diff = abs(t.executed_at - r.executed_at), abs(t.quantity - r.quantity)
                if exact and apart < timedelta(minutes=1) and diff <= port.QTY_EPS:
                    r.fail("duplicate", "duplicate")
                elif not exact and apart <= timedelta(hours=12) and diff <= r.quantity / 100:
                    r.fail("possible_duplicate", "possible_duplicate")
                else:
                    continue
                left.remove(t)
                break
    _sums(rows, left)


def _sums(rows: list[Row], left: list[port.Tx]) -> None:
    """One order of the exchange written here as its parts, or several orders written here as one purchase."""
    near = timedelta(hours=12)
    for r in rows:
        if r.status != "new" or not r.ref or r.quantity is None or r.executed_at is None:
            continue
        at = r.executed_at
        parts = sorted((t for t in left if t.symbol == r.symbol and t.kind == r.kind and not t.ref and abs(t.executed_at - at) <= near), key=lambda t: (t.executed_at, t.id))
        if hit := _run([t.quantity for t in parts], r.quantity):
            r.fail("possible_duplicate", "possible_duplicate")
            for t in parts[slice(*hit)]:
                left.remove(t)
    for t in left:
        if t.ref:
            continue
        mine = sorted((r for r in rows if r.status == "new" and r.ref and r.quantity and r.executed_at and r.symbol == t.symbol and r.kind == t.kind and abs(t.executed_at - r.executed_at) <= near), key=_order)
        if hit := _run([r.quantity for r in mine if r.quantity], t.quantity):
            for r in mine[slice(*hit)]:
                r.fail("possible_duplicate", "possible_duplicate")


def _run(parts: list[Decimal], whole: Decimal) -> tuple[int, int] | None:
    """Two or more neighbours that together make the whole, within one percent."""
    for a in range(len(parts)):
        total = parts[a]
        for b in range(a + 1, len(parts)):
            total += parts[b]
            if abs(total - whole) <= whole / 100:
                return a, b + 1
            if total > whole:
                break
    return None


def _oversells(rows: list[Row], existing: list[port.Tx]) -> None:
    """Mark sells of more than the portfolio plus the importable buys of the file can cover."""
    held: dict[str, Decimal] = {}
    new = [r for r in rows if r.status == "new"]
    events: list[tuple[datetime, int, bool, int, port.Tx | Row]] = [(t.executed_at, 0, False, t.id, t) for t in existing]
    events += [(k[0], 1, k[1], k[2], r) for r in new for k in [_order(r)]]
    for *_, e in sorted(events, key=lambda x: x[:4]):
        assert e.quantity is not None
        have = held.get(e.symbol, ZERO)
        if e.kind == "buy":
            held[e.symbol] = have + e.quantity
        elif isinstance(e, Row) and e.quantity > have + port.QTY_EPS:
            e.fail("oversell")
        else:
            held[e.symbol] = max(ZERO, have - e.quantity)


def _link_assets(db: Session, rows: list[Row], existing: list[port.Tx]) -> None:
    """Which coin a symbol means: what the owner used before, else the largest one in the research."""
    known = {t.symbol: t.coingecko_id for t in existing if t.coingecko_id}
    for sym in {r.symbol for r in rows if r.kind}:
        q = select(AssetAssessment).where(AssetAssessment.symbol == sym).order_by(AssetAssessment.cycle_id.desc(), AssetAssessment.market_cap_eur.desc().nulls_last()).limit(1)
        if sym in known:
            q = select(AssetAssessment).where(AssetAssessment.coingecko_id == known[sym]).order_by(AssetAssessment.cycle_id.desc()).limit(1)
        a = db.scalars(q).first()
        for r in rows:
            if r.symbol == sym:
                r.coingecko_id, r.name = known.get(sym) or (a.coingecko_id if a else None), a.name if a else None


def read(raw: bytes, binance: Callable[[], Binance] = Binance) -> list[Row]:
    from app.services import exchange_import

    text = _decode(raw)
    source = binance()  # asked only when a trade was not against the euro
    try:
        rows = exchange_import.parse(text, exchange_import.market_rates(source))
    finally:
        source.close()
    return rows if rows is not None else _parse_text(text)


def analyse(db: Session, user: User, raw: bytes, binance: Callable[[], Binance] = Binance) -> list[Row]:
    return against(db, user, read(raw, binance))


def against(db: Session, user: User, rows: list[Row]) -> list[Row]:
    """The movements next to the portfolio: which are already there, which cannot stand."""
    existing = port.transactions(db, user)
    if any(r.ref for r in rows):
        known = {t.ref for t in existing if t.ref}
        for r in rows:
            if r.status == "new" and r.ref in known:
                r.fail("duplicate", "duplicate")
    _duplicates(rows, existing)
    _oversells(rows, existing)
    _link_assets(db, rows, existing)
    return rows


def out(rows: list[Row]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    return {
        "counts": counts,
        "source": VENUE_EL[rows[0].venue] if rows else None,
        "rows": [
            {
                "line": r.line, "ref": r.ref, "group": r.group, "exchanged": r.exchanged, "type": r.type_text, "symbol": r.symbol, "name": r.name, "kind": r.kind, "status": r.status,
                "reason": REASON_EL.get(r.reason or ""), "executed_at": r.executed_at,
                "quantity": port._fmt_qty(r.quantity) if r.quantity is not None else None,
                "price_eur": f"{r.price_eur:f}" if r.price_eur is not None else None,
                "fee_eur": f"{r.fee_eur:f}" if r.fee_eur is not None else None,
                "total_eur": str(port.money(r.tx(0).cash)) if r.price_eur is not None and r.fee_eur is not None else None,
            }
            for r in rows
        ],
    }


def commit(db: Session, user: User, raw: bytes, lines: set[int], binance: Callable[[], Binance] = Binance) -> list[PortfolioTransaction]:
    """Import the chosen lines, all or nothing, each with the other movements of its trade. Returns what was added."""
    return store(db, user, read(raw, binance) if lines else [], lines)


def store(db: Session, user: User, rows: list[Row], lines: set[int]) -> list[PortfolioTransaction]:
    """`rows` as they were read, before any comparison with the portfolio."""
    if not lines:
        raise ImportFileError("Διάλεξε τουλάχιστον μία κίνηση")
    with money_lock:  # a double click must not import the same rows twice
        return _store_locked(db, user, rows, lines)


def _store_locked(db: Session, user: User, rows: list[Row], lines: set[int]) -> list[PortfolioTransaction]:
    from app.services import exchange_import

    against(db, user, rows)
    chosen = [r for r in rows if r.line in lines and r.status in ("new", "possible_duplicate")]
    if len(chosen) != len(lines):
        raise ImportFileError("Κάποιες κινήσεις δεν εισάγονται πια (άλλαξε το αρχείο ή το χαρτοφυλάκιο). Διάλεξε ξανά το αρχείο.")
    groups = {r.group for r in chosen if r.group is not None}
    chosen += [r for r in rows if r.group in groups and r.status == "new" and r.line not in lines]
    chosen.sort(key=_order)
    # Paid with coins the portfolio really had. The fee in a third coin (BNB) is a sale too, but it pays for nothing.
    sold = {r.group for r in chosen if r.kind == "sell" and r.line // exchange_import.LEG != 2}
    for r in chosen:
        r.exchanged = r.exchanged and r.group in sold
    existing = port.transactions(db, user)
    top = max((t.id for t in existing), default=0)
    after = [*existing, *(r.tx(top + i) for i, r in enumerate(chosen, 1))]
    port.replay(after)  # every sell is covered
    for sym in {r.symbol for r in chosen}:
        port.check_same_coin(after, sym)
    source = chosen[0].venue
    venue = db.scalar(select(Venue.key).where(Venue.key == source))
    port.before_change(db, user, min(r.executed_at for r in chosen if r.executed_at), existing, after)
    added = []
    for r in chosen:
        added.append(PortfolioTransaction(
            user_id=user.id, kind=r.kind or "", symbol=r.symbol, coingecko_id=r.coingecko_id, venue_key=venue, executed_at=r.executed_at,
            data={"quantity": str(r.quantity), "price_eur": str(r.price_eur), "fee_eur": str(r.fee_eur), "note": f"Εισαγωγή από {VENUE_EL[source]}", "from_fund": False,
                  **({"exchanged": True} if r.kind == "buy" and r.exchanged else {}), **({"ref": r.ref} if r.ref else {})},
        ))
        db.add(added[-1])
        db.flush()  # ids follow the time order
    journal.relink(db, user, added)
    audit.record(db, "portfolio.imported", user_id=user.id, source=source, rows=len(chosen))
    db.commit()
    return added
