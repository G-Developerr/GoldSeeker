# ruff: noqa: E501  (Greek answer texts; splitting them hurts readability)
"""What the assistant can look up: one read-only skill per topic, all free.

Each skill gets the `Plan` made by `agent_nlu` and returns a `Section`: a Greek answer made from
the app's own data (or a live, keyless market lookup), links to the page that shows more, and
follow-up questions. Skills never change anything, never buy, and never invent a number: what is
missing is said to be missing.

`private=True` marks the owner's real or paper holdings and personal amounts. Those answers stay
on this computer: they are stored encrypted and never reach an AI model.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import background
from app.core.db import utcnow
from app.core.device import on_phone
from app.core.format import coin_price
from app.core.format import eur as format_eur
from app.core.timeutil import athens_local
from app.models import (
    AgentMessage,
    AssetAssessment,
    AssetFundamentals,
    BacktestRun,
    DecisionEntry,
    ImprovementRequest,
    NewsItem,
    PaperAccount,
    PaperTrade,
    PortfolioTransaction,
    ResearchCycle,
    User,
)
from app.providers.base import ProviderError
from app.providers.binance import Binance
from app.providers.coingecko import CoinGecko, MarketRow
from app.providers.registry import record_status
from app.providers.rss import FEED_LABEL
from app.services import (
    actuals,
    benchmark,
    btc_gate,
    daily_report,
    digest,
    evidence,
    guard,
    health,
    history,
    improvements,
    journal,
    landscape,
    live_prices,
    news,
    notifications,
    outcomes,
    own_coins,
    paper,
    precheck,
    race,
    scenarios,
    scheduler,
    scoring,
    selftest,
    since_visit,
    sizing,
    statement,
    supply,
    today,
    truth,
    updates,
    venues,
    wallets,
    watchlist,
    weekly,
)
from app.services import agent_nlu as nlu
from app.services import fundamentals as fundamentals_svc
from app.services import portfolio as portfolio_svc
from app.services import profile as profile_svc
from app.services.filters import REASON_EL
from app.services.finance_engine import compute_summary
from app.services.research import OWN

ATHENS = ZoneInfo("Europe/Athens")

STATUS_EL = {
    "INSUFFICIENT DATA": "ανεπαρκή δεδομένα",
    "HIGH RISK": "υψηλό ρίσκο",
    "AVOID": "απόφυγε",
    "WAIT FOR CONFIRMATION": "περίμενε επιβεβαίωση",
    "HOLD / MONITOR": "παρακολούθηση",
    "POTENTIAL OPPORTUNITY": "πιθανή ευκαιρία (για έρευνα, όχι εντολή αγοράς)",
    "STRONG RESEARCH CANDIDATE": "ισχυρός υποψήφιος για έρευνα (όχι εντολή αγοράς)",
}
REGIME_EL = {"risk_on": "θετικό", "neutral": "ουδέτερο", "risk_off": "αρνητικό (πτωτικό)", "unknown": "άγνωστο"}
NO_ADVICE = "Δεν είναι πρόταση αγοράς: η απόφαση είναι πάντα δική σου και η εφαρμογή δεν αγοράζει ποτέ μόνη της."


# ---------------------------------------------------------------- live, keyless lookups


@dataclass
class Live:
    """Free public market data, asked only when the question needs it. Only a coin's name or pair is sent."""

    binance: Binance
    coingecko: CoinGecko
    feeds: news.FeedsFactory = news.default_feeds
    phase3: fundamentals_svc.Phase3Factory = fundamentals_svc.default_phase3
    try_all: Callable[[Session, User], dict[str, Any]] = selftest.run

    def price_eur(self, pair: str | None) -> float | None:
        if not pair:
            return None
        p = paper.price_eur(paper.BinancePrices(self.binance), pair)
        return float(p) if p else None

    def binance_price(self, pair: str) -> float | None:
        try:
            return self.binance.prices([pair]).get(pair)
        except ProviderError:
            return None

    def find(self, query: str) -> MarketRow | None:
        """A coin outside the app's scan, by exact symbol or name (the largest one when several share it)."""
        try:
            return self.coingecko.find(query)
        except ProviderError:
            return None

    def lookup(self, query: str) -> MarketRow | None:
        """The same, but a source that does not answer is an error, not «no such coin»."""
        return self.coingecko.find(query)

    def refresh_news(self, db: Session) -> None:
        news.refresh_if_stale(db, self.feeds)

    def fundamentals(self, db: Session, coingecko_id: str) -> AssetFundamentals | None:
        """Cached for a day by the service; fetched now when missing."""
        try:
            return fundamentals_svc.get_or_refresh(db, coingecko_id, self.phase3)
        except ProviderError:
            db.rollback()
            return None

    def close(self) -> None:
        self.binance.close()
        self.coingecko.close()


LiveFactory = Callable[[], Live]


def default_live() -> Live:
    from app.core.config import get_settings

    cg = CoinGecko(api_key=get_settings().coingecko_api_key or None, on_status=record_status)
    cg.rate_limit_backoff_s = 2.0  # somebody is waiting for the answer

    def phase3() -> fundamentals_svc.Phase3Providers:
        p = fundamentals_svc.default_phase3()
        p.coingecko.rate_limit_backoff_s = 2.0
        return p

    return Live(Binance(on_status=record_status), cg, phase3=phase3)


# ---------------------------------------------------------------- text helpers


def num(v: float | None, digits: int = 2) -> str:
    if v is None:
        return "—"
    return f"{v:,.{digits}f}".translate(str.maketrans(",.", ".,"))


def eur(v: Any) -> str:
    return "—" if v is None else format_eur(v)


def rate(v: Any) -> str:
    return "—" if v is None else coin_price(v)


def pct(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:+.{2 if 0 < abs(v) < 0.1 else 1}f}%".replace(".", ",")


def plain_pct(v: float | None, digits: int = 1) -> str:
    return "—" if v is None else f"{v:.{digits}f}%".replace(".", ",")


def big(v: float | None) -> str:
    if v is None:
        return "—"
    for size, word in ((1e12, "τρισ."), (1e9, "δισ."), (1e6, "εκατ.")):
        if abs(v) >= size:
            return f"{num(v / size, 2 if v < size * 10 else 1)} {word}"
    return num(v, 0)


def ago(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    minutes = max(0, int((utcnow() - dt).total_seconds() // 60))
    if minutes < 1:
        return "μόλις τώρα"
    if minutes < 60:
        return f"πριν από {minutes} λεπτ{'ό' if minutes == 1 else 'ά'}"
    hours = minutes // 60
    if hours < 48:
        return f"πριν από {hours} ώρ{'α' if hours == 1 else 'ες'}"
    return f"πριν από {hours // 24} ημέρες"


def when(dt: datetime) -> str:
    local, today = dt.astimezone(ATHENS), utcnow().astimezone(ATHENS).date()
    day = {0: "σήμερα", 1: "αύριο", -1: "χθες"}.get((local.date() - today).days, f"στις {local:%d/%m}")
    return f"{day} στις {local:%H:%M}"


def count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


# ---------------------------------------------------------------- context


@dataclass
class Section:
    text: str
    links: list[tuple[str, str]] = field(default_factory=list)  # (label, in-app path)
    ask: list[str] = field(default_factory=list)  # follow-up questions
    sources: list[str] = field(default_factory=list)
    private: bool = False
    offer: str | None = None  # a request to the developers fits here: missing | broken | idea
    remind: bool = False  # the question holds a reminder: the owner checks it under the answer and saves it
    request: int | None = None  # the request this answer is about: it is shown under it


@dataclass
class Ctx:
    db: Session
    user: User
    plan: nlu.Plan
    name: str
    live_factory: LiveFactory
    cycle: ResearchCycle | None = None
    issues_factory: improvements.IssuesFactory = improvements.default_issues
    _live: Live | None = None
    _rows: list[AssetAssessment] | None = None

    @property
    def live(self) -> Live:
        if self._live is None:
            self._live = self.live_factory()
        return self._live

    def close(self) -> None:
        if self._live is not None:
            self._live.close()
            self._live = None

    @property
    def rows(self) -> list[AssetAssessment]:
        if self._rows is None:
            self._rows = (
                []
                if self.cycle is None
                else list(self.db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == self.cycle.id)))
            )
        return self._rows

    def asset(self, symbol: str) -> AssetAssessment | None:
        same = [a for a in self.rows if a.symbol.upper() == symbol.upper()]
        return min(same, key=lambda a: a.rank or 10**6) if same else None

    @property
    def assets(self) -> list[AssetAssessment]:
        return [a for a in (self.asset(s) for s in self.plan.coins) if a is not None]

    @property
    def scan_age(self) -> str:
        return (ago(self.cycle.finished_at or self.cycle.started_at) or "—") if self.cycle else "—"

    @property
    def trend(self) -> dict[str, Any]:
        return ((self.cycle.market or {}).get("btc_trend") if self.cycle else None) or {}


def latest_cycle(db: Session) -> ResearchCycle | None:
    return db.scalar(
        select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial"))).order_by(ResearchCycle.id.desc()).limit(1)
    )


def known_coins(db: Session, cycle: ResearchCycle | None) -> list[nlu.Coin]:
    if cycle is None:
        return []
    rows = db.execute(
        select(AssetAssessment.symbol, AssetAssessment.name, AssetAssessment.rank)
        .where(AssetAssessment.cycle_id == cycle.id)
        .order_by(AssetAssessment.rank.is_(None), AssetAssessment.rank)
    ).all()
    return [nlu.Coin(s, n, r) for s, n, r in rows]


def asset_link(a: AssetAssessment) -> tuple[str, str]:
    return (f"Σελίδα {a.symbol}", f"/asset?id={a.coingecko_id}")


NO_CYCLE = "Δεν έχει ολοκληρωθεί ακόμα καμία σάρωση. Πάτα «Νέα σάρωση τώρα» στο Κέντρο Έρευνας ή περίμενε τον επόμενο κύκλο (κάθε 3 ώρες)."


def _no_cycle() -> Section:
    return Section(NO_CYCLE, [("Κέντρο Έρευνας", "/research")])


def _which_coin(ctx: Ctx, what: str) -> Section:
    top = [a.symbol for a in sorted(ctx.rows, key=lambda a: a.rank or 10**6)[:2]] or ["BTC", "ETH"]
    return Section(f"Για ποιο νόμισμα θέλεις {what}; Γράψε μου το σύμβολο ή το όνομά του.", ask=[f"{s};" for s in top])


# ---------------------------------------------------------------- one coin


def _outside(ctx: Ctx, word: str) -> Section:
    """A coin the scan does not cover: look it up live."""
    try:
        row = ctx.live.lookup(word)
    except ProviderError:
        return Section(f"Το «{word}» δεν είναι στα νομίσματα της σάρωσης, και το CoinGecko δεν απαντάει τώρα για να το ψάξω. Δοκίμασε σε λίγο.")
    if row is None:
        return Section(
            f"Δεν βρήκα νόμισμα «{word}», ούτε στη σάρωση ούτε στο CoinGecko. Δες αν γράφεται αλλιώς ή δώσε μου το σύμβολό του."
        )
    small = row.rank is None or row.rank > 250
    lines = [
        f"{row.symbol} — {row.name}" + (f" (#{row.rank} σε κεφαλαιοποίηση)" if row.rank else ""),
        f"Τιμή {eur(row.price_eur)} · 24ω {pct(row.change_24h_pct)} · 7ημ {pct(row.change_7d_pct)} · 30ημ {pct(row.change_30d_pct)}.",
        f"Κεφαλαιοποίηση {big(row.market_cap_eur)} € · όγκος 24ω {big(row.volume_24h_eur)} €.",
    ]
    if small:
        lines.append(
            "Είναι έξω από τα 250 μεγαλύτερα που σαρώνω, οπότε δεν έχω τεχνική ανάλυση ούτε έλεγχο ασφάλειας γι' αυτό. "
            "Τα μικρά νομίσματα έχουν πολύ μεγαλύτερο κίνδυνο να πέσουν απότομα ή να μην μπορείς να τα πουλήσεις."
        )
    else:
        lines.append("Δεν ήταν στην τελευταία σάρωση, οπότε δεν έχω τεχνική ανάλυση γι' αυτό.")
    return Section("\n".join(lines), sources=["CoinGecko (ζωντανά)"])


def _live_price(ctx: Ctx, a: AssetAssessment) -> tuple[float | None, bool]:
    """(price, is it live). Falls back to the last scan's price."""
    p = ctx.live.price_eur(a.candle_pair) if a.candle_pair else None
    # A live price far from the scan's would be another coin with the same ticker: do not trust it.
    if p and a.price_eur and not 0.5 < p / a.price_eur < 2:
        p = None
    return (p, True) if p else (a.price_eur, False)


def _price_line(ctx: Ctx, a: AssetAssessment) -> tuple[str, bool]:
    p, live = _live_price(ctx, a)
    since = f"τώρα ({'Binance'})" if live else f"στη σάρωση ({ctx.scan_age})"
    return f"{a.symbol}: {rate(p)} {since} · 24ω {pct(a.change_24h_pct)} · 7ημ {pct(a.change_7d_pct)}", live


def _period(tk: list[nlu.Token]) -> tuple[str, datetime] | None:
    """(how to say it, start) of a period longer than the week the scan already covers."""
    now = utcnow()
    if nlu.has(tk, "φετοσ", "φετινη|φετινο", "ytd", "αρχη του χρονου|ετουσ"):
        first = now.astimezone(ATHENS).replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        return "από την 1η Ιανουαρίου", first.astimezone(now.tzinfo)
    n = next((t.number for t in tk if t.number and t.unit is None and float(t.number).is_integer() and t.number <= 1500), None)
    for cues, days, many in (
        ("χρονια|ετη|years", 365, "χρόνια"),
        ("μηνεσ|months", 30, "μήνες"),
        ("εβδομαδεσ|βδομαδεσ|weeks", 7, "εβδομάδες"),
        ("μερεσ|ημερεσ|days", 1, "ημέρες"),
    ):
        if n and n >= 2 and nlu.has(tk, cues):
            total = int(n) * days
            return (f"σε {int(n)} {many}", now - timedelta(days=total)) if total != 7 else None  # seven are in the scan
    if nlu.has(tk, "χρονο", "ετοσ", "ετησι*", "year"):
        return "σε έναν χρόνο", now - timedelta(days=365)
    if nlu.has(tk, "μηνα", "μηνασ", "month"):
        return "σε 30 ημέρες", now - timedelta(days=30)
    return None


MONTHS = ("ιανουαριο", "φεβρουαριο", "μαρτιο", "απριλιο", "μαιο", "ιουνιο", "ιουλιο", "αυγουστο", "σεπτεμβριο", "οκτωβριο", "νοεμβριο", "δεκεμβριο")
SAID = ("Ιανουάριο", "Φεβρουάριο", "Μάρτιο", "Απρίλιο", "Μάιο", "Ιούνιο", "Ιούλιο", "Αύγουστο", "Σεπτέμβριο", "Οκτώβριο", "Νοέμβριο", "Δεκέμβριο")


def _span(tk: list[nlu.Token], today_: datetime | None = None) -> tuple[str, datetime, datetime] | None:
    """(how to say it, start, end) of a stretch that is over: yesterday, the previous week, a month by name."""
    today_ = today_ or utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    if nlu.says(tk, "προχθεσ|προχτεσ"):
        return "Προχθές", today_ - timedelta(days=2), today_ - timedelta(days=1)
    if nlu.says(tk, "χθεσ|χτεσ") and not nlu.says(tk, "απο χθεσ|χτεσ"):
        return "Χθες", today_ - timedelta(days=1), today_
    before = "προηγουμενη|προηγουμενο|προηγουμενοσ|περασμενη|περασμενο|περασμενοσ"
    if nlu.says(tk, f"{before} εβδομαδα|βδομαδα"):
        monday = today_ - timedelta(days=today_.weekday())
        return "Την προηγούμενη εβδομάδα", monday - timedelta(days=7), monday
    first = today_.replace(day=1)
    n = next((i for i, m in enumerate(MONTHS, 1) if nlu.says(tk, f"{m}|{m}σ|{m[:-1]}υ")), None)
    if n is not None:
        year = first.year if n < first.month or (n == first.month and today_.day > 1) else first.year - 1
        start = first.replace(year=year, month=n)
        name = f"Τον {SAID[n - 1]}{'' if year == first.year else f' του {year}'}"
    elif nlu.says(tk, f"{before} μηνα|μηνασ"):
        start = (first - timedelta(days=1)).replace(day=1)
        name = "Τον προηγούμενο μήνα"
    else:
        return None
    return name, start, min(today_, (start + timedelta(days=32)).replace(day=1))


def _span_lines(ctx: Ctx, assets: list[AssetAssessment]) -> list[str]:
    span = _span(ctx.plan.tokens)
    if span is None:
        return []
    name, start, end = span
    out = []
    for a in assets:
        got = _change_since(ctx, a, start, end)
        ok = got is not None and got[1] - start <= timedelta(days=3)
        out.append(f"{name} το {a.symbol} έκανε {pct(got[0])} σε ευρώ." if ok and got else f"{name}: δεν έχω ιστορικό τιμής του {a.symbol} για αυτό το διάστημα.")
    return out


def _change_since(ctx: Ctx, a: AssetAssessment, start: datetime, until: datetime | None = None) -> tuple[float, datetime] | None:
    """(change in euro %, first day with data), from Binance daily candles."""
    pair = a.candle_pair
    quote = history.quote_of(pair) if pair else None
    if not pair or quote is None:
        return None
    fetch = history.binance_source(ctx.live.binance)
    end = until or utcnow()
    candles = history.safe(lambda: fetch(pair, "1d", start, end))
    if not candles:
        return None
    first, last = candles[0], candles[-1]
    ratio = last.close / first.open
    if quote != "EUR":
        fx = history.safe(lambda: fetch(history.EURUSDT, "1d", start, end))
        by_day = {c.open_time: c for c in fx or []}
        f0, f1 = by_day.get(first.open_time), by_day.get(last.open_time)
        if f0 is None or f1 is None:
            return None  # no exchange rate for those days: no euro figure
        ratio *= f0.open / f1.close
    return (ratio - 1) * 100, first.open_time


def _period_lines(ctx: Ctx) -> list[str]:
    period = _period(ctx.plan.tokens) or _period(ctx.plan.context)
    if period is None:
        return []
    label, start = period
    lines = []
    for a in ctx.assets[:4]:
        got = _change_since(ctx, a, start)
        if got is None:
            lines.append(f"Δεν έχω ιστορικό τιμής του {a.symbol} για αυτό το διάστημα.")
        elif got[1] - start > timedelta(days=3):
            lines.append(f"{a.symbol}: {pct(got[0])} από τις {got[1]:%d/%m/%Y}. Παλιότερα δεδομένα δεν υπάρχουν στο Binance.")
        else:
            lines.append(f"{a.symbol} {label}: {pct(got[0])} σε ευρώ.")
    return lines


def _peak_line(ctx: Ctx, a: AssetAssessment) -> str:
    try:
        row = next((r for r in ctx.live.coingecko.markets(ids=[a.coingecko_id])[0] if r.coingecko_id == a.coingecko_id), None)
    except ProviderError:
        row = None
    if row is None or row.ath_change_pct is None or not row.price_eur or row.ath_change_pct <= -100:
        return f"Δεν μπόρεσα να βρω τώρα το ιστορικό υψηλό του {a.symbol}."
    return f"Ιστορικό υψηλό του {a.symbol}: περίπου {eur(row.price_eur / (1 + row.ath_change_pct / 100))}. Τώρα είναι {plain_pct(abs(row.ath_change_pct))} πιο κάτω."


CONVERT = ("ποσα|ποσο παιρν*|αγοραζ*|πιανω|αγορασω", "μετατρ*", "convert", "αντιστοιχ*", "ποσα btc|eth|sol|νομισματα|κομματια")


def _convert(ctx: Ctx) -> Section | None:
    """«0.01 btc πόσο κάνει;» and «πόσα btc παίρνω με 50€;»"""
    a = ctx.assets[0] if ctx.assets else None
    plan = ctx.plan
    if a is None:
        return None
    p, live = _live_price(ctx, a)
    if not p:
        return None
    src = [("Binance (ζωντανά)" if live else "Σάρωση")]
    at = f"Με τιμή {rate(p)}" + (" τώρα" if live else f" από τη σάρωση {ctx.scan_age}")
    if plan.quantity:
        qty = f"{plan.quantity:.8f}".rstrip("0").rstrip(".").replace(".", ",")
        mine = nlu.has(plan.tokens, "εχω", "μου")
        return Section(f"{qty} {a.symbol} = {eur(plan.quantity * p)}.\n{at}, πριν από χρεώσεις.", [asset_link(a)], [f"Γιατί κινήθηκε το {a.symbol};"], src, mine)
    if plan.amount_eur and plan.percent is None and plan.target_eur is None and nlu.has(plan.tokens, *CONVERT):
        qty = f"{plan.amount_eur / p:.8g}" if plan.amount_eur / p >= 1e-4 else f"{plan.amount_eur / p:.8f}"
        return Section(
            f"Με {eur(plan.amount_eur)} παίρνεις περίπου {qty.replace('.', ',')} {a.symbol}.\n{at}, πριν από χρεώσεις και spread.",
            [asset_link(a), ("Πλατφόρμες Αγοράς", "/venues")], [f"Αν βάλω {plan.amount_eur:g}€ στο {a.symbol} και πέσει 20%;", "Τι χρεώσεις έχει η πλατφόρμα μου;"], src,
        )  # fmt: skip
    return None


def _usd(v: float) -> str:
    return format_eur(v).replace("€", "$")


def price(ctx: Ctx) -> Section:
    if (done := _convert(ctx)) is not None:
        return done
    if ctx.cycle is None and not ctx.plan.unknown:
        return _no_cycle()
    if not ctx.assets:
        return _which_coin(ctx, "την τιμή")
    lines, live = [], False
    for a in ctx.assets[:4]:
        text, is_live = _price_line(ctx, a)
        lines.append(text + ".")
        live = live or is_live
    lines += _span_lines(ctx, ctx.assets[:4]) or _period_lines(ctx)
    if nlu.has(ctx.plan.tokens, *nlu.PEAK) or nlu.has(ctx.plan.context, *nlu.PEAK):
        lines += [_peak_line(ctx, a) for a in ctx.assets[:2]]
    if nlu.says(ctx.plan.tokens, "δολαρια|δολαριο|usd|dollars|dollar"):
        fx = ctx.live.binance_price(history.EURUSDT)
        lines.insert(0, "Σε δολάρια δεν το ξέρω τώρα: δεν ήρθε η ισοτιμία." if not fx else " · ".join(f"{a.symbol} {_usd(p * fx)}" for a in ctx.assets[:4] if (p := _live_price(ctx, a)[0])) + f" (1 € = {num(fx, 4)} δολάρια, ισοτιμία EUR/USDT του Binance).")
    if live:
        lines.append(f"Οι μεταβολές 24ω και 7 ημερών είναι από τη σάρωση {ctx.scan_age}.")
    a = ctx.assets[0]
    return Section(
        "\n".join(lines), [asset_link(x) for x in ctx.assets[:2]], [f"Γιατί κινήθηκε το {a.symbol};", f"Στηρίξεις και stop για το {a.symbol}"],
        ["Binance (ζωντανά)" if live else "Σάρωση", "CoinGecko"],
    )  # fmt: skip


def red_flags(ctx: Ctx, a: AssetAssessment, fetch: bool = False) -> tuple[list[str], bool]:
    """(labels, were the fundamentals checked)."""
    cached = ctx.live.fundamentals(ctx.db, a.coingecko_id) if fetch else ctx.db.get(AssetFundamentals, a.coingecko_id)
    if cached is not None:
        return [f["label"] for f in fundamentals_svc.view(ctx.db, cached)["red_flags"]], True
    alias, own, other = news.CoinAlias(a.symbol, a.name), {}, {}
    for c, n in news.recent_risk(ctx.db, a.symbol):
        (own if c in news.about_coin(n, alias) else other)[news.RISK_LABEL.get(c, c)] = None
    said = [f"Είδηση τελευταίων 72 ωρών: {x}" for x in own]
    return said + [f"Το αναφέρει είδηση με κίνδυνο ({x}), ίσως για άλλο έργο" for x in other if x not in own], False


def _coin_news(ctx: Ctx, symbol: str, days: int = 14, limit: int = 4) -> list[NewsItem]:
    rows = ctx.db.scalars(
        select(NewsItem).where(NewsItem.published_at >= utcnow() - timedelta(days=days)).order_by(NewsItem.published_at.desc()).limit(600)
    ).all()
    return [n for n in rows if symbol in (n.symbols or [])][:limit]


def _news_line(n: NewsItem) -> str:
    risk = f" ⚠ {', '.join(news.RISK_LABEL.get(c, c) for c in news.flags_of(n))}" if news.flags_of(n) else ""
    return f"• «{n.title}» ({FEED_LABEL.get(n.source, n.source)}, {ago(n.published_at) or 'άγνωστη ώρα'}){risk}"


def asset(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    if not ctx.assets:
        return _which_coin(ctx, "να δούμε")
    parts, links = [], []
    for a in ctx.assets[:2]:
        parts.append(_asset_text(ctx, a))
        links.append(asset_link(a))
    s = ctx.assets[0].symbol
    return Section("\n\n".join(parts) + "\n\n" + NO_ADVICE, links, [f"Είναι ασφαλές το {s};", f"Γιατί κινήθηκε το {s};", f"Σύγκρινε {s} με BTC" if s != "BTC" else "Σύγκρινε BTC με ETH"], ["Σάρωση", "Ειδήσεις RSS"])


def _asset_text(ctx: Ctx, a: AssetAssessment) -> str:
    t = a.technical or {}
    lines = [f"{a.symbol} — {a.name}" + (f" (#{a.rank} σε κεφαλαιοποίηση)" if a.rank else ""), _price_line(ctx, a)[0].split(": ", 1)[1] + "."]
    if a.stage == "filtered" and not t.get("sufficient_data"):
        lines.append("Στην τελευταία σάρωση απορρίφθηκε από τα φίλτρα: " + ("; ".join(REASON_EL.get(r, r) for r in a.reasons or []) or "—") + ".")
    elif not t.get("sufficient_data"):
        lines.append("Πέρασε τα βασικά φίλτρα, αλλά δεν μπήκε στην τεχνική ανάλυση αυτού του κύκλου.")
    else:
        lines.append(f"Εικόνα: {_picture(t)}.")
        lines.append(f"Τεχνικό σκορ {a.technical_score if a.technical_score is not None else '—'}/100 · κατάσταση: {STATUS_EL.get(a.status or '', a.status or '—')} · RSI {num(t.get('rsi_14'), 0)}.")
        lines.append(_levels_line(t))
        if a.composite_score is not None:
            lines.append(f"Σκορ πολλών παραγόντων: {a.composite_score}/100.")
        vetoes = [scoring.veto_label(v) for v in (a.evaluation or {}).get("vetoes", [])]
        if vetoes:
            lines.append("Αποκλείεται για σοβαρό ρίσκο: " + "; ".join(vetoes) + ".")
        if a.stage == "candidate":
            lines.append("Είναι στα υποψήφια της τελευταίας σάρωσης.")
        elif OWN in (a.reasons or []):
            lines.append("Το αναλύω σε κάθε σάρωση επειδή είναι δικό σου νόμισμα" + (". Έξω από τα σήματα γιατί: " + "; ".join(REASON_EL.get(r, r) for r in a.reasons if r != OWN) if len(a.reasons) > 1 else ", έξω από τα σήματα (μικρός όγκος)") + ".")
        elif a.reasons:
            lines.append("Γιατί δεν είναι υποψήφιο: " + "; ".join(REASON_EL.get(r, r) for r in a.reasons) + ".")
    if a.venue_available is False:
        lines.append("Προσοχή: δεν διατίθεται στην πλατφόρμα αγοράς σου.")
    flags, checked = red_flags(ctx, a)
    if flags:
        lines.append("Κόκκινες σημαίες: " + "; ".join(flags) + ".")
    else:
        lines.append("Δεν βρήκα κόκκινες σημαίες στα δεδομένα που έχω." + ("" if checked else " Τα θεμελιώδη του δεν έχουν ελεγχθεί ακόμα: άνοιξε τη σελίδα του."))
    items = _coin_news(ctx, a.symbol, limit=2)
    if items:
        lines += ["Πρόσφατες ειδήσεις:"] + [_news_line(n) for n in items]
    return "\n".join(lines)


def _picture(t: dict[str, Any]) -> str:
    p, e50, e200 = t.get("price"), t.get("ema_50"), t.get("ema_200")
    out = []
    if p and e200:
        out.append("πάνω από τον μέσο όρο των 200 ημερών (μακροπρόθεσμα ανοδικό)" if p > e200 else "κάτω από τον μέσο όρο των 200 ημερών (μακροπρόθεσμα πτωτικό)")
    if p and e50:
        out.append("πάνω από τον EMA50" if p > e50 else "κάτω από τον EMA50")
    r = t.get("rsi_14")
    if r is not None and (r >= 70 or r <= 30):
        out.append("υπεραγορασμένο" if r >= 70 else "υπερπουλημένο")
    if t.get("change_30d_pct") is not None:
        out.append(f"30 ημέρες {pct(t['change_30d_pct'])}")
    return ", ".join(out) or "δεν έχω αρκετά δεδομένα"


def _levels_line(t: dict[str, Any]) -> str:
    near = lambda v: eur(v) if v else "καμία κοντινή"  # noqa: E731
    return f"Στήριξη {near(t.get('support_eur'))} · αντίσταση {near(t.get('resistance_eur'))} · επίπεδο ακύρωσης (stop) {rate(t.get('invalidation_eur'))}."


SELL = ("να πουλησω", "πουλαω", "να κρατησω", "να βγω", "sell", "na poulisw", "na krathsw")


def levels(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    if not ctx.assets:
        return _which_coin(ctx, "στήριξη, αντίσταση και stop")
    out, links = [], []
    for a in ctx.assets[:3]:
        t = a.technical or {}
        links.append(asset_link(a))
        if not t.get("sufficient_data"):
            out.append(f"{a.symbol}: δεν αναλύθηκε τεχνικά στην τελευταία σάρωση, οπότε δεν έχω επίπεδα που να στέκουν.")
            continue
        p, live = _live_price(ctx, a)
        rows = [f"{a.symbol}, τιμή {rate(p)}{' τώρα' if live else ''}:"]
        for label, key, missing in (
            ("Αντίσταση", "resistance_eur", "καμία κοντινή: δεν βρήκα ξεκάθαρο επίπεδο από πάνω"),
            ("Στήριξη", "support_eur", "καμία κοντινή: δεν βρήκα ξεκάθαρο επίπεδο από κάτω"),
            ("Ακύρωση (stop)", "invalidation_eur", "άγνωστη"),
        ):
            v = t.get(key)
            if v and p and ((key == "resistance_eur" and p >= v) or (key == "support_eur" and p <= v)):
                rows.append(f"• {label}: η τιμή {'πέρασε ήδη' if key == 'resistance_eur' else 'έπεσε ήδη κάτω από'} τα {eur(v)} μετά τη σάρωση. Το επόμενο επίπεδο βγαίνει στην επόμενη.")
                continue
            rows.append(f"• {label}: {eur(v)} ({pct((v / p - 1) * 100)} από την τιμή)" if v and p else f"• {label}: {missing}")
        inv = t.get("invalidation_eur")
        # This scan's own level is always below its price, so the earlier one tells of a break.
        earlier = watchlist.fixed_invalidation(ctx.db, a.coingecko_id, a.cycle_id, ctx.cycle.started_at) if ctx.cycle else None
        if inv and p and p <= inv:
            rows.append("Η τιμή είναι ήδη κάτω από το επίπεδο ακύρωσης: η τεχνική ιδέα δεν ισχύει πια.")
        elif earlier and p and p <= earlier:
            rows.append(f"Η τιμή έπεσε κάτω από το προηγούμενο επίπεδο ακύρωσης ({eur(earlier)}): η παλιότερη ιδέα δεν ισχύει πια.")
        if a.stage != "candidate":
            rows.append("Δεν είναι υποψήφιο τώρα, οπότε αυτά είναι επίπεδα για παρακολούθηση, όχι σημεία εισόδου.")
        out.append("\n".join(rows))
    if nlu.has(ctx.plan.tokens, *SELL):
        out.insert(0, "Δεν θα σου πω «πούλα» ή «κράτα»: η απόφαση είναι δική σου. Αυτά είναι τα επίπεδα που τη βοηθάνε.")
        out.append("Αν είχες ορίσει stop πριν αγοράσεις, αυτό μετράει περισσότερο από το πώς νιώθεις τώρα.")
    out.append("Κάτω από την ακύρωση η αρχική ιδέα έχει χαλάσει. Ο κανόνας της εφαρμογής ανεβάζει μετά το stop, δεν το κατεβάζει ποτέ.")
    s = ctx.assets[0].symbol
    return Section("\n\n".join(out), links, [f"Αν βάλω 100€ στο {s} και πέσει στο stop;", "Τι είναι το stop loss;"], ["Σάρωση", "Binance"])


def _premise(ctx: Ctx, moved: float | None, who: str) -> list[str]:
    """«Γιατί πέφτουν όλα;» on a day that they rise: say so first. A period in the question may mean another day."""
    tk = ctx.plan.tokens
    if moved is None or abs(moved) < 0.3 or _span(tk) or _period(tk) or nlu.has(tk, "7|επτα", "εβδομαδα*|βδομαδα"):
        return []
    down = nlu.says(tk, "πεφτει|πεφτουν|επεσε|επεσαν|κατρακυλαει|βουταει|βουτηξε|κοκκινα|κοκκινο|κατεβαινει|κατεβαινουν")
    up = nlu.says(tk, "ανεβαινει|ανεβαινουν|ανεβηκε|ανεβηκαν|πεταξε|εκτοξευτηκε|πρασινα")
    if down == up or (moved < 0) == down:
        return []
    return [f"Στις τελευταίες 24 ώρες δεν {'πέφτει' if down else 'ανεβαίνει'}: {who if who == 'Η αγορά' else 'το ' + who} είναι {pct(moved)}.".replace("Η αγορά", "η αγορά")]


def why(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    m = ctx.cycle.market or {}
    btc = ctx.asset("BTC")
    assets = ctx.assets[:2]
    premise = _premise(ctx, m.get("market_cap_change_24h_pct") if not assets else assets[0].change_24h_pct, assets[0].symbol if assets else "Η αγορά")
    market_line = f"Όλη η αγορά κινήθηκε {pct(m.get('market_cap_change_24h_pct'))} στο 24ωρο" + (f" και το BTC {pct(btc.change_24h_pct)}" if btc else "") + "."
    if not assets:
        recent = _recent_news(ctx, 3)
        big_news = [n for n in recent if news.flags_of(n)][:3] or recent[:3]
        body = [*premise, market_line, "Τι γράφτηκε το ίδιο διάστημα:" if big_news else "Δεν έχω σχετικές ειδήσεις από τις τελευταίες 3 ημέρες."] + [_news_line(n) for n in big_news]
        body.append("Κανείς δεν ξέρει με σιγουριά γιατί κινήθηκε η αγορά: αυτά απλώς συνέπεσαν χρονικά.")
        return Section("\n".join(body), [("Ειδήσεις", "/news"), ("Αγορά", "/market")], ["Τι άλλαξε από χθες;", "Πώς πάει η αγορά;"], ["Σάρωση", "Ειδήσεις RSS"])
    out = premise
    for a in assets:
        t = a.technical or {}
        lines = [*_span_lines(ctx, [a]), f"{a.symbol}: 24ω {pct(a.change_24h_pct)} · 7ημ {pct(a.change_7d_pct)}."]
        mc = m.get("market_cap_change_24h_pct")
        if a.change_24h_pct is not None and mc is not None:
            rel = a.change_24h_pct - mc
            if a.symbol == "BTC":
                lines.append(market_line.split(" και το BTC")[0] + "." + (" Το BTC συνήθως οδηγεί, δεν ακολουθεί." if abs(rel) < 2 else f" Το BTC άντεξε {'καλύτερα' if rel > 0 else 'χειρότερα'} από τα υπόλοιπα."))
            elif abs(rel) < 2:
                lines.append(f"Πήγε μαζί με την αγορά ({pct(mc)}): μάλλον δεν είναι κάτι δικό του.")
            else:
                lines.append(f"Η αγορά έκανε {pct(mc)}, άρα {'πήγε καλύτερα' if rel > 0 else 'πήγε χειρότερα'} κατά {num(abs(rel), 1)} μονάδες: υπάρχει και κάτι δικό του.")
        vol = t.get("volume_trend")
        if vol is not None and (vol >= 1.5 or vol <= 0.6):
            lines.append("Ο όγκος συναλλαγών είναι " + ("πολύ πάνω από το συνηθισμένο: η κίνηση έχει κόσμο πίσω της." if vol >= 1.5 else "χαμηλός: η κίνηση γίνεται με λίγες συναλλαγές."))
        items = _coin_news(ctx, a.symbol, days=4, limit=3)
        lines += (["Ειδήσεις των ίδιων ημερών:"] + [_news_line(n) for n in items]) if items else ["Δεν βρήκα είδηση για αυτό τις τελευταίες 4 ημέρες."]
        out.append("\n".join(lines))
    out.append("Αυτά συνέπεσαν χρονικά. Δεν αποδεικνύουν την αιτία και δεν θα σου παρουσιάσω εικασία για βεβαιότητα.")
    s = assets[0].symbol
    return Section("\n\n".join(out), [asset_link(a) for a in assets], [f"Στηρίξεις και stop για το {s}", f"Ειδήσεις για {s}"], ["Σάρωση", "Ειδήσεις RSS"])


def risk(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    if not ctx.assets:
        flagged = [n for n in _recent_news(ctx, 3) if news.flags_of(n)][:5]
        lines = ["Ειδήσεις κινδύνου των τελευταίων 3 ημερών:"] + [_news_line(n) for n in flagged] if flagged else ["Καμία είδηση κινδύνου τις τελευταίες 3 ημέρες."]
        cut = sum(1 for a in ctx.rows if a.stage == "filtered")
        lines.append(f"Στην τελευταία σάρωση κόπηκαν από τα φίλτρα {cut} από τα {len(ctx.rows)} νομίσματα.")
        return Section("\n".join(lines), [("Ειδήσεις", "/news"), ("Διαχείριση Ρίσκου", "/risk")], ["Πες μου για το BTC", "Ποια είναι τα όριά μου;"], ["Ειδήσεις RSS", "Σάρωση"])
    out = []
    for a in ctx.assets[:2]:
        t = a.technical or {}
        good, bad = [], []
        if a.stage == "filtered":
            bad.append("κόπηκε στα φίλτρα ασφάλειας: " + "; ".join(REASON_EL.get(r, r) for r in a.reasons or [] if r != OWN) if a.reasons != [OWN] else "έχει μικρό όγκο για τα σήματα της εφαρμογής")
        else:
            good.append("πέρασε τα φίλτρα ασφάλειας της σάρωσης")
        flags, checked = red_flags(ctx, a, fetch=True)
        bad += flags
        cached = ctx.db.get(AssetFundamentals, a.coingecko_id) if checked else None
        if cached is not None and (cached.data or {}).get("hacks") == []:
            good.append("καμία καταγεγραμμένη παραβίαση ασφάλειας του έργου (DeFiLlama)")
        if checked and not flags:
            good.append("καμία κόκκινη σημαία στα θεμελιώδη και στις ειδήσεις")
        if a.rank:
            (good if a.rank <= 20 else bad).append(f"#{a.rank} σε κεφαλαιοποίηση ({big(a.market_cap_eur)} €)" + ("" if a.rank <= 20 else ": όσο πιο μικρό, τόσο πιο εύκολα πέφτει απότομα"))
        vol, dd = t.get("volatility_annual_pct"), t.get("max_drawdown_90d_pct")
        if vol is not None:
            (bad if vol >= 90 else good).append(f"μεταβλητότητα {plain_pct(vol, 0)} τον χρόνο" + (" (πολύ υψηλή)" if vol >= 90 else ""))
        if dd is not None and dd >= 30:
            bad.append(f"έχει πέσει έως {plain_pct(dd, 0)} από την κορυφή του μέσα σε 90 ημέρες")
        lines = [f"{a.symbol} — {a.name}"]
        lines += [f"✓ {x}" for x in good] + [f"⚠ {x}" for x in bad]
        if not checked:
            lines.append("Οι πηγές των θεμελιωδών δεν απάντησαν τώρα, οπότε αυτά δεν ελέγχθηκαν.")
        out.append("\n".join(lines))
    out.append("Κανένα κρυπτονόμισμα δεν είναι «ασφαλές» όπως μια κατάθεση. Ο έλεγχος πιάνει γνωστά σημάδια, δεν εγγυάται ότι δεν υπάρχει πρόβλημα.")
    return Section("\n\n".join(out), [asset_link(a) for a in ctx.assets[:2]], [f"Θεμελιώδη του {ctx.assets[0].symbol}", "Πόσα μπορώ να βάλω;"], ["Σάρωση", "Θεμελιώδη", "Ειδήσεις RSS"])


def fundamentals(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    if not ctx.assets:
        return _which_coin(ctx, "τα θεμελιώδη")
    out = []
    for a in ctx.assets[:2]:
        lines = [f"{a.symbol} — {a.name}", f"Κεφαλαιοποίηση {big(a.market_cap_eur)} €" + (f" (#{a.rank})" if a.rank else "") + f" · όγκος 24ω {big(a.volume_24h_eur)} €."]
        cached = ctx.live.fundamentals(ctx.db, a.coingecko_id)
        if cached is None:
            lines.append("Οι πηγές των υπόλοιπων θεμελιωδών δεν απάντησαν τώρα. Δοκίμασε ξανά σε λίγα λεπτά.")
            out.append("\n".join(lines))
            continue
        v = fundamentals_svc.view(ctx.db, cached)
        tk, defi, gh = v["tokenomics"], v["defi"] or {}, v["github"] or {}
        if tk.get("circulating"):
            s = f"Κυκλοφορούν {big(tk['circulating'])} νομίσματα"
            s += f", το {plain_pct(tk['circulating_pct_of_max'], 0)} του μέγιστου ({big(tk['max'])})" if tk.get("circulating_pct_of_max") is not None else ", χωρίς γνωστό μέγιστο όριο" if not tk.get("max") else ""
            lines.append(s + ".")
        if tk.get("fdv_to_mcap"):
            r = tk["fdv_to_mcap"]
            lines.append(f"FDV / κεφαλαιοποίηση: {num(r)}" + (" (πολλά νομίσματα δεν έχουν βγει ακόμα στην αγορά: πιθανή πίεση στην τιμή)." if r >= 2 else "."))
        if defi.get("tvl_usd"):
            lines.append(f"TVL: {big(defi['tvl_usd'])} $ (30ημ {pct(defi.get('tvl_change_30d_pct'))}).")
        commits = gh.get("commits_90d") or gh.get("commits_4w")
        if commits is not None:
            lines.append(f"Δραστηριότητα στο GitHub: {commits} commits.")
        if v.get("categories"):
            lines.append("Κατηγορίες: " + ", ".join(v["categories"][:4]) + ".")
        lines.append("Κόκκινες σημαίες: " + ("; ".join(f["label"] for f in v["red_flags"]) if v["red_flags"] else "καμία στα δεδομένα που έχω") + ".")
        if v.get("errors"):
            lines.append("Δεν απάντησαν: " + ", ".join(v["errors"]) + ", άρα κάτι μπορεί να λείπει.")
        out.append("\n".join(lines))
    s = ctx.assets[0].symbol
    return Section("\n\n".join(out), [asset_link(a) for a in ctx.assets[:2]], ["Τι είναι το FDV;", f"Είναι ασφαλές το {s};"], ["CoinGecko", "DeFiLlama", "GitHub"])


def compare(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    assets = ctx.assets[:4]
    if len(assets) == 1 and assets[0].symbol != "BTC" and (btc := ctx.asset("BTC")):
        assets = [assets[0], btc]
    if (not assets or ctx.plan.followup and len(assets) == 1) and nlu.has(ctx.plan.tokens, *CALM):
        return screen(ctx)  # «ποιο είναι πιο ασφαλές;», of all of them
    if len(assets) < 2:
        return _which_coin(ctx, "να συγκρίνω (γράψε δύο ή περισσότερα)")

    def t(a: AssetAssessment, k: str) -> float | None:
        return (a.technical or {}).get(k)

    metrics: list[tuple[str, Callable[[AssetAssessment], float | None], Callable[[float | None], str], bool | None]] = [
        ("Τιμή", lambda a: a.price_eur, eur, None),
        ("24 ώρες", lambda a: a.change_24h_pct, pct, True),
        ("7 ημέρες", lambda a: a.change_7d_pct, pct, True),
        ("30 ημέρες", lambda a: t(a, "change_30d_pct"), pct, True),
        ("Τεχνικό σκορ", lambda a: a.technical_score, lambda v: "—" if v is None else f"{v:.0f}/100", True),
        ("RSI", lambda a: t(a, "rsi_14"), lambda v: num(v, 0), None),
        ("Κεφαλαιοποίηση", lambda a: a.market_cap_eur, lambda v: big(v) + (" €" if v is not None else ""), True),
        ("Μεταβλητότητα (έτος)", lambda a: t(a, "volatility_annual_pct"), lambda v: plain_pct(v, 0), False),
        ("Μέγ. πτώση 90 ημερών", lambda a: t(a, "max_drawdown_90d_pct"), lambda v: plain_pct(v, 0), False),
    ]  # fmt: skip
    lines = [" ή ".join(a.symbol for a in assets) + ", από τη σάρωση " + ctx.scan_age + ":"]
    for label, get, show, high in metrics:
        vals = [get(a) for a in assets]
        if all(v is None for v in vals):
            continue
        best = None
        if high is not None and all(v is not None for v in vals):
            top = (max if high else min)(v for v in vals if v is not None)
            if sum(show(v) == show(top) for v in vals) == 1:  # equal as shown: nobody wins
                best = vals.index(top)
        lines.append(f"• {label}: " + " · ".join(f"{a.symbol} {show(v)}{' ★' if i == best else ''}" for i, (a, v) in enumerate(zip(assets, vals, strict=True))))
    trend = []
    for a in assets:
        p, e = t(a, "price"), t(a, "ema_200")
        if p and e:
            trend.append(f"{a.symbol} {'πάνω' if p > e else 'κάτω'} από τον μέσο όρο των 200 ημερών")
    if trend:
        lines.append("• Τάση: " + " · ".join(trend))
    for a in assets:
        flags, _ = red_flags(ctx, a)
        if flags or a.stage == "filtered":
            lines.append(f"⚠ {a.symbol}: " + "; ".join(flags or [REASON_EL.get(r, r) for r in a.reasons or []]))
    lines.append("★ = καλύτερο σε αυτό το μέγεθος. Για μεταβλητότητα και πτώση, καλύτερο είναι το μικρότερο.")
    if not any(a.stage == "candidate" for a in assets):
        lines.append("Κανένα από αυτά δεν είναι υποψήφιο αυτή τη στιγμή.")
    return Section("\n".join(lines), [asset_link(a) for a in assets[:3]], [f"Θεμελιώδη του {assets[0].symbol}", f"Ειδήσεις για {assets[1].symbol}"], ["Σάρωση"])


# ---------------------------------------------------------------- search over all coins


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    cues: tuple[str, ...]
    get: Callable[[AssetAssessment], float | None]
    show: Callable[[float | None], str]
    analysed_only: bool = False


def _tech(key: str) -> Callable[[AssetAssessment], float | None]:
    return lambda a: (a.technical or {}).get(key)


METRICS: tuple[Metric, ...] = (
    Metric("rsi", "RSI", ("rsi", "ρσι", "υπερπουλημεν*", "υπεραγορασμεν*", "oversold", "overbought"), _tech("rsi_14"), lambda v: num(v, 0), True),
    Metric("score", "τεχνικό σκορ", ("σκορ", "score", "βαθμολογ*", "δυνατ*", "αδυναμ*", "καλυτερ*"), lambda a: a.technical_score, lambda v: "—" if v is None else f"{v:.0f}/100", True),
    Metric("volatility", "μεταβλητότητα", ("μεταβλητ*", "volatil*", "ηρεμ*", "σταθερ*", "ασταθ*"), _tech("volatility_annual_pct"), lambda v: plain_pct(v, 0), True),
    Metric("mcap", "κεφαλαιοποίηση", ("κεφαλαιοποιησ*", "market cap", "mcap", "μεγαλυτερα νομισματα|crypto|κρυπτο*", "μεγαλα"), lambda a: a.market_cap_eur, lambda v: big(v) + " €"),
    Metric("volume", "όγκος 24ω", ("ογκο*", "volume", "συναλλαγ*"), lambda a: a.volume_24h_eur, lambda v: big(v) + " €"),
    Metric("price", "τιμή", ("φθην*", "φτην*", "ακριβ*", "τιμη", "ευρω", "λεπτ*"), lambda a: a.price_eur, eur),
    Metric("change_30d", "μεταβολή 30 ημερών", ("μηνα", "μηνασ", "30 μερεσ|ημερεσ", "month"), _tech("change_30d_pct"), pct, True),
    Metric("change_7d", "μεταβολή 7 ημερών", ("εβδομαδα*", "βδομαδα*", "7 μερεσ|ημερεσ", "week"), lambda a: a.change_7d_pct, pct),
    Metric("change_24h", "μεταβολή 24ω", (nlu.MOVE, "winners|gainers|losers|movers", "σημερα", "24ωρο"), lambda a: a.change_24h_pct, pct),
)  # fmt: skip
BELOW = "κατω|μικροτερ*|χαμηλοτερ*|λιγοτερ*|μεχρι|under|below"
ABOVE = "πανω|μεγαλυτερ*|υψηλοτερ*|τουλαχιστον|over|above|περισσοτερ*"
RISKY = ("υψηλ*|μεγαλ*|πολυ ρισκ*|κινδυν*", "επικινδυν*", "risky|riskiest|high risk")
CALM = ("χαμηλ*|μικρ*|λιγοτερ* ρισκ*|κινδυν*|επικινδυν*", "ασφαλ*", "αρχαρι*", "low risk", "safe|safest")
LOW_FIRST = ("χαμηλ*", "μικρ*", "φθην*", "φτην*", nlu.DOWN, "υπερπουλημεν*", "oversold", "losers", "χειροτερ*", "αδυναμ*", "λιγοτερ*", "ηρεμ*", "σταθερ*")


def screen(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    tk = ctx.plan.tokens
    named = [m for m in METRICS if nlu.has(tk, *m.cues)]
    # "biggest losers this week" names a period and a move: the period wins.
    periods = [m for m in named if m.key in ("change_30d", "change_7d")]
    if periods and any(m.key == "change_24h" for m in named):
        named = [m for m in named if m.key != "change_24h"]
    moving = nlu.has(tk, nlu.MOVE, "winners|gainers|losers|movers")
    others = [m for m in named if not m.key.startswith("change")]
    # «ποια έχουν χαμηλό ρίσκο;»: the calmest ones that passed the safety filters.
    calm = not others and not moving and nlu.has(tk, *CALM)
    if calm:
        named = others = [m for m in METRICS if m.key == "volatility"]
    risky = not calm and not others and not moving and nlu.has(tk, *RISKY)
    if risky:
        named = others = [m for m in METRICS if m.key == "volatility"]
    elif not named and ctx.plan.amount_eur is not None and nlu.has(tk, BELOW, ABOVE):
        named = others = [m for m in METRICS if m.key == "price"]  # «νομίσματα κάτω από 1 €»
    elif not calm and not named and nlu.has(tk, "μεγαλυτερ*", "biggest", "largest"):
        named = others = [m for m in METRICS if m.key == "mcap"]
    main = (named and (next((m for m in named if m.key.startswith("change")), None) if moving else None)) or (others or named or [METRICS[1]])[0]
    rows = list(ctx.rows)
    notes: list[str] = []
    if calm:
        rows = [a for a in rows if a.status != "HIGH RISK" and (main.get(a) or 1e9) < 90]
        notes.append("χωρίς όσα έχουν υψηλό ρίσκο")
    ema = nlu.has(tk, "ema*|εμα*", "κινητ* μεσ*", "μεσο ορο")
    if ema:
        want_above = not nlu.has(tk, f"{BELOW} ema*|εμα*|απο")
        rows = [a for a in rows if (a.technical or {}).get("ema_200") and ((a.technical["price"] > a.technical["ema_200"]) == want_above)]  # type: ignore[index]
        notes.append(f"{'πάνω' if want_above else 'κάτω'} από τον μέσο όρο των 200 ημερών")
        if not others:
            main = METRICS[1]
    number = ctx.plan.number if ctx.plan.number is not None else ctx.plan.percent if ctx.plan.percent is not None else ctx.plan.amount_eur
    has_low, has_high = nlu.has(tk, BELOW), nlu.has(tk, ABOVE)
    if number is not None and ctx.plan.percent is None and ctx.plan.amount_eur is None and not nlu.number_after(tk, BELOW, ABOVE):
        has_low = has_high = False  # «τα 5 μεγαλύτερα» counts, it does not filter
    limit = 8
    if calm and nlu.has(tk, "καλα", "ανεβ*", "ανοδ*", "κερδ*"):
        rows = [a for a in rows if ((a.technical or {}).get("change_30d_pct") or 0) > 0]
        notes.append("ανέβηκαν στις 30 ημέρες")
    if number is not None and not ema and (has_low or has_high) and not (main.key == "score" and not nlu.has(tk, *METRICS[1].cues)):
        n = number
        if main.key.startswith("change") and nlu.has(tk, nlu.DOWN):
            n = -abs(n)
            rows = [a for a in rows if (v := main.get(a)) is not None and v <= n]
            notes.append(f"{main.label} {pct(n)} ή χειρότερα")
        else:
            if main.key in ("mcap", "volume"):
                n *= 1e9 if nlu.has(tk, "δισ*|billion*") else 1e6 if nlu.has(tk, "εκατ*|million*") else 1
            low = has_low and not (has_high and nlu.has(tk, f"{ABOVE} απο"))
            rows = [a for a in rows if (v := main.get(a)) is not None and (v < n if low else v > n)]
            notes.append(f"{main.label} {'κάτω' if low else 'πάνω'} από {main.show(n)}")
    elif number is not None and 1 <= number <= 25 and not ema:
        limit = int(number)
    if nlu.has(tk, "υπερπουλημεν*", "oversold") and number is None:
        rows = [a for a in rows if (v := main.get(a)) is not None and v < 30]
        notes.append("RSI κάτω από 30")
    elif nlu.has(tk, "υπεραγορασμεν*", "overbought") and number is None:
        rows = [a for a in rows if (v := main.get(a)) is not None and v > 70]
        notes.append("RSI πάνω από 70")
    if nlu.has(tk, "revolut*", "πλατφορμα*", "ρεβολουτ"):
        known = any(a.venue_available is not None for a in ctx.rows)
        if known:
            rows = [a for a in rows if a.venue_available]
            notes.append("διαθέσιμα στην πλατφόρμα σου")
        else:
            notes.append("δεν ξέρω ποια έχει η πλατφόρμα σου, συμπλήρωσε τη λίστα στις Πλατφόρμες")
    only_safe = main.key != "mcap" and not moving
    if only_safe:
        rows = [a for a in rows if a.stage != "filtered"]
    rows = [a for a in rows if main.get(a) is not None]
    low_first = calm or not risky and nlu.has(tk, *LOW_FIRST) and not nlu.has(tk, "μεγαλυτερ* κεφαλαιοποιησ*|ογκο*|σκορ")
    if number is not None and notes and has_low and not has_high:
        low_first = True
    rows.sort(key=lambda a: main.get(a) or 0, reverse=not low_first)
    pool = sum(1 for a in ctx.rows if main.get(a) is not None)
    head = f"{main.label[0].upper()}{main.label[1:]}, {'από το χαμηλότερο' if low_first else 'από το υψηλότερο'}"
    head += (" · φίλτρο: " + ", ".join(notes) if notes else "") + f" (σάρωση {ctx.scan_age}, σε {pool} νομίσματα)"
    if not rows:
        return Section(head + ":\nΚανένα νόμισμα δεν ταιριάζει.", [("Όλος ο πίνακας", "/research")], ["Ποια ανέβηκαν πιο πολύ σήμερα;", "Ποια έχουν το καλύτερο σκορ;"], ["Σάρωση"])
    lines = [head + ":"]
    for i, a in enumerate(rows[:limit], 1):
        extra = f", 24ω {pct(a.change_24h_pct)}" if not main.key.startswith("change") else f", {rate(a.price_eur)}" if main.key != "price" else ""
        lines.append(f"{i}. {a.symbol} ({a.name}): {main.show(main.get(a))}{extra}" + (" ⚠ κόπηκε στα φίλτρα" if a.stage == "filtered" else ""))
    if calm:
        lines.append("Χαμηλό ρίσκο εδώ σημαίνει μικρότερες διακυμάνσεις και ότι πέρασαν τα φίλτρα ασφάλειας. Μπορούν και πάλι να πέσουν πολύ: κανένα κρυπτονόμισμα δεν είναι ασφαλές όπως μια κατάθεση.")
    if risky:
        named_so = [a.symbol for a in ctx.rows if a.status == "HIGH RISK"]
        lines.append(("Η έρευνα τα έχει σημειώσει ως υψηλό ρίσκο: " + ", ".join(named_so[:8]) + ". " if named_so else "") + "Όσο μεγαλύτερη η μεταβλητότητα, τόσο πιο απότομα πέφτουν. Η εφαρμογή τούς δίνει μικρότερο ποσό ή κανένα.")
    if len(rows) > limit and notes:
        lines.append(f"…και άλλα {len(rows) - limit}.")
    if main.key == "price":
        lines.append("Η χαμηλή τιμή δεν σημαίνει φθηνό: μετράει η κεφαλαιοποίηση, όχι πόσα δεκαδικά έχει.")
    elif moving:
        lines.append("Ό,τι ήδη ανέβηκε πολύ συχνά γυρίζει απότομα: δεν είναι σήμα αγοράς." if not low_first else "Η μεγάλη πτώση δεν το κάνει ευκαιρία από μόνη της.")
    first = rows[0].symbol
    return Section("\n".join(lines), [("Όλος ο πίνακας", "/research"), asset_link(rows[0])], [f"Πες μου για το {first}", f"Γιατί κινήθηκε το {first};"], ["Σάρωση"])


# ---------------------------------------------------------------- market and signals


def cycle_line(ctx: Ctx) -> str:
    c = ctx.cycle
    assert c is not None
    s = f"Τελευταία σάρωση {ctx.scan_age}: εξέτασα {c.universe_size} νομίσματα, πέρασαν τα φίλτρα {c.passed_filters}, ανέλυσα σε βάθος {c.analysed}."
    failed = [w for w in c.data_warnings or [] if not w.startswith("venue_listing_unknown:")]
    return s + (" Κάποιες πηγές δεν απάντησαν, οπότε μερικά δεδομένα λείπουν." if failed else "")


def market(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    m = ctx.cycle.market or {}
    lines = [
        f"Κλίμα αγοράς: {REGIME_EL.get(m.get('regime') or 'unknown', 'άγνωστο')}.",
        f"• Συνολική κεφαλαιοποίηση {big(m.get('total_market_cap_eur'))} € ({pct(m.get('market_cap_change_24h_pct'))} σε 24 ώρες)",
        f"• Κυριαρχία BTC {plain_pct(m.get('btc_dominance_pct'))}",
        f"• Πάνω από τον EMA50 είναι το {plain_pct(m.get('breadth_pct'), 0)} των νομισμάτων που ανέλυσα",
    ]
    for s in ("BTC", "ETH"):
        if (a := ctx.asset(s)) is not None:
            lines.append("• " + _price_line(ctx, a)[0])
    if ctx.trend.get("state") == "below":
        lines.append(f"Το Bitcoin είναι {plain_pct(abs(ctx.trend['gap_pct']))} κάτω από τον μέσο όρο των 200 ημερών, γι' αυτό δεν βγαίνουν νέα σήματα.")
    lines.append(cycle_line(ctx))
    return Section("\n".join(lines), [("Αγορά", "/market"), ("Κέντρο Έρευνας", "/research")], ["Γιατί κινήθηκε έτσι η αγορά;", "Ποια ανέβηκαν πιο πολύ σήμερα;", "Τι άλλαξε από χθες;"], ["Σάρωση", "CoinGecko", "Binance"])


def _pushes(f: dict[str, Any]) -> str:
    if f["pressure"] == "usual":
        s = f"οι αγοραστές που βιάστηκαν ήταν το {plain_pct(f['buyers_pct'])} του όγκου της εβδομάδας, όσο συνήθως ({plain_pct(f['usual_pct'])})"
    else:
        who = "αγοραστές" if f["pressure"] == "buyers" else "πωλητές"
        s = f"πιέζουν οι {who} περισσότερο από το συνηθισμένο: οι βιαστικές αγορές ήταν το {plain_pct(f['buyers_pct'])} του όγκου, με συνηθισμένο το {plain_pct(f['usual_pct'])}"
    size = {"bigger": "μεγαλύτερες από", "smaller": "μικρότερες από", "usual": "όσο"}[f["trades"]]
    return s + f". Οι συναλλαγές είναι {size} το συνηθισμένο (×{num(f['trade_ratio'])})"


def who_pushes(ctx: Ctx) -> Section:
    """Buyers or sellers in a hurry. What happened on Binance, never who did it."""
    if ctx.cycle is None:
        return _no_cycle()
    page = ("Smart Money", "/smart-money")
    source = ["Binance", "Σάρωση"]
    honest = "Δεν ξέρω ποιος είναι πίσω από κάθε συναλλαγή, και στο παρελθόν αυτό δεν πρόβλεψε την επόμενη εβδομάδα. Δες το σαν εικόνα, όχι σαν σήμα."
    asked = [(s, ctx.asset(s)) for s in ctx.plan.coins[:3]]
    if asked:
        lines = []
        for s, a in asked:
            f = ((a.technical or {}) if a else {}).get("flow")
            lines.append(f"{s}: {_pushes(f)}." if f else f"{s}: δεν έχω στοιχεία συναλλαγών από την τελευταία σάρωση, ή το ιστορικό του είναι μικρό.")
        links = [asset_link(a) for _, a in asked if a]
        return Section("\n".join([*lines, honest]), [*links[:2], page], ["Πού πιέζουν οι αγοραστές;", f"Πες μου για το {asked[0][0]}"], source)
    m = (ctx.cycle.market or {}).get("flow")
    if not m:
        return Section("Δεν έχω ακόμα στοιχεία για το ποιος πιέζει την τιμή. Θα υπάρχουν μετά την επόμενη σάρωση.", [page, ("Κέντρο Έρευνας", "/research")], ["Πότε είναι η επόμενη σάρωση;"], source)
    side = "περισσότερο οι αγοραστές" if m["buyers_pct"] > 50 else "περισσότερο οι πωλητές" if m["buyers_pct"] < 50 else "το ίδιο και οι δύο"
    lines = [f"Στα {m['coins']} νομίσματα που ανέλυσα, αυτή την εβδομάδα βιάστηκαν {side}: οι βιαστικές αγορές ήταν το {plain_pct(m['buyers_pct'])} του όγκου."]
    rows = sorted((a for a in ctx.rows if a.stage != "filtered" and (a.technical or {}).get("flow")), key=lambda a: -(a.volume_24h_eur or 0))
    for key, value, title in (("pressure", "buyers", "Ασυνήθιστα πολλοί βιαστικοί αγοραστές"), ("pressure", "sellers", "Ασυνήθιστα πολλοί βιαστικοί πωλητές"), ("trades", "bigger", "Μεγαλύτερες συναλλαγές από το συνηθισμένο")):
        names = [a.symbol for a in rows if (a.technical or {})["flow"][key] == value]
        if names:
            lines.append(f"• {title}: " + ", ".join(names[:6]) + ((" και ένα ακόμα" if len(names) == 7 else f" και άλλα {len(names) - 6}") if len(names) > 6 else ""))
    if len(lines) == 1:
        lines.append("• Κανένα νόμισμα δεν ξεφεύγει από το συνηθισμένο του.")
    return Section("\n".join([*lines, honest]), [page, ("Αγορά", "/market")], ["Ποιοι σπρώχνουν το BTC;", "Πώς πάει η αγορά;"], source)


def _nearest(ctx: Ctx, n: int = 3) -> list[AssetAssessment]:
    """Best technical scores that did not become candidates."""
    rows = [a for a in ctx.rows if a.stage != "filtered" and a.stage != "candidate" and a.technical_score is not None]
    return sorted(rows, key=lambda a: -(a.technical_score or 0))[:n]


def _waited(ctx: Ctx) -> list[str]:
    """How long the rule waits already, and how long it has waited before."""
    g = btc_gate.view(paper.BinancePrices(ctx.live.binance)) if ctx.live.binance else None
    if g is None or g["state"] != "below":
        return []
    b = g["before"]
    line = f"Περιμένει από τις {date.fromisoformat(g['since']):%d/%m/%Y} ({count(g['days'], 'ημέρα', 'ημέρες')})."
    if b["long"]:
        line += (
            f" Από το {b['from'][:4]} έχει ξαναμείνει κάτω {b['long_days']} ημέρες ή περισσότερο {count(b['long'], 'φορά', 'φορές')}: "
            f"οι μισές κράτησαν ως {b['median']} ημέρες, η μεγαλύτερη {b['longest']}."
        )
    return [line]


def btc_trend(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    t = ctx.trend
    state = t.get("state", "unknown")
    if state == "below":
        need = (t["ema_200"] / t["close"] - 1) * 100
        lines = [
            f"Δεν βγάζω νέα σήματα γιατί το Bitcoin έκλεισε {plain_pct(abs(t['gap_pct']))} κάτω από τον EMA200 (τον μέσο όρο των 200 ημερών).",
            f"Θα ξαναρχίσουν μόλις κλείσει ημέρα πάνω του. Με τον σημερινό μέσο όρο θέλει περίπου {pct(need)}. Ο μέσος όρος όμως κατεβαίνει κι αυτός όσο περνούν οι μέρες, άρα στην πράξη θα χρειαστεί μικρότερη άνοδος.",
            *_waited(ctx),
            "Πότε θα γίνει δεν το ξέρει κανείς. Θα σου έρθει ειδοποίηση την ημέρα που θα αλλάξει.",
            "Γιατί έτσι: στη μελέτη σε 45 νομίσματα ο κανόνας αυτός έχασε πολύ λιγότερα από τον παλιό (−0,8% αντί −32% στα 2024–2026).",
        ]
    elif state == "above":
        lines = [f"Το Bitcoin είναι {plain_pct(abs(t['gap_pct']))} πάνω από τον μέσο όρο των 200 ημερών, άρα επιτρέπονται νέα σήματα."]
        lines.append(f"Στην τελευταία σάρωση βγήκαν {count(ctx.cycle.candidates or 0, 'υποψήφιο', 'υποψήφια')}." if ctx.cycle.candidates else "Απλώς κανένα νόμισμα δεν πέρασε όλους τους ελέγχους αυτή τη φορά.")
    else:
        lines = ["Η τάση του Bitcoin ήταν άγνωστη στην τελευταία σάρωση (δεν ήρθαν τα δεδομένα του). Χωρίς αυτήν δεν βγάζω σήματα: το άγνωστο δεν το θεωρώ ποτέ καλό."]
    near = [a for a in _nearest(ctx) if (a.technical_score or 0) >= 65]
    if near and state != "above":
        lines.append("Τεχνικά στέκουν καλύτερα τώρα: " + ", ".join(f"{a.symbol} ({a.technical_score})" for a in near) + ". Περιμένουν κι αυτά το Bitcoin.")
    return Section("\n".join(lines), [("Κορυφαίες Ευκαιρίες", "/opportunities"), ("Backtesting Lab", "/backtesting")], ["Πώς δουλεύει ο κανόνας;", "Ποια έχουν το καλύτερο σκορ;"], ["Σάρωση", "Μελέτη 0.9"])


def candidates(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return _no_cycle()
    rows = sorted((a for a in ctx.rows if a.stage == "candidate"), key=lambda a: a.rank_in_cycle or 0)
    lines = [cycle_line(ctx), ""]
    if not rows:
        if ctx.trend.get("state") == "below":
            lines.append("Κανένα υποψήφιο τώρα: το Bitcoin έκλεισε κάτω από τον μέσο όρο των 200 ημερών και ο κανόνας λέει να περιμένουμε. Κρατάμε μετρητά.")
        elif ctx.trend.get("state") == "unknown":
            lines.append("Κανένα υποψήφιο: η τάση του Bitcoin ήταν άγνωστη και χωρίς αυτήν δεν βγάζω σήματα.")
        else:
            lines.append("Κανένα νόμισμα δεν πέρασε όλους τους ελέγχους αυτή τη φορά. Είναι αποδεκτό αποτέλεσμα: όταν δεν υπάρχει καθαρή ευκαιρία, κρατάμε μετρητά.")
        near = _nearest(ctx)
        if near:
            lines += ["Τα τρία με το καλύτερο τεχνικό σκορ, μόνο για παρακολούθηση:"] + [
                f"• {a.symbol} ({a.name}): σκορ {a.technical_score}/100, {STATUS_EL.get(a.status or '', '—')}" for a in near
            ]
        lines.append(NO_ADVICE)
        return Section("\n".join(lines), [("Κορυφαίες Ευκαιρίες", "/opportunities"), ("Κέντρο Έρευνας", "/research")], ["Πότε θα ξαναβγούν σήματα;", f"Πες μου για το {near[0].symbol}" if near else "Πώς πάει η αγορά;"], ["Σάρωση"])
    lines.append("Υποψήφια για περαιτέρω έρευνα:")
    for a in rows[:5]:
        t = a.technical or {}
        lines.append(f"• {a.symbol} ({a.name}): σκορ {a.technical_score}/100, τιμή {rate(a.price_eur)}, στήριξη {rate(t.get('support_eur'))}, ακύρωση κάτω από {rate(t.get('invalidation_eur'))}, {STATUS_EL.get(a.status or '', a.status)}")
    lines += ["", NO_ADVICE, "Πριν από οποιαδήποτε κίνηση δες γράφημα, θεμελιώδη και ειδήσεις στη σελίδα του νομίσματος."]
    s = rows[0].symbol
    return Section("\n".join(lines), [("Κορυφαίες Ευκαιρίες", "/opportunities"), asset_link(rows[0])], [f"Είναι ασφαλές το {s};", f"Πόσα να βάλω στο {s};", f"Στηρίξεις και stop για το {s}"], ["Σάρωση"])


AWAY = re.compile(r"\b(?:ελειπα|ελειψα|τελευταια φορα)\b")


def _away(ctx: Ctx) -> list[str]:
    """«Τι έγινε όσο έλειπα;»: the owner's own part, since they last opened the digest."""
    if not AWAY.search(" ".join(t.folded for t in ctx.plan.tokens)) or (since := since_visit.last(ctx.db, ctx.user)) is None:
        return []
    f = since_visit.facts(ctx.db, ctx.user, paper.BinancePrices(ctx.live.binance), since, utcnow())
    lines = [f"Από την τελευταία φορά που άνοιξες τη σύνοψη, {ago(since)}:"]
    if m := f["mine"]:
        lines.append(f"• Τα νομίσματά σου: {_signed(m['eur'])}" + (f" ({pct(m['pct'])})" if m["pct"] is not None else "") + (f". Το Bitcoin: {pct(f['btc_pct'])}." if f["btc_pct"] is not None else "."))
        if m["missing"]:
            lines[-1] += f" Χωρίς {', '.join(m['missing'])}: λείπει μια τιμή."
    lines += [f"• {n['title']}" for n in f["messages"]]
    if (more := f["told"] - len(f["messages"])) > 0:
        lines.append(f"• Και {count(more, 'ειδοποίηση', 'ειδοποιήσεις')} ακόμα.")
    return [*lines, ""] if len(lines) > 1 else []


def changes(ctx: Ctx) -> Section:
    links = [("Ημερήσια Σύνοψη", "/")]
    r = daily_report.latest(ctx.db)
    if ctx.cycle is None:
        return _no_cycle()
    lines = []
    away = _away(ctx)
    prev = ctx.db.scalar(
        select(ResearchCycle)
        .where(ResearchCycle.status.in_(("completed", "partial")), ResearchCycle.started_at <= ctx.cycle.started_at - timedelta(hours=20))
        .order_by(ResearchCycle.id.desc())
        .limit(1)
    )
    if prev is None:
        prev = ctx.db.scalar(select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial")), ResearchCycle.id < ctx.cycle.id).order_by(ResearchCycle.id).limit(1))
    if prev is not None:
        old = {a.coingecko_id: a for a in ctx.db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == prev.id))}
        lines.append(f"Σύγκριση με τη σάρωση {ago(prev.finished_at or prev.started_at)}:")
        pm, cm = prev.market or {}, ctx.cycle.market or {}
        if pm.get("regime") != cm.get("regime"):
            lines.append(f"• Το κλίμα άλλαξε από {REGIME_EL.get(pm.get('regime') or 'unknown')} σε {REGIME_EL.get(cm.get('regime') or 'unknown')}.")
        ps, cs = (pm.get("btc_trend") or {}).get("state"), ctx.trend.get("state")
        if ps and cs and ps != cs and cs != "unknown":
            lines.append(f"• Το Bitcoin πέρασε {'πάνω' if cs == 'above' else 'κάτω'} από τον μέσο όρο των 200 ημερών.")
        now_c = {a.symbol for a in ctx.rows if a.stage == "candidate"}
        old_c = {a.symbol for a in old.values() if a.stage == "candidate"}
        if now_c - old_c:
            lines.append("• Νέα υποψήφια: " + ", ".join(sorted(now_c - old_c)) + ".")
        if old_c - now_c:
            lines.append("• Δεν είναι πια υποψήφια: " + ", ".join(sorted(old_c - now_c)) + ".")
        moves, scores = [], []
        for a in ctx.rows:
            o = old.get(a.coingecko_id)
            if o is None or a.stage == "filtered":
                continue
            if a.price_eur and o.price_eur:
                moves.append(((a.price_eur / o.price_eur - 1) * 100, a.symbol))
            if a.technical_score is not None and o.technical_score is not None and abs(a.technical_score - o.technical_score) >= 10:
                scores.append((a.technical_score - o.technical_score, a.symbol, o.technical_score, a.technical_score))
        moves.sort(key=lambda x: -abs(x[0]))
        if moves:
            lines.append("• Μεγαλύτερες κινήσεις: " + ", ".join(f"{s} {pct(v)}" for v, s in moves[:4]) + ".")
        scores.sort(key=lambda x: -abs(x[0]))
        if scores:
            lines.append("• Σκορ που άλλαξαν: " + ", ".join(f"{s} {o}→{n}" for _, s, o, n in scores[:4]) + ".")
        if len(lines) == 1:
            lines.append("• Τίποτα σημαντικό.")
    else:
        lines.append("Έχω μόνο μία σάρωση μέχρι τώρα, οπότε δεν υπάρχει προηγούμενη για σύγκριση.")
    fresh = [n for n in _recent_news(ctx, 1) if news.flags_of(n)][:2]
    if fresh:
        lines += ["Ειδήσεις κινδύνου του τελευταίου 24ώρου:"] + [_news_line(n) for n in fresh]
    if r is not None:
        lines.append(f"Η τελευταία ημερήσια σύνοψη είναι της {r.day:%d/%m}.")
    return Section("\n".join(away + lines), links, ["Γιατί κινήθηκε έτσι η αγορά;", "Τι βρήκες σήμερα;"], ["Σαρώσεις", "Ειδήσεις RSS"], bool(away))


# ---------------------------------------------------------------- news search


def _recent_news(ctx: Ctx, days: int) -> list[NewsItem]:
    ctx.live.refresh_news(ctx.db)
    return list(
        ctx.db.scalars(select(NewsItem).where(NewsItem.published_at >= utcnow() - timedelta(days=days)).order_by(NewsItem.published_at.desc()).limit(400))
    )


# The headlines are in English: what the owner may write -> what to search for.
TOPICS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("hack*", "χακ*", "κλοπ*", "κλεψ*", "παραβιασ*"), ("hack", "exploit", "stolen", "breach", "drain", "attack")),
    (("νομο*", "ρυθμισ*", "ρυθμιστ*", "sec", "νομοθεσ*", "κανονισμ*", "mica"), ("regulat", "sec ", "sec,", "cftc", "bill", "law", "mica", "senate", "congress")),
    (("etf*", "ετφ"), ("etf",)),
    (("fed", "επιτοκι*", "πληθωρισμ*", "οικονομια", "τραπεζ*"), ("fed", "rate cut", "interest rate", "inflation", "central bank", "bank")),
    (("πολεμο*", "γεωπολιτικ*", "δασμ*"), ("war", "tariff", "sanction", "geopolit")),
    (("δικαστηρ*", "μηνυσ*", "δικη", "απατ*"), ("lawsuit", "court", "sued", "fraud", "charged", "ruling")),
    (("stablecoin*", "tether", "τεθερ", "usdt", "usdc"), ("stablecoin", "tether", "usdt", "usdc", "circle")),
    (("defi", "ντιφαι"), ("defi", "lending", "protocol")),
    (("ανταλλακτηρ*", "binance", "coinbase", "kraken", "revolut"), ("exchange", "binance", "coinbase", "kraken", "revolut")),
    (("τραμπ", "trump"), ("trump",)),
    (("εξορυξ*", "mining", "miner*"), ("mining", "miner", "hashrate")),
    (("quantum", "κβαντικ*"), ("quantum",)),
    (("αναβαθμισ*", "upgrade", "fork"), ("upgrade", "fork", "mainnet", "testnet")),
    (("ai", "τεχνητη νοημοσυνη"), (" ai ", "artificial intelligence")),
    (("ευρωπ*", "ελλαδα"), ("europe", "eu ", "greece", "greek", "ecb")),
    (("αμερικ*",), ("u.s.", "us ", "america", "white house")),
)  # fmt: skip


def news_search(ctx: Ctx) -> Section:
    links = [("Ειδήσεις", "/news")]
    items = _recent_news(ctx, 30)
    src = ["CoinDesk, Cointelegraph, Decrypt, Ethereum Blog (RSS)"]
    if not items:
        return Section("Δεν έχω ειδήσεις από τις τελευταίες 30 ημέρες. Άνοιξε τις «Ειδήσεις» για ανανέωση.", links, sources=src)
    if ctx.plan.coins:
        out = []
        for sym in ctx.plan.coins[:3]:
            a = ctx.asset(sym)
            name = (a.name if a else sym).lower()
            hits = [n for n in items if sym in (n.symbols or []) or re.search(rf"\b{re.escape(name)}\b", n.title.lower())][:5]
            out.append((f"Ειδήσεις για {sym}:\n" + "\n".join(_news_line(n) for n in hits)) if hits else f"Δεν βρήκα είδηση για {sym} τον τελευταίο μήνα στις πηγές μου.")
        s = ctx.plan.coins[0]
        return Section("\n\n".join(out), links + [asset_link(a) for a in ctx.assets[:1]], [f"Γιατί κινήθηκε το {s};", f"Είναι ασφαλές το {s};"], src)
    words: list[str] = []
    label: list[str] = []
    for cues, english in TOPICS:
        if nlu.has(ctx.plan.tokens, *cues):
            words += english
            label.append(english[0].strip())
    latin = [w for w in [*ctx.plan.topic, *(u.lower() for u in ctx.plan.unknown)] if re.fullmatch(r"[a-z0-9]{3,}", w) and w not in nlu.NOT_COINS]
    if _is_greek(ctx.plan) and latin:
        words += latin
        label += latin
    period = None  # «έγινε κάποιο hack σήμερα;» is about today, not about the month
    if words:
        midnight = utcnow().astimezone(ATHENS).replace(hour=0, minute=0, second=0, microsecond=0)
        if span := _span(ctx.plan.tokens, midnight):
            period = span
        elif nlu.says(ctx.plan.tokens, "σημερα"):
            period = "Σήμερα", midnight, midnight + timedelta(days=1)
        elif nlu.says(ctx.plan.tokens, "εβδομαδα|βδομαδα"):
            period = "Τις τελευταίες 7 ημέρες", midnight - timedelta(days=7), midnight + timedelta(days=1)
    if words:
        hits = [n for n in items if any(w in f" {n.title} {n.summary or ''} ".lower() for w in words)]
        shown = ", ".join(dict.fromkeys(label))
        if hits:
            within = [n for n in hits if period and n.published_at and period[1] <= n.published_at < period[2]]
            if period and not within:
                last = max(hits, key=lambda n: n.published_at.timestamp() if n.published_at else 0)
                return Section(f"{period[0]} δεν βρήκα κάτι για «{shown}» στις πηγές μου. Είναι λίγες, άρα δεν σημαίνει ότι δεν έγινε. Το πιο πρόσφατο που έχω:\n{_news_line(last)}", links, [f"Ειδήσεις για {label[0]}", "Υπάρχουν ειδήσεις κινδύνου;"], src)
            if period:
                return Section(f"{period[0]} βρήκα {count(len(within), 'άρθρο', 'άρθρα')} για «{shown}»:\n" + "\n".join(_news_line(n) for n in within[:6]) + "\nΜετράω από τίτλους: ένας τίτλος μπορεί να γράφει και για κάτι παλιότερο.", links, ["Υπάρχουν ειδήσεις κινδύνου;", "Πώς πάει η αγορά;"], src)
            hits.sort(key=lambda n: (not any(w in f" {n.title} ".lower() for w in words), -(n.published_at.timestamp() if n.published_at else 0)))
            return Section(f"Έψαξα {len(items)} άρθρα του τελευταίου μήνα για «{shown}». Βρήκα {len(hits)}:\n" + "\n".join(_news_line(n) for n in hits[:6]), links, ["Υπάρχουν ειδήσεις κινδύνου;", "Πώς πάει η αγορά;"], src)
        return Section(f"Έψαξα {len(items)} άρθρα του τελευταίου μήνα για «{shown}» και δεν βρήκα τίποτα. Οι πηγές μου είναι λίγες, άρα δεν σημαίνει ότι δεν υπάρχει.", links, ["Τι ειδήσεις υπάρχουν;"], src)
    risky = [n for n in items if news.flags_of(n) and n.published_at and n.published_at >= utcnow() - timedelta(days=3)][:3]
    rest = [n for n in items if n not in risky][: 6 - len(risky)]
    lines = (["Αυτά θέλουν προσοχή:"] + [_news_line(n) for n in risky] if risky else []) + ["Τελευταίες ειδήσεις:"] + [_news_line(n) for n in rest]
    return Section("\n".join(lines), links, ["Ειδήσεις για ETF", "Ειδήσεις για BTC", "Τι άλλαξε από χθες;"], src)


def _is_greek(plan: nlu.Plan) -> bool:
    return any(re.search(r"[α-ω]", t.folded) for t in plan.tokens)


# ---------------------------------------------------------------- money


def limits_facts(db: Session, user: User) -> dict[str, Any] | None:
    """Computed limits only (never the income/expense figures behind them)."""
    p = profile_svc.get_active_profile(db, user)
    if p is None:
        return None
    s = compute_summary(p)
    return {
        "phase": s.phase,
        "real_money_allowed": s.real_money_allowed,
        "crypto_monthly_cap_eur": s.crypto_monthly_cap,
        "max_monthly_loss_eur": s.max_monthly_loss,
        "months_to_full_reserve": s.months_to_full_reserve,
        "protection_profile": s.limits.key,
        "max_risk_per_position_pct": s.limits.max_risk_per_position_pct * 100,
        "drawdown_freeze_pct": s.limits.drawdown_freeze_pct * 100,
        "max_open_positions": s.limits.max_open_positions,
    }


def limits(ctx: Ctx) -> Section:
    lim = limits_facts(ctx.db, ctx.user)
    links = [("Διαχείριση Ρίσκου", "/risk"), ("Οικονομικό Προφίλ", "/finance")]
    if lim is None:
        return Section("Δεν έχεις εγκεκριμένο οικονομικό προφίλ ακόμα, οπότε δεν υπάρχουν όρια για επένδυση. Συμπλήρωσέ το στο Οικονομικό Προφίλ και έγκρινέ το.", links[1:])
    sc = sizing.build_context(ctx.db, ctx.user)
    raw = sc.portfolio["_raw"]
    private = bool(raw["recorded"])  # from here on the answer depends on what the owner has bought
    stop, cap = sizing.phase_blocker(sc.summary), sc.summary.crypto_monthly_cap if sc.summary else Decimal(0)
    if stop == "paper_only":
        head = "Αυτή την περίοδο χτίζεται το αποθεματικό έκτακτης ανάγκης, οπότε ΔΕΝ επιτρέπονται πραγματικά χρήματα σε crypto, μόνο paper trading."
        if lim["months_to_full_reserve"]:
            head += f" Υπολογίζω περίπου {lim['months_to_full_reserve']} μήνες μέχρι να γεμίσει."
    elif stop:
        head = f"Αυτόν τον μήνα το ποσό για crypto είναι 0 €. {sizing.BLOCKER_EL[stop]}"
    else:
        used, left = raw["regular_month"], sizing.budget_left(sc)
        head = f"Μέγιστο ποσό για crypto αυτόν τον μήνα: {eur(cap)}."
        if used > 0:
            head += f" Έχεις ήδη βάλει {eur(used)}, άρα απομένουν {eur(left)}." if left > 0 else f" Έχεις ήδη βάλει {eur(used)}, άρα δεν απομένει τίποτα μέχρι τον επόμενο μήνα."
        if halted := sizing.frozen(sc):
            head += (" Τώρα όμως" if left > 0 else " Επίσης") + " δεν γίνεται καμία νέα αγορά. " + " ".join(sizing.BLOCKER_EL[b] for b in halted)
    lines = [
        head,
        f"Μέγιστη μηνιαία απώλεια: {eur(lim['max_monthly_loss_eur'])} · ρίσκο ανά θέση έως {num(float(lim['max_risk_per_position_pct']), 1)}% · "
        f"έως {lim['max_open_positions']} ανοιχτές θέσεις · πάγωμα στο -{num(float(lim['drawdown_freeze_pct']), 0)}% πτώση χαρτοφυλακίου.",
    ]
    if ctx.assets:
        a = ctx.assets[0]
        t = a.technical or {}
        z = sizing.size(ctx.db, sc, symbol=a.symbol, coingecko_id=a.coingecko_id, entry_eur=a.price_eur, stop_eur=t.get("invalidation_eur"))
        private = True  # the size depends on what the owner already holds
        links.insert(0, asset_link(a))
        if z["blockers_el"]:
            lines.append(f"Για το {a.symbol} το ποσό τώρα είναι 0 €. " + " ".join(z["blockers_el"]))
        else:
            lines.append(f"Για το {a.symbol} το μέγιστο είναι {eur(z['amount_eur'])}" + (f", και στο stop θα έχανες περίπου {eur(abs(float(z['loss_at_stop_eur'])))}" if z.get("loss_at_stop_eur") else "") + ". Είναι ανώτατο όριο, όχι πρόταση.")
        if a.stage != "candidate":
            lines.append(f"Το {a.symbol} δεν είναι υποψήφιο αυτή τη στιγμή.")
    lines.append("Τα όρια αυτά είναι κλειδωμένα στον κώδικα: ούτε εγώ ούτε κανένα σήμα «σίγουρης ευκαιρίας» μπορεί να τα αυξήσει.")
    return Section("\n".join(lines), links, ["Τι βρήκες σήμερα;", "Αν βάλω 100€ στο BTC και πέσει 10%;"], ["Όρια προστασίας"], private)


def portfolio(ctx: Ctx) -> Section:
    links = [("Χαρτοφυλάκιο", "/portfolio"), ("Κέρδη / Ζημιές", "/pnl")]
    several = len(ctx.plan.intents) > 1 and nlu.has(ctx.plan.tokens, "χαρτοφυλακι*")
    asked = [] if several else ctx.plan.coins  # «πόσο έχει το BTC και πώς πάει το χαρτοφυλάκιό μου;»
    if nlu.says(ctx.plan.tokens, "πορτοφολι|πορτοφολια") and (not asked or wallets.view(ctx.db, ctx.user)["wallets"]):
        mine = my_wallets(ctx)
        if not asked:
            return mine
        links.append(("Πορτοφόλια", "/wallets"))
    s = portfolio_svc.public(portfolio_svc.summary(ctx.db, ctx.user, record_snapshot=False))
    held = s["holdings"]
    src = ["Οι κινήσεις σου (μόνο στις δικές σου συσκευές)"]
    if not held and not s["realized_events"] and not any(_in_wallets(ctx, sym) for sym in asked[:3]):
        return Section("Δεν έχεις καταχωρίσει αγορές ακόμα. Μπορείς να τις γράψεις με το χέρι ή να ανεβάσεις το CSV του Revolut X.", links, ["Πόσα μπορώ να βάλω;"], src, True)
    lines = []
    if asked:
        for sym in asked[:3]:
            h = next((x for x in held if x["symbol"] == sym), None)
            done = next((x for x in s["realized_by_asset"] if x["symbol"] == sym), None)
            if h is None:
                there = _in_wallets(ctx, sym)
                lines.append((there or f"Δεν έχεις {sym} τώρα.") + (f" Από παλιότερες πωλήσεις: {_signed(done['pnl_eur'])}." if done else ""))
                continue
            lines.append(f"{sym}: έχεις {h['quantity'].replace('.', ',')} με μέση τιμή αγοράς {eur(h['avg_cost_eur'])}.")
            if h["value_eur"] is None:
                lines.append("Δεν έχω τωρινή τιμή, οπότε δεν υπολογίζω κέρδος ή ζημιά.")
            else:
                lines.append(f"Αξίζει {eur(h['value_eur'])}, δηλαδή {_signed(h['unrealized_eur'])} ({pct(h['unrealized_pct'])}). Τιμή {eur(h['price_eur'])}, {ago(h['price_retrieved_at']) or 'άγνωστης ώρας'}.")
            if done:
                lines.append(f"Από πωλήσεις {sym} έχεις κλειδώσει {_signed(done['pnl_eur'])}.")
    else:
        t = s["totals"]
        lines += _realized_lines(ctx, s)
        if held:
            lines.append(f"Έχεις {count(len(held), 'νόμισμα', 'νομίσματα')}, αξίας {eur(t['value_eur'])}. Σου κόστισαν {eur(t['cost_eur'])}" + (f", άρα τώρα είσαι {_signed(t['unrealized_eur'])}." if t["unrealized_eur"] is not None else ". Το αποτέλεσμα δεν βγαίνει: δεν ξέρω τη χρέωση πώλησης της πλατφόρμας σου."))
            for h in sorted(held, key=lambda h: -float(h["value_eur"] or 0))[:6]:
                lines.append(f"• {h['symbol']}: {eur(h['value_eur'])} ({pct(h['unrealized_pct'])})")
        else:
            lines.append("Δεν έχεις ανοιχτές θέσεις τώρα.")
        lines.append(f"Συνολικά από πωλήσεις έχεις κλειδώσει {_signed(t['realized_eur'])}.")
        dd = s["drawdown"]
        if dd["known"] and dd["pct"]:
            lines.append(f"Πτώση από την καλύτερη στιγμή του χαρτοφυλακίου: {plain_pct(dd['pct'])}.")
        if any(h["price_stale"] for h in held):
            lines.append("Κάποιες τιμές είναι παλιές: θα διορθωθούν στην επόμενη σάρωση.")
    return Section("\n".join(lines), links, ["Πώς πάει το paper trading;", "Ποια είναι τα όριά μου;"], src, True)


def _in_wallets(ctx: Ctx, symbol: str) -> str | None:
    """A coin that is not among the purchases but sits in an address the owner watches."""
    found = [(w["label"], c) for w in wallets.view(ctx.db, ctx.user)["wallets"] for c in w["coins"] if c["symbol"] == symbol and Decimal(c["quantity"].replace(",", "")) > 0]
    if not found:
        return None
    return f"Δεν έχεις γράψει αγορά {symbol}, αλλά στα πορτοφόλια που παρακολουθείς υπάρχουν: " + ", ".join(f"{c['quantity'].replace('.', ',')} στο «{label}»" for label, c in found) + "."


def _realized_lines(ctx: Ctx, s: dict[str, Any]) -> list[str]:
    """Closed profit of this month or year, when the question names one."""
    now = utcnow().astimezone(ATHENS)
    past = _span(ctx.plan.tokens)
    if past is not None and past[2] - past[1] > timedelta(days=8):
        first = past[1] + timedelta(days=3)
        key, name = f"{first:%Y-%m}", past[0]
    elif nlu.has(ctx.plan.tokens, "φετοσ", "χρονο", "ετοσ", "year"):
        key, name = f"{now:%Y}", "Φέτος"
    elif nlu.has(ctx.plan.tokens, "μηνα", "μηνασ", "month"):
        key, name = f"{now:%Y-%m}", "Αυτόν τον μήνα"
    else:
        return []
    done = [Decimal(m["pnl_eur"]) for m in s["realized_by_month"] if m["month"].startswith(key)]
    return [f"{name} από πωλήσεις: {_signed(sum(done))}." if done else f"{name} δεν έχεις πουλήσει κάτι, άρα δεν έχει κλειδώσει κέρδος ή ζημιά."]


def _signed(v: Any) -> str:
    if v is None:
        return "άγνωστο"
    f = round(float(v), 2) or float(v)  # 0,28 €, but never "0 €" for something that is not zero
    return f"{'+' if f > 0 else '-' if f < 0 else ''}{eur(abs(f))}"


def paper_account(ctx: Ctx) -> Section:
    links = [("Paper Trading", "/paper")]
    s = paper.summary(ctx.db, ctx.user, None, record_snapshot=False)
    src = ["Εικονικός λογαριασμός"]
    if s is None:
        return Section("Δεν έχεις ανοίξει ακόμα εικονικό λογαριασμό. Άνοιξέ τον στο Paper Trading: αληθινές τιμές, ψεύτικα λεφτά, μηδέν ρίσκο.", links, ["Πώς δουλεύει ο κανόνας;"], src, True)
    lines = [f"Εικονικός λογαριασμός: {eur(s['equity_eur'])} (ξεκίνησε με {eur(s['start_eur'])}, απόδοση {pct(s['return_pct'])})."]
    if s["btc_return_pct"] is not None:
        lines.append(f"Το BTC στο ίδιο διάστημα: {pct(s['btc_return_pct'])}.")
    lines.append(f"Μετρητά {eur(s['cash_eur'])} · χρεώσεις μέχρι τώρα {eur(s['fees_paid_eur'])}.")
    if s["positions"]:
        lines.append("Ανοιχτές θέσεις:")
        for p in s["positions"][:6]:
            lines.append(f"• {p['symbol']}: αξία {eur(p.get('value_eur'))}, {pct(p.get('unrealized_pct'))}" + (f", stop {eur(p.get('trail_stop_eur') or p.get('stop_eur'))}" if p.get("trail_stop_eur") or p.get("stop_eur") else ""))
    else:
        lines.append("Καμία ανοιχτή θέση.")
    if s["closed_trades"]:
        lines.append(f"Κλεισμένες: {s['closed_trades']}, κερδοφόρες {plain_pct(s['win_rate_pct'], 0)}, σύνολο {_signed(s['realized_eur'])}." + (" Είναι λίγες για συμπεράσματα." if s["closed_trades"] < 30 else ""))
    return Section("\n".join(lines), links, ["Πόσο ακριβή είναι τα σήματα;", "Πώς δουλεύει ο κανόνας;"], src, True)


def monthly_buy(ctx: Ctx) -> Section:
    """The owner's moves against a fixed monthly purchase of BTC and ETH."""
    links = [("Paper Trading", "/paper"), ("Κέρδη / Ζημιές", "/pnl")]
    r = benchmark.both(ctx.db, ctx.user, paper.BinancePrices(ctx.live.binance))
    src = ["Οι κινήσεις σου (μόνο στις δικές σου συσκευές)", "Binance (ημερήσιες τιμές)"]
    if not r["paper"] and not r["portfolio"]:
        return Section("Δεν υπάρχει κάτι να συγκρίνω ακόμα. Άνοιξε εικονικό λογαριασμό στο Paper Trading: από εκείνη τη μέρα θα μετράω και τι θα έκανε μια σταθερή μηνιαία αγορά BTC/ETH με τα ίδια χρήματα.", links, ["Τι είναι το DCA;"], src, True)
    parts = []
    for key, title in (("paper", "Εικονικός λογαριασμός"), ("portfolio", "Αληθινές αγορές")):
        c = r[key]
        if not c:
            continue
        if not c["known"]:
            parts.append(f"{title}: δεν μπορώ να κάνω τη σύγκριση. {c['reason']}")
            continue
        share = c["plan"]["btc_pct"]
        how = f"{eur(c['plan']['monthly_eur'])} τον μήνα" if key == "paper" else "τα ίδια ευρώ, τις ίδιες μέρες"
        lines = [f"{title}, {count(c['days'], 'ημέρα', 'ημέρες')}:", f"• Εσύ: {eur(c['mine']['value_eur'])} ({pct(c['mine']['return_pct'])})",
                 f"• Σταθερή αγορά ({how}, {share}% BTC / {100 - share}% ETH): {eur(c['simple']['value_eur'])} ({pct(c['simple']['return_pct'])})", c["verdict"]["text"]]
        parts.append("\n".join(lines))
    parts.append("Και οι δύο πληρώνουν τις ίδιες χρεώσεις.")
    return Section("\n\n".join(parts), links, ["Πώς πάει το paper trading;", "Πόσο ακριβή είναι τα σήματα;"], src, True)


def week(ctx: Ctx) -> Section:
    """The last weekly review; the running week when asked for it or when there is none yet."""
    links = [("Η εβδομάδα σου", "/weekly")]
    last = weekly.latest(ctx.db, ctx.user)
    running = last is None or nlu.has(ctx.plan.tokens, "μεχρι τωρα|στιγμησ|σημερα", "ωσ τωρα", "παει")
    if running:
        d = weekly.compose(ctx.db, ctx.user, paper.BinancePrices(ctx.live.binance), utcnow() - weekly.WEEK, utcnow())
        lead = "Οι τελευταίες 7 ημέρες μέχρι τώρα"
    else:
        d = last.data  # type: ignore[union-attr]
        lead = f"Η εβδομάδα έως Κυριακή {last.week_end:%d/%m}"  # type: ignore[union-attr]
    parts = [f"{lead}: {d['headline']}"]
    for s in d["sections"]:
        if s["key"] in ("research", "results", "paper", "portfolio", "journal"):
            parts.append(f"{s['title']}\n" + "\n".join(f"• {ln}" for ln in s["lines"][:3]))
    if d["todo"]:
        parts.append("Για την επόμενη εβδομάδα\n" + "\n".join(f"• {t['text']}" for t in d["todo"][:4]))
    if running:
        parts.append(f"Η επόμενη ανασκόπηση γράφεται {when(weekly.next_due(ctx.db, utcnow()))}.")
    return Section("\n\n".join(parts), links, ["Νικάμε τη σταθερή μηνιαία αγορά;", "Τι βρήκες σήμερα;"], ["Εβδομαδιαία ανασκόπηση (μόνο στις δικές σου συσκευές)"], True)


def _entry_line(r: DecisionEntry) -> str:
    o = journal.out(r, utcnow())
    said = f": «{(o['text'] or '')[:160]}»" if o["text"] else ""
    how = ", ".join(journal.REASONS[k].lower() for k in o["reasons"])
    line = f"• {when(r.decided_at)}, {journal.ACTIONS[r.action].lower()} {r.symbol}{' (εικονικά)' if r.source == 'paper' else ''}. Λόγος: {how}{said}"
    own = next(x for x in o["results"] if x["days"] == r.horizon_days)
    if own["status"] == "done":
        mark = {"right": "βγήκε σωστή", "wrong": "βγήκε λάθος", "even": "δεν κινήθηκε ουσιαστικά"}[own["verdict"]]
        return f"{line}. Σε {r.horizon_days} ημέρες η τιμή έκανε {pct(own['return_pct'])}: {mark}."
    return f"{line}. " + ("Το αποτέλεσμα είναι άγνωστο: λείπουν τιμές." if own["status"] == "unavailable" else f"Κρίνεται {when(own['due_at'])}.")


def decisions(ctx: Ctx) -> Section:
    """The owner's own journal: about one coin when named, else what the numbers say so far."""
    links = [("Ημερολόγιο αποφάσεων", "/journal")]
    src = ["Το ημερολόγιό σου (μόνο στις δικές σου συσκευές)"]
    rows = journal.entries(ctx.db, ctx.user)
    waiting = journal.pending(ctx.db, ctx.user)
    nudge = f"Έχεις {count(len(waiting), 'πρόσφατη κίνηση', 'πρόσφατες κινήσεις')} χωρίς σκεπτικό: {', '.join(dict.fromkeys(x['symbol'] for x in waiting))}." if waiting else ""
    if not rows:
        text = "Το ημερολόγιο είναι ακόμα άδειο. Γράφεις σε μισό λεπτό γιατί αγόρασες, πούλησες ή έμεινες έξω, και αργότερα σου δείχνω ποιες σκέψεις βγήκαν σωστές."
        return Section(f"{text} {nudge}".strip(), links, ["Πώς πάει το χαρτοφυλάκιό μου;", "Πώς πάει το paper trading;"], src, True)
    if ctx.plan.coins:
        parts = []
        for sym in ctx.plan.coins[:2]:
            own = [r for r in rows if r.symbol == sym]
            parts.append(f"Τι έχεις γράψει για το {sym}:\n" + "\n".join(_entry_line(r) for r in own[:3]) if own else f"Δεν έχεις γράψει κάτι για το {sym}.")
        return Section("\n\n".join(parts), links, ["Ποιες αποφάσεις μου βγήκαν σωστές;"], src, True)
    s = journal.stats(rows)
    parts = ["\n".join(s["lines"])]
    if s["waiting"]:
        parts.append(f"{count(s['waiting'], 'απόφαση περιμένει', 'αποφάσεις περιμένουν')} ακόμα να περάσει ο χρόνος, η πρώτη {when(s['next_at'])}.")
    parts.append("Οι τελευταίες:\n" + "\n".join(_entry_line(r) for r in rows[:2]))
    if nudge:
        parts.append(nudge)
    return Section("\n\n".join(parts), links, ["Νικάμε τη σταθερή μηνιαία αγορά;", "Πόσο ακριβή είναι τα σήματα;"], src, True)


def my_day(ctx: Ctx) -> Section:
    """What needs the owner now, or how the goals and the streak go: the same facts as the first screen."""
    now = utcnow()
    src = ["Οι δικές σου εγγραφές (μόνο στις δικές σου συσκευές)"]
    rows = journal.entries(ctx.db, ctx.user)
    run_ = today.streak(ctx.db, ctx.user, now, rows)
    days = "Το σερί σου δεν έχει ξεκινήσει ακόμα. " if run_["days"] is None else f"Σερί: {count(run_['days'], 'ημέρα', 'ημέρες')}{f', με καλύτερο {run_["best"]}' if run_['best'] > run_['days'] else ''}. "
    if nlu.has(ctx.plan.tokens, "στοχ*", "σερι*", "streak*", "goal*", "progress", "προοδο*", "οροσημ*", "πειθαρχι*", "αποθεματικ*"):
        goals = today.goals(ctx.db, ctx.user, now, rows)
        lines = [f"• {g['label']}: {'έγινε' if g['done'] else f'{g["pct"]}%'}. {g['text']}" for g in goals]
        text = days + run_["text"] + "\n\nΟι στόχοι σου:\n" + "\n".join(lines) + "\n\nΜετράνε την πειθαρχία, ποτέ το πόσο συχνά αγοράζεις."
        return Section(text, [("Στόχοι και πορεία", "/overview"), ("Ημερολόγιο αποφάσεων", "/journal")], ["Τι να κάνω σήμερα;", "Πώς πήγε η εβδομάδα μου;"], src, True)
    page = digest.build(ctx.db, ctx.user, now)  # the first screen
    must, look = [t for t in page["folded"] if t["level"] != "info"], [t for t in page["folded"] if t["level"] == "info"]
    if not must:
        text = "Τίποτα δεν χρειάζεται κάτι από εσένα τώρα. Το να μην κάνεις τίποτα είναι κι αυτό απόφαση, και συχνά η σωστή."
    else:
        lines = [f"{i}. {t['title'].rstrip('.')}." + (f" {t['text']}" if t["text"] and t["level"] != "todo" else "") for i, t in enumerate(must[:7], 1)]
        text = f"{page['verdict']['text']}\n\nΜε αυτή τη σειρά:\n" + "\n".join(lines)
        if len(must) > 7:
            text += f"\nΚαι άλλα {len(must) - 7} στην Ημερήσια Σύνοψη."
    if closed := digest.closed_el(page):
        text += f"\n\n{closed}"
    if look:
        text += "\n\nΑν θέλεις διάβασμα: " + " ".join(f"{t['title'].rstrip('.')}." for t in look[:3])
    links = list(dict.fromkeys((t["cta"], t["link"]) for t in must[:3]))
    links = [("Ημερήσια Σύνοψη", "/"), *links]
    return Section(f"{text}\n\n{days.strip()}", links, ["Πώς πάνε οι στόχοι μου;", "Τι βρήκες σήμερα;", "Πώς πάει η αγορά;"], src, True)


def for_accountant(ctx: Ctx) -> Section:
    """The year's figures from the owner's records, for the accountant."""
    links = [("Ετήσια κατάσταση", "/statement"), ("Φόρος & αποδεικτικά", "/tax"), ("Χαρτοφυλάκιο", "/portfolio")]
    src = ["Οι κινήσεις που έχεις καταχωρίσει (μόνο στις δικές σου συσκευές)"]
    ask = ["Πόσο φόρο θα πληρώσω;", "Τι αποδεικτικά χρειάζομαι;"]
    advice = "Για πωλήσεις από 1/1/2027 η σελίδα «Φόρος & αποδεικτικά» κάνει εκτίμηση του φόρου. Τι δηλώνεται και πού, το λέει ο λογιστής σου."
    this = athens_local(utcnow()).year
    named = [int(t.raw) for t in ctx.plan.tokens if t.raw.isdecimal() and 2009 <= int(t.raw) <= this]
    year = named[0] if named else this - 1 if nlu.has(ctx.plan.tokens, "περσι|περσιν*|προηγουμεν*|περασμεν*") else this
    try:
        s = statement.build(ctx.db, ctx.user, year)
    except portfolio_svc.PortfolioError as e:
        return Section(f"Οι κινήσεις σου δεν βγαίνουν μεταξύ τους, οπότε δεν μπορώ να κάνω κατάσταση. {e}", links, ask, src, True)
    if not s["rows"]:
        return Section(f"Δεν υπάρχει καταχωρισμένη αγορά ή πώληση για το {year}. Μόλις γράψεις κινήσεις στο Χαρτοφυλάκιο, η Ετήσια κατάσταση τις βγάζει έτοιμες για Excel ή εκτύπωση.\n{advice}", links, ask, src, True)
    t = s["totals"]
    lines = [f"{year}: {count(s['buys'], 'αγορά', 'αγορές')} {eur(t['bought_eur'])} και {count(s['sells'], 'πώληση', 'πωλήσεις')} {eur(t['sold_eur'])}, με προμήθειες {eur(t['fees_eur'])} μέσα."]
    if s["sells"]:
        lines.append(f"Αποτέλεσμα πωλήσεων: {_signed(t['result_average_eur'])} με μέσο κόστος, {_signed(t['result_fifo_eur'])} με FIFO (πρώτα πωλούνται οι παλιότερες μονάδες).")
    lines += s["warnings"]
    lines.append("Στην Ετήσια κατάσταση τα κατεβάζεις για Excel ή τα τυπώνεις.")
    lines.append(advice)
    return Section("\n".join(lines), links, ask, src, True)


FALLS = ("πεσει|πεσουν|πεφτ*|κατεβ*|κατω|κατρακυλ*|βουτ*|below|under|drops|falls",)
RISES = ("ανεβ*|ανεβαιν*|πανω|ξεπερ*|σπασ*|above|over|rises",)


def _alert(ctx: Ctx, a: AssetAssessment, watched: bool) -> Section | None:
    """«Ειδοποίησέ με αν πέσει στα 40.000»: the alert, filled in and waiting for the owner's click."""
    plan = ctx.plan
    level = plan.amount_eur if plan.amount_eur is not None else plan.number
    if level is None and plan.percent is None:
        return None
    if nlu.has(plan.tokens, "δολαρ*|usd|dollar*|usdt"):
        return Section(f"Οι ειδοποιήσεις μετράνε σε ευρώ. Πες μου την τιμή του {a.symbol} σε € και σου την έχω έτοιμη.", [asset_link(a)])
    quote = portfolio_svc.latest_quotes(ctx.db, [a.coingecko_id]).get(a.coingecko_id)
    now = quote.price_eur if quote and quote.price_eur and not quote.stale else None
    falls, rises = nlu.says(plan.tokens, *FALLS), nlu.says(plan.tokens, *RISES)
    if level is None:  # «αν πέσει 10%»: from today's price
        if now is None or falls == rises:
            return None
        level = now * (1 + (-1 if falls else 1) * abs(plan.percent or 0) / 100)
        level = float(f"{level:.4g}")
    if level <= 0:
        return None
    if falls == rises:  # «όταν φτάσει τα 200»: it depends on where it is now
        if now is None:
            return None
        falls = level < now
    side, word = ("below", "πέσει σε ή κάτω από") if falls else ("above", "ανέβει σε ή πάνω από")
    lines = [f"Την έχω έτοιμη: ειδοποίηση αν το {a.symbol} {word} {rate(level)}. Πάτα το κουμπί και μετά «Αποθήκευση»: εγώ δεν αλλάζω τίποτα."]
    if now is not None:
        lines.append(f"Τώρα έχει {rate(now)}" + (", άρα θα χτυπήσει αμέσως." if (now <= level if falls else now >= level) else f", δηλαδή απέχει {plain_pct(abs(level / now - 1) * 100)}."))
    lines.append("Όσο η εφαρμογή δουλεύει (και με κλειστό παράθυρο) ελέγχω την τιμή κάθε 5 λεπτά.")
    text = f"{level:.10f}".rstrip("0").rstrip(".")
    return Section("\n".join(lines), [("Βάλε την ειδοποίηση", f"/watchlist?coin={a.coingecko_id}&{side}={text}"), asset_link(a)],
                   [f"Πες μου για το {a.symbol}"], private=watched)


def watch(ctx: Ctx) -> Section:
    links = [("Παρακολούθηση", "/watchlist")]
    items = watchlist.items(ctx.db, ctx.user)
    if ctx.assets and not nlu.has(ctx.plan.tokens, "δειξε", "ποια", "τι εχω"):
        a = ctx.assets[0]
        watched = any(i["coingecko_id"] == a.coingecko_id for i in items)
        if ready := _alert(ctx, a, watched):
            return ready
        if watched:
            return Section(f"Το {a.symbol} το παρακολουθείς ήδη. Για ειδοποίηση τιμής πες μου π.χ. «ειδοποίησέ με αν το {a.symbol} πέσει 10%».", links + [asset_link(a)])
        return Section(f"Δεν αλλάζω τίποτα μόνος μου. Άνοιξε τη σελίδα του {a.symbol} και πάτα «Παρακολούθηση»: ένα κλικ είναι.", [asset_link(a), *links], [f"Πες μου για το {a.symbol}"])
    if not items:
        return Section("Η λίστα παρακολούθησης είναι άδεια. Πρόσθεσε νομίσματα από τη σελίδα τους.", links, ["Ποια έχουν το καλύτερο σκορ;"])
    lines = [f"Παρακολουθείς {count(len(items), 'νόμισμα', 'νομίσματα')}:"]
    for i in items[:10]:
        lines.append(f"• {i['symbol']}: {eur(i['price_eur'])}, 24ω {pct(i['change_24h_pct'])}" + (f", σκορ {i['technical_score']}" if i["technical_score"] is not None else "") + "".join(f" ⚠ {x['label']}" for x in i["alerts"]))
    return Section("\n".join(lines), links, [f"Πες μου για το {items[0]['symbol']}"], ["Σάρωση"])


# ---------------------------------------------------------------- how good is it, how does it work


def accuracy(ctx: Ctx) -> Section:
    links = [("Ακρίβεια Σημάτων", "/learning"), ("Backtesting Lab", "/backtesting")]
    st = outcomes.stats(ctx.db)
    lines = []
    done = [h for h in st["horizons"] if h["n_eur"]]
    lived = truth.view(ctx.db)
    if done:
        lines.append(f"Μετράω κάθε σήμα που βγάζω, ό,τι κι αν έγινε. Μέχρι τώρα: {st['episodes']} σήματα.")
        for h in done:
            lines.append(f"• Μετά από {count(h['days'], 'ημέρα', 'ημέρες')}: {plain_pct(h['hit_rate_pct'], 0)} ανέβηκαν, μέση κίνηση {pct(h['avg_return_pct'])}" + (f", απέναντι στο BTC {pct(h['avg_excess_vs_btc_pct'])}" if h["avg_excess_vs_btc_pct"] is not None else "") + f" (σε {h['n_eur']})")
        if any(h["small_sample"] for h in done):
            lines.append("Το δείγμα είναι ακόμα μικρό: μην βγάλεις συμπέρασμα.")
    if lived["totals"]["closed"]:
        links.insert(0, ("Πίνακας Αλήθειας", "/truth"))
        lines.append(lived["verdict"])
    elif not done:
        lines.append(
            f"Δεν έχω ακόμα δικά μου μετρημένα σήματα{' (περιμένουν να ωριμάσουν ' + str(st['pending']) + ')' if st['pending'] else ''}, οπότε δεν μπορώ να σου δώσω ποσοστό επιτυχίας. Θα ήταν ψέμα."
        )
    lines += [
        "Από τη μελέτη στο παρελθόν: κερδίζουν περίπου 3 στις 10 κινήσεις. Το 2024–2026 ο κανόνας έβγαλε −0,8%, ενώ το BTC +9,8% με διπλάσια πτώση στη διαδρομή.",
        "Άρα μην με εμπιστεύεσαι στα τυφλά: με χρησιμοποιείς για να αποφεύγεις κακές αγορές, όχι για σίγουρο κέρδος.",
    ]
    return Section("\n".join(lines), links, ["Πώς δουλεύει ο κανόνας;", "Πώς πάει το paper trading;"], ["Ημερολόγιο σημάτων", "Μελέτη 0.9"])


def truth_table(ctx: Ctx) -> Section:
    """Every published signal as the rule would have lived it, losses first."""
    if (ctx.plan.about or "").startswith("days:"):
        return agent_answers.week_signals(ctx, int((ctx.plan.about or "").split(":")[1]))
    v = truth.view(ctx.db)
    if ctx.plan.coins or ctx.plan.unknown:
        return _signals_of(v["rows"], [*ctx.plan.coins, *(u.upper() for u in ctx.plan.unknown)][:3])
    t, links = v["totals"], [("Πίνακας Αλήθειας", "/truth"), ("Ακρίβεια Σημάτων", "/learning")]
    lines = [v["verdict"]]
    if t["closed"]:
        lines.append(f"Μέσο κέρδος {pct(t['avg_win_pct'])}, μέση ζημιά {pct(t['avg_loss_pct'])}, μετά τα έξοδα." if t["won"] and t["lost"] else f"Κατά μέσο όρο {pct(t['avg_pct'])}, μετά τα έξοδα.")
        if t["with_btc"]:
            lines.append(f"Καλύτερα από το Bitcoin τις ίδιες ώρες: {t['beat_btc']} από {t['with_btc']}.")
        worst = sorted((r for r in v["rows"] if r["state"] == "closed" and r["return_pct"] < 0), key=lambda r: r["return_pct"])[:3]
        if worst:
            lines.append("Τα χειρότερα: " + ", ".join(f"{r['symbol']} {pct(r['return_pct'])}" for r in worst) + ".")
    if t["open"] or t["unknown"]:
        lines.append(f"Ανοιχτά: {t['open']}. Δεν μετρήθηκαν: {t['unknown']}.")
    past = v["past"]
    lines.append(f"Σε παλιές τιμές ο ίδιος κανόνας έκανε {sum(p['trades'] for p in past)} κινήσεις το 2024–2026 και κέρδισαν οι {sum(p['won'] for p in past)}: περίπου 3 στις 10.")
    return Section("\n".join(lines), links, ["Ποιος κανόνας πάει καλύτερα;", "Πόσο ακριβή είναι τα σήματα;"], ["Μητρώο σημάτων", "Binance"])


def _signals_of(rows: list[dict[str, Any]], symbols: list[str]) -> Section:
    lines = []
    for sym in symbols:
        own = [r for r in rows if r["symbol"] == sym]
        if not own:
            lines.append(f"Δεν έχω βγάλει ποτέ σήμα για το {sym}.")
        for r in own[:4]:
            at = f"{sym}, σήμα στις {r['at'].astimezone(ATHENS):%d/%m/%Y} στα {eur(r['price_eur'])}"
            if r["state"] == "closed":
                word = "κέρδισε" if r["return_pct"] > 0 else "έχασε" if r["return_pct"] < 0 else "βγήκε στα ίσα"
                lines.append(f"{at}: {word}, {pct(r['return_pct'])} μετά τα έξοδα" + (f" ({r['why']})" if r["why"] else "") + (f". Το Bitcoin τις ίδιες ώρες {pct(r['btc_pct'])}." if r["btc_pct"] is not None else "."))
            elif r["state"] == "open":
                lines.append(f"{at}: είναι ακόμα ανοιχτό" + (f", τώρα {pct(r['return_pct'])}." if r["return_pct"] is not None else "."))
            else:
                lines.append(f"{at}: δεν έχει μετρηθεί{' (' + r['why'] + ')' if r['why'] else ' ακόμα'}.")
    return Section("\n".join(lines), [("Πίνακας Αλήθειας", "/truth")], ["Πόσα σήματα έχασαν;", "Πόσο ακριβή είναι τα σήματα;"], ["Μητρώο σημάτων", "Binance"])


def two_rules(ctx: Ctx) -> Section:
    v = race.view(ctx.db)
    d, lines = v["data"], [v["verdict"]]
    if nlu.explains(ctx.plan.tokens):
        lines.insert(0, "Η αργή τάση είναι ένας δεύτερος, πολύ πιο ήρεμος κανόνας: κρατά Bitcoin και Ethereum μόνο όσο η μεγάλη τους τάση ανεβαίνει, αλλιώς μένει σε μετρητά. Κάνει λίγες κινήσεις τον χρόνο.")
    if d:
        lines += [f"• {name}: {pct(d[k]['return_pct'])}, μέγιστη πτώση {plain_pct(d[k]['drawdown_pct'])}" for k, name in (("slow", "Αργή τάση"), ("rule", "Ο κανόνας μας"), ("open", "Ο κανόνας μας, χωρίς να περιμένει το Bitcoin"), ("btc", "Μόνο Bitcoin"))]
        held = ", ".join(f"{w:.0f}% {c}" for c, w in d["slow"]["held"].items())
        lines.append(f"Η αργή τάση έχει τώρα {held or 'μόνο μετρητά'}. Ο κανόνας μας έχει {count(d['rule']['open'], 'ανοιχτή θέση', 'ανοιχτές θέσεις') if d['rule']['open'] else 'μόνο μετρητά'}, και χωρίς να περιμένει το Bitcoin {count(d['open']['open'], 'ανοιχτή θέση', 'ανοιχτές θέσεις') if d['open']['open'] else 'μόνο μετρητά'}.")
    lines.append("Και οι τρεις τρέχουν μόνο με εικονικά χρήματα. Από εδώ δεν βγαίνει σήμα ή ποσό για σένα.")
    return Section("\n".join(lines), [("Τρεις κανόνες", "/race")], ["Πώς δουλεύει ο κανόνας;", "Πόσα σήματα έχασαν;"], ["Binance"])


def new_supply(ctx: Ctx) -> Section:
    """New coins in circulation: of the coins asked for, otherwise of the owner's own."""
    asked = [(a.coingecko_id, a.symbol) for a in ctx.assets[:3]]
    if not asked and ctx.plan.unknown:
        word = ctx.plan.unknown[0].upper()
        return Section(f"Το {word} δεν είναι στα νομίσματα που αναλύω, οπότε δεν μετράω πόσα νέα {word} μπαίνουν στην κυκλοφορία. Αν το βάλεις στην παρακολούθηση και το βρω, θα το μετράω από την επόμενη σάρωση.",
                       [("Παρακολούθηση", "/watchlist")], ["Πότε ξεκλειδώνουν νομίσματα;"])
    mine = [(c.coingecko_id, (live_prices.pair_of(ctx.db, c.coingecko_id) or ("", c.symbol))[1]) for c in own_coins.of_user(ctx.db, ctx.user) if c.coingecko_id]
    said, quiet, unknown = [], [], []
    for coin, symbol in asked or mine:
        row = ctx.live.fundamentals(ctx.db, coin) if asked else ctx.db.get(AssetFundamentals, coin)
        grown = (row.data or {}).get("supply") if row else None
        if not grown:
            unknown.append(symbol)
            continue
        found = [f"{f['label']}." for f in supply.flags(grown, utcnow().date())]
        year = "" if grown["recount"] or grown["change_1y_pct"] is None else f" Σε έναν χρόνο: {pct(grown['change_1y_pct'])}."
        if found or asked:
            said.append(f"• {symbol}: {' '.join(found) or 'Τίποτα ασυνήθιστο στην κυκλοφορία.'}{year}")
        else:
            quiet.append(symbol)
    if not asked and not mine:
        return Section("Δεν έχεις ακόμα δικά σου νομίσματα για να κοιτάξω. Ρώτα με για ένα, π.χ. «μπήκαν νέα νομίσματα στο ARB;».", [("Παρακολούθηση", "/watchlist")])
    lines = ["Νέα νομίσματα στην κυκλοφορία:", *said]
    if quiet:
        lines.append(f"Τίποτα ασυνήθιστο: {', '.join(quiet)}.")
    if unknown:
        lines.append(f"Δεν έχω στοιχεία ακόμα: {', '.join(unknown)}.")
    lines.append("Επίσημο ημερολόγιο ξεκλειδωμάτων δεν υπάρχει δωρεάν. Τα βγάζω από τα ημερήσια στοιχεία του CoinGecko, και οι μελλοντικές ημερομηνίες είναι εκτίμηση.")
    return Section("\n".join(lines), [asset_link(a) for a in ctx.assets[:3]] or [("Ημερήσια Σύνοψη", "/")], ["Τι είναι το unlock;"], ["CoinGecko"], not asked)


def rule_info(ctx: Ctx) -> Section:
    lines = [
        "Ο κανόνας της εφαρμογής:",
        "• Αγορά: μόνο όταν το Bitcoin κλείνει πάνω από τον μέσο όρο των 200 ημερών, το νόμισμα έχει τεχνικό σκορ τουλάχιστον 65 και περνάει τους ελέγχους ρίσκου.",
        "• Stop: ξεκινάει από το επίπεδο ακύρωσης και μετά ανεβαίνει μόνο του, 3×ATR κάτω από το ψηλότερο σημείο. Δεν κατεβαίνει ποτέ.",
        "• Πώληση: όταν χτυπήσει το stop, όταν το Bitcoin κλείσει κάτω από τον μέσο όρο των 200 ημερών, ή μετά από 120 ημέρες.",
        "Στο παρελθόν (45 νομίσματα, με χρεώσεις): +252,9% το 2018–2023 και −0,8% το 2024–2026. Η αγορά και κράτηση BTC έκανε +464,9% και +9,8%, αλλά με πτώση 77% και 65% στη διαδρομή, αντί για 28% και 33%.",
    ]
    run = ctx.db.scalar(select(BacktestRun).where(BacktestRun.user_id == ctx.user.id, BacktestRun.status == "done").order_by(BacktestRun.id.desc()).limit(1))
    live = ((run.result or {}).get("live_rule") if run else None) or {}
    if run and live.get("return_pct") is not None:
        lines.append(f"Στο τελευταίο δικό σου backtest: {pct(live['return_pct'])} σε {live.get('trades')} κινήσεις, μέγιστη πτώση {plain_pct(live.get('max_drawdown_pct'))}.")
    lines.append("Δεν είναι υπόσχεση κέρδους.")
    return Section("\n".join(lines), [("Backtesting Lab", "/backtesting"), ("Paper Trading", "/paper")], ["Πότε θα ξαναβγούν σήματα;", "Πόσο ακριβή είναι τα σήματα;", "Τι είναι το trailing stop;"], ["Μελέτη 0.9"])


def spending(ctx: Ctx) -> Section:
    """The months the owner wrote down. Private: never leaves this computer."""
    links = [("Έξοδα του μήνα", "/expenses"), ("Οικονομικό Προφίλ", "/finance")]
    ask = ["Πόσα μπορώ να βάλω;", "Τι να κάνω σήμερα;"]
    src = ["Όσα έγραψες στα Έξοδα του μήνα (μόνο στις δικές σου συσκευές)"]
    d = actuals.overview(ctx.db, ctx.user)
    if not d["months"]:
        return Section("Δεν έχεις γράψει ακόμα πραγματικά έξοδα. Στη σελίδα «Έξοδα του μήνα» γράφεις τι πλήρωσες, και σου δείχνω αν ταιριάζει με όσα υπολόγιζες.", links, ask, src, True)
    lines = []
    for m in d["months"][:3]:
        s = f"• {m['month'][5:]}/{m['month'][:4]}: βγήκαν {eur(m['spent'])}"
        s += f" (λείπουν ακόμα {m['missing']} ποσά)" if m["missing"] else ""
        s += f", υπολόγιζες {eur(m['planned_spent'])}" if m["planned_spent"] and not m["missing"] else ""
        s += f", έμειναν {eur(m['left'])}" if m["left"] is not None else ""
        lines.append(s + (". Ο μήνας τρέχει ακόμα." if m["running"] else "."))
    finding = d["average"]["finding"]
    if finding == "worse":
        lines.append("Οι τελευταίοι μήνες βγαίνουν χειρότεροι από το προφίλ σου, οπότε καλό είναι να το διορθώσεις: από εκεί βγαίνουν τα όριά σου.")
    elif finding == "same":
        lines.append("Ταιριάζουν με το οικονομικό σου προφίλ.")
    elif finding == "better":
        lines.append("Οι τελευταίοι μήνες βγαίνουν καλύτεροι από το προφίλ σου.")
    return Section("\n".join(lines), links, ask, src, True)


def my_wallets(ctx: Ctx) -> Section:
    """The addresses the owner watches. Private: neither addresses nor balances leave this computer."""
    links = [("Πορτοφόλια", "/wallets"), ("Χαρτοφυλάκιο", "/portfolio")]
    ask = ["Πώς πάει το χαρτοφυλάκιό μου;", "Τι είναι το wallet;"]
    src = ["Ο τελευταίος έλεγχος των διευθύνσεών σου"]
    d = wallets.view(ctx.db, ctx.user)
    if not d["wallets"]:
        return Section("Δεν παρακολουθείς ακόμα κάποιο πορτοφόλι. Στη σελίδα «Πορτοφόλια» βάζεις μόνο τη δημόσια διεύθυνση και βλέπεις τι έχει. Ποτέ κλειδιά ή λέξεις ανάκτησης.", links, ask, src, True)
    lines = []
    for w in d["wallets"]:
        held = ", ".join(f"{c['quantity'].replace('.', ',')} {c['symbol']}" + (f" ({eur(c['value_eur'])})" if c["value_eur"] else "") for c in w["coins"][:4])
        at = f"έλεγχος {when(datetime.fromisoformat(w['checked_at']))}" if w["checked_at"] else "δεν έχει ελεγχθεί ακόμα"
        lines.append(f"• {w['label']} ({w['network_name']}): {held or 'κανένα γνωστό νόμισμα'}, {at}.")
    lines.append(f"Σύνολο {eur(d['total_eur'])}" + (", χωρίς όσα δεν έχουν τιμή." if d["partial"] else "."))
    return Section("\n".join(lines), links, ask, src, True)


def funding(ctx: Ctx) -> Section:
    """What the traders of futures pay for a coin. A description: no score, signal or limit reads it."""
    a = ctx.assets[0] if ctx.assets else ctx.asset("BTC")
    ask = ["Τι είναι το funding;", "Τι κάνουν οι φάλαινες;"]
    if a is None:
        return Section("Θα το δω μόλις τελειώσει η πρώτη σάρωση.", ask=ask)
    links = [(f"Σελίδα {a.symbol}", f"/asset?id={a.coingecko_id}")]
    f = landscape.funding_of(ctx.db, a.symbol, landscape.price_usd(ctx.db, a))
    if f is None:
        return Section(f"Δεν έχω στοιχεία από συμβόλαια (futures) για το {a.symbol}. Είτε δεν διαπραγματεύεται εκεί, είτε δεν ήρθαν ακόμα.", links, ask)
    lines = [
        f"• {e['name']}: funding {'άγνωστο' if e['funding_8h_pct'] is None else f"{e['funding_8h_pct']:+.4f}%".replace('.', ',')} ανά 8 ώρες" + (f", ανοιχτές θέσεις {big(e['open_usd'])} $" if e["open_usd"] else "")
        for e in f["exchanges"]
    ]
    crowd = {
        "buyers": "Πολλοί ποντάρουν στην άνοδο και πληρώνουν ακριβά γι' αυτό. Αν η τιμή πέσει απότομα, κλείνουν μαζί και η πτώση μεγαλώνει.",
        "sellers": "Πολλοί ποντάρουν στην πτώση. Αν η τιμή ανέβει απότομα, αγοράζουν για να κλείσουν και η άνοδος μεγαλώνει.",
        "even": "Καμία πλευρά δεν πληρώνει ασυνήθιστα πολύ για τη θέση της.",
    }[f["crowded"]]
    text = "\n".join([f"Συμβόλαια (futures) για το {a.symbol}:", *lines, crowd, "Μόνο περιγραφή: δεν αλλάζει σκορ, σήμα ή όριο, και η εφαρμογή δεν κάνει συναλλαγές με μόχλευση."])
    return Section(text, links, ask, [f"{', '.join(e['name'] for e in f['exchanges'])} ({when(f['retrieved_at'])})"])


def import_help(ctx: Ctx) -> Section:
    return Section(
        "Στο «Χαρτοφυλάκιο» υπάρχει η «Εισαγωγή από αρχείο»:\n"
        "• Binance: κατέβασε το «Trade History» του Spot σε CSV.\n"
        "• Kraken: εξαγωγή «Trades» σε CSV, όχι «Ledgers».\n"
        "• Revolut X: το αντίγραφο συναλλαγών σε CSV, στα αγγλικά ή στα ελληνικά.\n"
        "Πρώτα σου δείχνω τι κατάλαβα και τίποτα δεν γράφεται πριν πατήσεις «Εισαγωγή». Το αρχείο δεν αποθηκεύεται. Καταθέσεις και μεταφορές δεν μετράνε ως αγορές.",
        [("Χαρτοφυλάκιο", "/portfolio")], ["Πώς πάει το χαρτοφυλάκιό μου;"], ["Οδηγίες της εφαρμογής"],
    )  # fmt: skip


def _asked_network(ctx: Ctx, networks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The network that was named, by its own name or by its coin. The largest one, when several are paid in that coin."""
    said = {t.folded for t in ctx.plan.tokens}
    for n in networks:
        if nlu.fold(n["name"].split()[0]) in said:
            return n
    ids = {a.coingecko_id for a in ctx.assets}
    return next((n for n in networks if n["coin_id"] in ids), None)


def _network_line(n: dict[str, Any]) -> str:
    word = {"growing": "μεγαλώνει", "shrinking": "μικραίνει", "steady": "μένει σταθερό", "mixed": "δείχνει ανάμεικτα σημάδια"}
    return f"{n['name']}: {word[n['trend']] if n['trend'] else 'λείπουν στοιχεία'} σε 30 ημέρες (κλειδωμένα χρήματα {pct(n['tvl_30d_pct'])}, συναλλαγές {pct(n['volume_30d_pct'])}, έσοδα από χρεώσεις {pct(n['fees_30d_pct'])})."


def ecosystems(ctx: Ctx) -> Section:
    """Networks, sectors and ETH against BTC, from the last reading, with its time."""
    links = [("Οικοσυστήματα & κλάδοι", "/ecosystems"), ("Αγορά", "/market")]
    ask = ["Πώς πάει η αγορά;", "Τι κάνουν οι φάλαινες;"]
    d = landscape.view(ctx.db)
    networks, sectors, eth = (d[k]["data"] for k in ("networks", "sectors", "eth_btc"))
    if not (networks or sectors or eth):
        return Section("Δεν έχω ακόμα στοιχεία για δίκτυα και κλάδους. Άνοιξε τη σελίδα «Οικοσυστήματα» και θα μαζευτούν σε λίγα λεπτά.", links, ask)
    said = ctx.plan.tokens
    pair = nlu.says(said, "eth btc", "ethbtc", "altseason", "altcoin|alt season") and eth is not None
    about_sectors = nlu.says(said, "κλαδοσ|κλαδο|κλαδοι|κλαδουσ|κλαδων|τομεασ|τομεα|τομεισ|sector|sectors|narrative|narratives") and bool(sectors)
    asked = None if pair or about_sectors else _asked_network(ctx, networks or [])
    about_networks = not asked and nlu.says(said, "δικτυα|δικτυο|chains|blockchains") and bool(networks)
    everything = not (pair or about_sectors or asked or about_networks)
    lines = []
    if asked:
        lines.append(_network_line(asked))
        lines.append(f"Μέσα του είναι κλειδωμένα {big(asked['tvl_usd'])} $. Σε 7 ημέρες: {pct(asked['tvl_7d_pct'])}.")
        others = [n["name"] for n in networks or [] if n["trend"] == "growing" and n is not asked]
        lines.append(f"Από τα υπόλοιπα μεγάλα, μεγαλώνουν σε όλα: {', '.join(others)}." if others else "Κανένα από τα υπόλοιπα μεγάλα δίκτυα δεν μεγαλώνει σε όλα μαζί.")
    if networks and (about_networks or everything):
        up = [n["name"] for n in networks if n["trend"] == "growing"]
        lines.append(f"Μεγαλώνουν σε όλα: {', '.join(up)}." if up else "Κανένα από τα μεγάλα δίκτυα δεν μεγαλώνει σε όλα μαζί.")
        lines += [f"• {_network_line(n)}" for n in (networks[:5] if about_networks else [n for n in networks if n["name"] in landscape.ALWAYS] or networks[:2])]
    if sectors and (about_sectors or everything):
        name = d["sector_names"]
        known = sorted((s for s in sectors if s["change_7d_pct"] is not None), key=lambda s: -s["change_7d_pct"])
        if known:
            first = ", ".join(f"{name.get(s['key'], s['key'])} {pct(s['change_7d_pct'])}" for s in known[: 5 if about_sectors else 3])
            lines.append(f"Κλάδοι σε 7 ημέρες: πρώτα {first}. Τελευταίος: {name.get(known[-1]['key'], known[-1]['key'])} {pct(known[-1]['change_7d_pct'])}.")
    if eth and (pair or everything):
        lines.append(f"Ethereum απέναντι στο Bitcoin: {pct(eth['change_7d_pct'])} σε 7 ημέρες, {pct(eth['change_30d_pct'])} σε 30, {pct(eth['change_90d_pct'])} σε 90.")
    if (b := d["breadth"]) is not None and (pair or everything):
        lines.append(f"Στην τελευταία σάρωση {b['beat_btc']} από {b['coins']} νομίσματα τα πήγαν καλύτερα από το Bitcoin σε 30 ημέρες" + (f", που όμως έπεσε ({pct(b['btc_30d_pct'])})." if b["btc_30d_pct"] < 0 else "."))
    times = [d[k]["retrieved_at"] for k in ("networks", "sectors", "eth_btc") if d[k]["retrieved_at"]]
    lines.append("Περιγράφουν τι έγινε, δεν προβλέπουν.")
    return Section("\n".join(lines), links, ask, [f"DeFiLlama, CoinGecko, Binance ({when(min(times))})"])


def _similar(ctx: Ctx, a: AssetAssessment) -> str | None:
    e = evidence.similar(a, ctx.trend.get("state"))
    return evidence.sentence(e) if e else None


def forecast(ctx: Ctx) -> Section:
    lines = ["Δεν ξέρω πού θα πάει η τιμή, και όποιος λέει ότι ξέρει σε κοροϊδεύει. Μπορώ να σου πω τι δείχνουν τα δεδομένα τώρα:"]
    links: list[tuple[str, str]] = []
    if ctx.cycle is None:
        return Section(lines[0].split(" Μπορώ")[0] + "\n" + NO_CYCLE, [("Κέντρο Έρευνας", "/research")])
    for a in ctx.assets[:2]:
        t = a.technical or {}
        links.append(asset_link(a))
        if t.get("sufficient_data"):
            lines.append(f"• {a.symbol} ({rate(a.price_eur)}): {_picture(t)}, τεχνικό σκορ {a.technical_score}/100.")
            up, down = t.get("resistance_eur"), t.get("invalidation_eur")
            if up and a.price_eur:
                lines.append(f"  Πιο αισιόδοξη εικόνα αν κλείσει πάνω από {eur(up)} ({pct((up / a.price_eur - 1) * 100)}).")
            if down and a.price_eur:
                lines.append(f"  Χαλάει κάτω από {eur(down)} ({pct((down / a.price_eur - 1) * 100)}).")
            if past := _similar(ctx, a):
                lines.append(f"  {past}")
        else:
            lines.append(f"• {a.symbol}: {rate(a.price_eur)}, 7ημ {pct(a.change_7d_pct)}. Δεν έχω τεχνική ανάλυση γι' αυτό.")
    if ctx.trend.get("state") in ("above", "below"):
        up = ctx.trend["state"] == "above"
        lines.append(f"• Η μεγάλη τάση: το Bitcoin είναι {'πάνω' if up else 'κάτω'} από τον μέσο όρο των 200 ημερών ({pct(ctx.trend['gap_pct'])}), άρα {'ευνοϊκή' if up else 'δυσμενής'}.")
    lines.append("Σίγουρο κέρδος δεν υπάρχει. Αυτό που ελέγχεις είναι πόσα θα χάσεις αν κάνεις λάθος.")
    s = ctx.plan.coins[0] if ctx.plan.coins else "BTC"
    return Section("\n".join(lines), links or [("Αγορά", "/market")], [f"Αν βάλω 100€ στο {s} και πέσει 20%;", "Πόσο ακριβή είναι τα σήματα;"], ["Σάρωση"])


def _to_earn(ctx: Ctx, venue: Any, goal: float) -> Section:
    """How far the price must go for a profit in euro. It depends on what is put in, so several amounts are shown."""
    a = ctx.assets[0] if ctx.assets else None
    lines = [f"Για κέρδος {eur(goal)}{f' από το {a.symbol}' if a else ''}, με τις χρεώσεις μέσα, εξαρτάται πόσα βάζεις:"]
    for amt in (50, 100, 250, 500, 1000):
        r = scenarios.simulate(venue, Decimal(amt), entry=a.price_eur if a else None, moves=[0])
        if not r["known"]:
            return Section(r["reason"], [("Πλατφόρμες Αγοράς", "/venues")])
        move = ((1 + goal / amt) * (1 + (r["breakeven_move_pct"] or 0) / 100) - 1) * 100
        lines.append(f"• με {eur(amt)}: {pct(move)}" + (f", δηλαδή στα {rate(a.price_eur * (1 + move / 100))}" if a and a.price_eur else ""))
    lines.append("Όσο μεγαλύτερη η άνοδος που χρειάζεσαι, τόσο πιο σπάνια γίνεται. Μη μεγαλώσεις το ποσό πάνω από τα όριά σου για να «βγει».")
    return Section("\n".join(lines), ([asset_link(a)] if a else []) + [("Όρια", "/risk")], ["Πόσα μπορώ να βάλω;"], ["Χρεώσεις πλατφόρμας"])


def scenario(ctx: Ctx) -> Section:
    v = portfolio_svc.active_venue(ctx.db)
    links = [("Πλατφόρμες Αγοράς", "/venues")]
    if v is None:
        return Section("Διάλεξε πρώτα ενεργή πλατφόρμα αγοράς: χωρίς τις χρεώσεις της δεν βγαίνει σωστός υπολογισμός.", links)
    plan = ctx.plan
    if plan.about == "monthly":
        return agent_answers.monthly(ctx)
    if plan.about == "negative":
        return Section("Το ποσό πρέπει να είναι πάνω από το μηδέν. Πες μου π.χ. «αν βάλω 50€ στο BTC».", links)
    if plan.goal_eur is not None:
        return _to_earn(ctx, v, plan.goal_eur)
    amount = plan.amount_eur
    if amount is None and plan.number is not None and plan.number >= 5:
        amount = plan.number
    assumed = amount is None
    amt = Decimal(str(amount if amount is not None else 100))
    a = ctx.assets[0] if ctx.assets else None
    t = (a.technical or {}) if a else {}
    move = plan.percent
    if move is None and nlu.has(plan.tokens, "διπλασια*"):
        move = 100.0
    if move is None and nlu.has(plan.tokens, "τριπλασια*"):
        move = 200.0
    if move is None and a is not None and a.price_eur and plan.target_eur is not None:
        move = (plan.target_eur / a.price_eur - 1) * 100
    if move is None and a is not None and a.price_eur and t.get("invalidation_eur") and nlu.has(plan.tokens, "stop|στοπ"):
        move = (t["invalidation_eur"] / a.price_eur - 1) * 100
    past = None
    if move is None and a is not None and nlu.has(plan.tokens, "ειχα|ειχαμε", "eixa", "αγοραζα", "εβαζα"):
        # «πόσα θα είχα αν είχα βάλει…»: what really happened, not a made-up move
        period = _period(plan.tokens)
        past = _change_since(ctx, a, period[1]) if period else None
        if past is None:
            return Section(f"Πες μου από πότε, π.χ. «αν είχα βάλει {eur(amt)} στο {a.symbol} πριν από έναν χρόνο»." if period is None else f"Δεν έχω ιστορικό τιμής του {a.symbol} για αυτό το διάστημα.", [asset_link(a)])
        move = past[0]
    if move is not None and move < -100:
        return Section("Δεν μπορεί να πέσει πάνω από 100%: το χειρότερο είναι να χάσεις όλο το ποσό που έβαλες.")
    try:
        r = scenarios.simulate(v, amt, entry=a.price_eur if a else None, stop=t.get("invalidation_eur"), target=t.get("resistance_eur"),
                               moves=[move] if move is not None else [-20, -10, 10, 20])  # fmt: skip
    except ValueError as e:
        return Section(str(e))
    if not r["known"]:
        return Section(r["reason"], links)
    what = f"στο {a.symbol}" if a else "σε ένα νόμισμα"
    if (done := _convert(ctx)) is not None and not ctx.plan.quantity:
        return done
    lines = [f"{'Παράδειγμα με ' if assumed else ''}{eur(amt)} {what}, μέσω {r['venue_name']}, αγορά και πώληση με τις χρεώσεις μέσα:"]
    if past is not None and a is not None:
        lines.append(f"Από τις {past[1]:%d/%m/%Y} μέχρι σήμερα το {a.symbol} έκανε {pct(past[0])} σε ευρώ.")
    if plan.target_eur is not None and a is not None and a.price_eur and plan.percent is None:
        lines.append(f"Από {rate(a.price_eur)} σε {rate(plan.target_eur)} είναι {pct(move)}.")
    for row in r["rows"]:
        lines.append(f"• {row['label']}: παίρνεις {eur(amt + Decimal(row['net_eur']))}, δηλαδή {_signed(row['net_eur'])}")
    be = r["breakeven_move_pct"]
    lines.append("Οι χρεώσεις είναι μηδέν με εντολή limit, οπότε βγαίνεις στα ίσα με 0%." if not be else f"Για να βγεις στα ίσα πρέπει να ανέβει {plain_pct(be, 2)}.")
    if not r["spread_included"]:
        lines.append("Δεν περιλαμβάνεται το spread (άγνωστο), άρα στην πράξη θα πάρεις ελάχιστα λιγότερα. Ο φόρος δεν υπολογίζεται.")
    lines.append("Τι έγινε στο παρελθόν δεν λέει τι θα γίνει." if past is not None else "Είναι υπολογισμός, όχι πρόβλεψη.")
    return Section("\n".join(lines), ([asset_link(a)] if a else []) + links, ["Και αν πέσει 30%;", "Πόσα μπορώ να βάλω;"], ["Χρεώσεις πλατφόρμας"])


def fees(ctx: Ctx) -> Section:
    links = [("Πλατφόρμες Αγοράς", "/venues")]
    from app.services.agent_answers import _asked_venue

    v, own, called = _asked_venue(ctx)
    amt = Decimal(str(ctx.plan.amount_eur or (ctx.plan.number if ctx.plan.number and ctx.plan.number >= 5 else 100)))
    if v is None and not own:
        return Section(f"Την πλατφόρμα {called} δεν την έχω στην εφαρμογή, οπότε δεν ξέρω τι χρεώνει.", links, ["Τι χρεώσεις έχει η πλατφόρμα μου;"])
    if v is None:
        return Section("Δεν έχεις ενεργή πλατφόρμα αγοράς. Διάλεξε μία και θα σου πω τι χρεώνει.", links)
    lines = [f"{v.name}:"]
    private = nlu.says(ctx.plan.tokens, "εχω πληρωσει|δωσει", "πληρωσα|εδωσα")
    if private:
        paid = sum((t.fee_eur for t in portfolio_svc.transactions(ctx.db, ctx.user)), Decimal(0))
        lines = [f"Σε προμήθειες έχεις πληρώσει μέχρι τώρα {eur(paid)}, από όσες κινήσεις έχεις γράψει.", *lines]
    if v.fee_model == "flat":
        lines.append(f"• Χρέωση {plain_pct(float(v.flat_fee_pct), 2)} σε κάθε πράξη." if v.flat_fee_pct is not None else "• Άγνωστη χρέωση.")
    else:
        lines.append(f"• Εντολή limit (maker): {plain_pct(float(v.maker_fee_pct), 2)}" if v.maker_fee_pct is not None else "• Maker: άγνωστο")
        lines.append(f"• Άμεση αγορά (taker): {plain_pct(float(v.taker_fee_pct), 2)}" if v.taker_fee_pct is not None else "• Taker: άγνωστο")
    for order, label in (("limit", "limit"), ("market", "άμεση εκτέλεση")):
        e = venues.estimate_round_trip(v, amt, order)
        if e.known:
            lines.append(f"Για {eur(amt)}, αγορά και πώληση με {label}: {eur(e.round_trip_eur)}" + (" συν το spread." if e.reason == "spread_not_included" else "."))
    others = [e for e in venues.compare_fees(ctx.db, amt, "market") if e.known and e.venue_key != v.key][:3]
    if others:
        names = {x.key: x.name for x in venues.list_venues(ctx.db)}
        lines.append("Άλλες πλατφόρμες, άμεση εκτέλεση: " + " · ".join(f"{names.get(e.venue_key, e.venue_key)} {eur(e.round_trip_eur)}" for e in others) + ".")
    seen = venues.fees_checked_on(v.key, v.fees_verified_at)
    lines.append(f"Οι χρεώσεις έχουν επιβεβαιωθεί στις {v.fees_verified_at:%d/%m/%Y}." if v.fees_verified_at
                 else f"Είναι από τη δημόσια σελίδα της πλατφόρμας, {seen:%d/%m/%Y}. Αν ο λογαριασμός σου γράφει άλλες, βάλε τις δικές σου." if seen
                 else "Δεν τις έχεις επιβεβαιώσει ακόμα: σύγκρινέ τες με μια απόδειξή σου.")
    return Section("\n".join(lines), links, ["Τι διαφορά έχει το limit από το market;", "Αν βάλω 100€ και ανέβει 10%;"], ["Πλατφόρμες Αγοράς"], private)


# ---------------------------------------------------------------- the app itself


def schedule(ctx: Ctx) -> Section:
    lines = []
    if nlu.has(ctx.plan.tokens, "ωρα ειναι", "ωρα εχουμε", "ti wra"):
        lines.append(f"Τώρα είναι {utcnow().astimezone(ATHENS):%H:%M}.")
    if ctx.cycle is not None:
        lines.append(f"Τελευταία σάρωση: {when(ctx.cycle.finished_at or ctx.cycle.started_at)} ({ctx.scan_age}).")
    else:
        lines.append("Δεν έχει γίνει ακόμα σάρωση.")
    now = utcnow()
    nxt = scheduler.next_run_at(ctx.db)
    lines.append("Επόμενη σάρωση: " + (when(nxt) if nxt > now else "σε λίγα λεπτά") + " (κάθε 3 ώρες" + (", και με κλειστό παράθυρο)." if background.current else ", όσο η εφαρμογή τρέχει)."))
    lines.append("Τα δικά σου νομίσματα: τιμές κάθε 5 λεπτά, επίπεδα και τεχνική εικόνα κάθε ώρα. Μεσημέρι και βράδυ γράφω μόνο αν άλλαξε κάτι σημαντικό.")
    lines.append(f"Επόμενη ημερήσια σύνοψη: {when(daily_report.next_due_at(ctx.db, now))}.")
    lines.append(f"Επόμενη εβδομαδιαία ανασκόπηση: {when(weekly.next_due(ctx.db, now))}.")
    last = news.last_fetch(ctx.db)
    if last:
        lines.append(f"Ειδήσεις: τις έφερα {ago(last)}.")
    lines.append(("Με κλειστή εφαρμογή δεν ψάχνω από εδώ· μόλις με ανοίξεις παίρνω ό,τι έκανε ο υπολογιστής. " if on_phone() else "Με κλειστό ή κοιμισμένο υπολογιστή δεν γίνεται σάρωση· κάνω μία μόλις ξανανοίξει. ") + "Για φρέσκια τιμή ρώτα με απευθείας, π.χ. «πόσο έχει το BTC;».")
    return Section("\n".join(lines), [("Κέντρο Έρευνας", "/research")], ["Τι βρήκες στην τελευταία σάρωση;", "Πόσο έχει το BTC;"])


COMPUTER = f"υπολογιστη*|pc|{nlu.MACHINE}"
WINDOW_CLOSED = ("παρασκηνι*|ελαχιστοποι*", f"{nlu.ASLEEP} εφαρμογη|προγραμμα|παραθυρο|{COMPUTER}", f"{COMPUTER} {nlu.ASLEEP}")


ON_THE_PHONE = "Στο κινητό σου δουλεύω και τότε, αν με έχεις βάλει από τη σελίδα «Κινητό & τάμπλετ»."


def window_closed(ctx: Ctx) -> Section:
    """Does it keep working when the window, or the computer, is closed?"""
    t = ctx.plan.tokens
    if nlu.has(t, COMPUTER) and not nlu.has(t, "παραθυρο|εφαρμογη|προγραμμα|παρασκηνι*|ελαχιστοποι*"):
        text = f"Όχι: με τον υπολογιστή κλειστό ή σε αναστολή δεν τρέχει τίποτα εδώ. Συνεχίζω μόνος μου μόλις ξανανοίξει, και κάνω τότε τη σάρωση που έλειψε.\n{ON_THE_PHONE}"
        return Section(text, [("Υγεία Συστήματος", "/health")], ["Πότε είναι η επόμενη σάρωση;"], ["Ρυθμίσεις της εφαρμογής"])
    if background.current is None:
        text = "Δουλεύω όσο τρέχει το πρόγραμμα. Το ελαχιστοποιημένο παράθυρο δεν αλλάζει τίποτα."
    elif background.read_config(background.current.data_dir)["background"]:
        text = "Ναι, δουλεύω και με κλειστό ή ελαχιστοποιημένο παράθυρο: έρευνα κάθε 3 ώρες, ειδοποιήσεις, stop του paper trading, συνόψεις και backups. "
        text += "Θα με βρεις στο εικονίδιο δίπλα στο ρολόι." if background.system_name() == "windows" else "Με κλείνεις εντελώς από την Υγεία Συστήματος."
    else:
        text = "Τώρα όχι: έχεις επιλέξει να σταματώ όταν κλείνει το παράθυρο. Αλλάζει στην Υγεία Συστήματος. Ελαχιστοποιημένος δουλεύω κανονικά."
    text += f"\nΜε τον υπολογιστή κλειστό ή σε αναστολή δεν τρέχει τίποτα εδώ· συνεχίζω μόλις ξανανοίξει. {ON_THE_PHONE}"
    return Section(text, [("Υγεία Συστήματος", "/health")], ["Πότε είναι η επόμενη σάρωση;"], ["Ρυθμίσεις της εφαρμογής"])


def other_devices(ctx: Ctx) -> Section:
    """The owner's phone and tablet, and other computers."""
    t = ctx.plan.tokens
    phone = ("Κινητό & τάμπλετ", "/devices")
    if nlu.has(t, "2fa") and nlu.has(t, "αλλαξα|εχασα|χασα|δεν εχω|δεν βρισκω|καινουρι*"):
        text = ("Αν έχεις γραμμένο το κλειδί του 2FA, βάλ' το στην εφαρμογή κωδικών του καινούριου κινητού και οι κωδικοί συνεχίζουν κανονικά. "
                "Αν έχεις ακόμα το παλιό κινητό, απενεργοποίησε και ενεργοποίησε ξανά το 2FA από την Ασφάλεια, με έναν κωδικό του παλιού.\n"
                "Χωρίς κανένα από τα δύο δεν μπορώ να το ανοίξω: μην αποσυνδεθείς από τον υπολογιστή και κατέβασε αμέσως τα δεδομένα σου από την Ασφάλεια (Εξαγωγή).")
        return Section(text, [("Ασφάλεια", "/security")], [], ["Οδηγίες της εφαρμογής"])
    if nlu.lost_phone(t):
        text = ("Κάνε τα εξής, με αυτή τη σειρά:\n1. Στον υπολογιστή, στη σελίδα «Κινητό & τάμπλετ», πάτα «Κλείσιμο σύνδεσης». Μόλις ανοίξει το GoldSeeker σε εκείνο το κινητό με ίντερνετ, αδειάζει μόνο του.\n"
                "2. Σβήσε και το ίδιο το κινητό από μακριά: για iPhone από το icloud.com/find, για Android από το google.com/android/find.\n"
                "3. Άλλαξε τον κωδικό σου στην Ασφάλεια. Αν οι κωδικοί 2FA ήταν μόνο σε εκείνο το κινητό, βάλε το γραμμένο κλειδί του 2FA στο καινούριο, και μην αποσυνδεθείς από τον υπολογιστή πριν δουλέψει.\n"
                "4. Αν το κινητό έβλεπε τον υπολογιστή και με Tailscale, πάτα Αποσύνδεση δίπλα του στην ίδια σελίδα και αφαίρεσέ το από το Tailscale.\n"
                "5. Το κλειδί του GitHub που είχε μέσα άφησέ το μερικές ημέρες, γιατί με αυτό μαθαίνει το κινητό ότι πρέπει να αδειάσει. Μετά σβήσ' το από το GitHub.\n"
                "Για το καινούριο κινητό ανοίγεις ξανά τη σύνδεση με καινούριο κλειδί του GitHub και σκανάρεις τον νέο κωδικό.")
        return Section(text, [phone, ("Ασφάλεια", "/security")], [], ["Οδηγίες της εφαρμογής"])
    if nlu.has(t, "2fa"):
        text = "Άνοιξε την Ασφάλεια στον υπολογιστή και πάτα Ενεργοποίηση 2FA. Σκάναρε τον κωδικό QR με μια εφαρμογή κωδικών στο κινητό και γράψε τα 6 ψηφία που δείχνει. Γράψε και το κλειδί σε χαρτί: με αυτό ξαναμπαίνεις αν χάσεις το κινητό."
        return Section(text, [("Ασφάλεια", "/security")], ["Πώς το ανοίγω στο κινητό;"], ["Οδηγίες της εφαρμογής"])
    if nlu.has(t, "ειδοποι*"):
        text = ("Στο GoldSeeker του κινητού τις βλέπεις μόλις το ανοίξεις: με κλειστή εφαρμογή το κινητό δεν αφήνει να τρέχει τίποτα.\n"
                "Για μήνυμα και με κλειδωμένη οθόνη, όσο είναι ανοιχτός ο υπολογιστής, ο δωρεάν τρόπος είναι το Telegram ή το email: ρυθμίζονται στις «Ειδοποιήσεις». Τα μηνύματα δεν έχουν ποτέ τα ποσά σου.")
        return Section(text, [("Ειδοποιήσεις", "/notifications"), phone], ["Πώς το ανοίγω στο κινητό;"], ["Οδηγίες της εφαρμογής"])
    if nlu.says(t, nlu.MACHINE) and not nlu.says(t, nlu.PHONE):
        text = ("Ναι: υπάρχει έκδοση για Windows, Mac και Linux, με τις ίδιες λειτουργίες. Τρέξε με στον έναν υπολογιστή που μένει περισσότερο ανοιχτός. "
                "Δύο υπολογιστές δεν μοιράζονται δεδομένα· το κινητό όμως έχει τα ίδια με αυτόν εδώ.")
        return Section(text, [phone], ["Πώς το ανοίγω στο κινητό;"], ["Οδηγίες της εφαρμογής"])
    text = ("Ναι, σε iPhone, iPad και Android, με τα ίδια δεδομένα, και με κλειστό τον υπολογιστή. Χωρίς App Store, δωρεάν. Όλα ξεκινούν από τη σελίδα «Κινητό & τάμπλετ»:\n"
            "1. Άνοιξε εκεί τη σύνδεση. Θέλει 2FA, και γίνεται μία φορά.\n2. Στο κινητό άνοιξε τη διεύθυνση που σου δείχνει (στο iPhone με το Safari) και βάλε το εικονίδιο στην αρχική οθόνη.\n"
            "3. Άνοιξέ το και σκάναρε τον κωδικό QR του υπολογιστή.\n"
            "Ό,τι γράφεις στο κινητό μπαίνει εδώ μόνο αφού πεις ναι, και πριν από αυτό κρατάω αντίγραφο ασφαλείας.")
    return Section(text, [phone], ["Πώς βάζω ειδοποιήσεις στο κινητό;"], ["Οδηγίες της εφαρμογής"])


def app_request(ctx: Ctx) -> Section:
    """Something broke, a wish, or what became of the earlier ones."""
    kind = nlu.report_kind(ctx.plan.tokens, bool(ctx.plan.coins))
    page = ("Αιτήματα βελτίωσης", "/improvements")
    rows = ctx.db.scalars(select(ImprovementRequest).where(ImprovementRequest.user_id == ctx.user.id).order_by(ImprovementRequest.last_at.desc())).all()
    if kind == "status":
        if not rows:
            return Section("Δεν έχεις στείλει κανένα αίτημα ακόμα. Αν κάτι λείπει ή χάλασε, πες μου τι και το γράφω εγώ.", [page], [], ["Τα αιτήματά σου"])
        n = {s: sum(r.status == s for r in rows) for s in ("draft", "sent", "fixed", "declined")}
        waits = ("περιμένει το ναι σου στον υπολογιστή", "περιμένουν το ναι σου στον υπολογιστή") if on_phone() else ("περιμένει να το στείλεις", "περιμένουν να τα στείλεις")
        said = (("draft", *waits), ("sent", "στάλθηκε", "στάλθηκαν"), ("fixed", "έγινε", "έγιναν"), ("declined", "δεν θα γίνει", "δεν θα γίνουν"))
        lines = ["Αιτήματα: " + ", ".join(count(n[s], one, many) for s, one, many in said if n[s]) + "."]
        for r in [r for r in rows if r.data.get("reply")][:2]:
            lines.append(f"• {r.data['title']}\n  " + (f"Έγινε στην έκδοση {r.fixed_in}." if r.status == "fixed" and r.fixed_in else " ".join(r.data["reply"].split())[:200]))
        return Section("\n".join(lines), [page], ["Πώς βάζω νέα έκδοση;"], ["Τα αιτήματά σου"])
    if kind == "idea":
        return Section("Το σημείωσα. Δεν αλλάζω μόνος μου τον κώδικα, αλλά γράφω καθαρά τι θέλεις και το στέλνεις με το κουμπί από κάτω, ή γράφοντάς μου «στείλ' το».",
                       [page], ["Τι έγινε με τα αιτήματά μου;"], ["Οδηγίες της εφαρμογής"], offer="idea")  # fmt: skip
    lines = []
    fresh = next((r for r in rows if r.auto and r.status == "draft" and r.last_at >= utcnow() - timedelta(days=1)), None)
    if fresh:
        lines.append(f"Το είδα κι εγώ {ago(fresh.last_at)} και έχω έτοιμο αίτημα: {fresh.data['title']}. Το βρίσκεις στα Αιτήματα βελτίωσης.")
    try:
        bad = [c for c in health.report(ctx.db)["checks"] if c["status"] in ("warning", "critical")]
    except Exception:  # noqa: BLE001 - the app is broken somewhere, that is why we are here
        bad = []
    if bad:
        lines.append("Αυτό βλέπω να θέλει προσοχή:\n" + "\n".join(f"⚠ {c['title']}: {c['detail']}" for c in bad[:4]))
    if not lines:
        lines.append("Οι έλεγχοί μου δεν βρίσκουν κάτι χαλασμένο, οπότε το πρόβλημα είναι σε κάτι που δεν βλέπω.")
    lines.append("Δοκίμασε πρώτα να κλείσεις εντελώς την εφαρμογή και να την ξανανοίξεις. Αν συνεχίζει, γράφω εγώ τι πρέπει να διορθωθεί: πάτα το κουμπί από κάτω ή γράψε μου «στείλ' το».")
    return Section("\n\n".join(lines), [page, ("Υγεία Συστήματος", "/health")], ["Τι έγινε με τα αιτήματά μου;"], ["Έλεγχοι συστήματος"], offer="broken")


def send_request(ctx: Ctx) -> Section:
    """«Ναι, στείλ' το»: the request that was just talked about leaves now. Only the owner reaches this (api/agent.py)."""
    page = [("Αιτήματα βελτίωσης", "/improvements")]
    try:
        if ctx.plan.about:
            kind = nlu.report_kind(nlu.tokenize(ctx.plan.about), False)
            row = improvements.draft(ctx.db, ctx.user, "broken" if kind == "broken" else "idea", ctx.plan.about)
        else:
            found = improvements.talked_about(ctx.db, ctx.user)
            if found is None:
                return Section("Δεν βρίσκω ποιο αίτημα εννοείς. Γράψε το σε ένα μήνυμα και φεύγει αμέσως, π.χ.:\n«Στείλε αίτημα: θέλω μεγαλύτερα γράμματα στα γραφήματα».", page)
            row = found
    except improvements.ImprovementError as e:
        return Section(str(e), page)
    if row.status == "sent" and row.issue_number is not None:
        return Section("Αυτό έχει φύγει ήδη και το έχει το Claude. Μόλις απαντήσει, σε ειδοποιώ.", page, request=row.id)
    try:
        improvements.send(ctx.db, ctx.user, row.id, ctx.issues_factory)
    except improvements.ImprovementError as e:
        return Section(f"Δεν έφυγε ακόμα. {e}", page, request=row.id)
    if on_phone():
        return Section("Το κράτησα. Φεύγει για το Claude μόλις πεις ναι στον υπολογιστή, εκεί που θα σε ρωτήσει για όσα έγραψες στο κινητό.", page, request=row.id)
    return Section("Στάλθηκε. Το είδα στο GitHub, οπότε το Claude το έχει. Μόλις απαντήσει, σε ειδοποιώ μέσα στην εφαρμογή.", page, request=row.id)


def simpler(ctx: Ctx) -> Section:
    """The last answer in easier words: its first sentence, and what each of its terms means."""
    last = ctx.db.scalar(select(AgentMessage).where(AgentMessage.role == "agent").order_by(AgentMessage.id.desc()).limit(1))
    keys = [k for k in nlu.find_concepts(nlu.tokenize(last.text)) if k in GLOSSARY][:4] if last else []
    if last is None or not keys:
        return Section("Πες μου ποια λέξη ή ποια γραμμή δεν βγάζει νόημα, και την εξηγώ. Αν θέλεις να γράφεται αλλιώς μέσα στην εφαρμογή, στείλ' το στο Claude με το κουμπί.",
                       private=bool(last and last.private), offer="idea")  # fmt: skip
    lines = ["Με απλά λόγια, οι λέξεις που είχε η απάντηση:"]
    for k in keys:
        title, text = GLOSSARY[k]
        lines.append(f"• {title}: {re.split(r'(?<=[.;!]) ', text)[0]}")
    lines.append("Αν θέλεις να γράφεται πιο απλά και μέσα στην εφαρμογή, στείλ' το στο Claude με το κουμπί.")
    return Section("\n".join(lines), private=last.private, offer="idea")


def upgrade_info(ctx: Ctx) -> Section:
    """Which version runs, whether a newer one was seen, and how it goes in."""
    from app.api.system import APP_VERSION

    v = updates.view(ctx.db)
    text = f"Τρέχει η έκδοση {APP_VERSION}. "
    if v["new"]:
        text += f"Υπάρχει νεότερη, η {v['new']['version']}."
        if v["new"]["notes"]:
            text += "\nΤι φέρνει:\n" + "\n".join(f"• {n}" for n in v["new"]["notes"][:5])
    elif v["error"]:
        text += f"Δεν ξέρω αν υπάρχει νεότερη. {v['error']}"
    elif v["checked_at"]:
        text += f"Κοίταξα {ago(datetime.fromisoformat(v['checked_at']))} και είναι η τελευταία που έχει βγει."
    else:
        text += "Δεν έχω κοιτάξει ακόμα αν υπάρχει νεότερη."
    if v["coming"]:
        text += f" Η {v['coming']} δοκιμάζεται τώρα. Μόλις βγει, θα δεις το «Reload» πάνω δεξιά."
    if v["can_install"]:
        text += ("\n\nΌταν υπάρχει νέα, πατάς «Reload» πάνω δεξιά, στον υπολογιστή. Κατεβαίνουν μόνο όσα άλλαξαν, "
                 "δοκιμάζονται στην άκρη και μπαίνουν χωρίς να κλείσει τίποτα. Αν μια έκδοση δεν ανοίγει σωστά, γυρίζω "
                 "μόνος μου σε αυτήν που είχες. Χωρίς να το πατήσεις δεν αλλάζει τίποτα, και τα δεδομένα σου μένουν όπως είναι.")
        return Section(text, [("Ενημέρωση", "/health#upgrade"), ("Backups", "/security#backups")], ["Δουλεύουν όλα κανονικά;"], ["Οδηγίες της εφαρμογής"])
    text += "\n\nΓια να βάλεις νεότερη:\n1. Κάνε «Backup τώρα» στην Ασφάλεια.\n"
    text += {
        "windows": "2. Άνοιξε το νέο GoldSeeker-Setup και πάτα Επόμενο και Εγκατάσταση. Κλείνει μόνο του το παλιό.\n",
        "mac": "2. Κλείσε με εντελώς από την Υγεία Συστήματος, και σύρε το νέο GoldSeeker στις Εφαρμογές με «Αντικατάσταση».\n",
    }.get(background.system_name(), "2. Κλείσε με εντελώς από την Υγεία Συστήματος, και αποσυμπίεσε το νέο στη θέση του παλιού.\n")
    text += ("3. Άνοιξέ με και δες τον αριθμό έκδοσης στην Υγεία Συστήματος.\n"
             "Δεν χάνεται τίποτα: τα δεδομένα σου είναι σε άλλον φάκελο από το πρόγραμμα, και πριν αλλάξω τη βάση κρατάω αντίγραφο.")
    return Section(text, [("Οδηγός αναβάθμισης", "/health#upgrade"), ("Backups", "/security#backups")], ["Δουλεύουν όλα κανονικά;"], ["Οδηγίες της εφαρμογής"])


def tried_everything(ctx: Ctx) -> Section:
    page = ("Υγεία Συστήματος", "/health")
    try:
        r = ctx.live.try_all(ctx.db, ctx.user)
    except selftest.AlreadyRunning:
        return Section("Μια δοκιμή τρέχει ήδη. Ρώτα με ξανά σε λίγα δευτερόλεπτα.", [page], [], ["Δοκιμή της εφαρμογής"])
    rows = [i for g in r["groups"] for i in g["items"]]
    bad = [i for i in rows if i["status"] in ("warning", "critical")]
    lines = [f"Τα δοκίμασα όλα τώρα, σε {num(r['seconds'], 1)} δευτερόλεπτα: " + (f"δουλεύουν και τα {r['total']}." if not bad else f"δουλεύουν {r['ok']} από {r['total']}.")]
    lines += [f"⚠ {i['title']}: {i['detail']}" for i in bad]
    lines += [f"• {i['title']}: {i['detail']}" for i in rows if i["status"] == "ok" and i["key"] in ("rules", "encryption", "prices", "clock")]
    return Section("\n".join(lines), [page, *dict.fromkeys((i["title"], i["link"]) for i in bad if i["link"] and i["link"] != "/health")][:3], ["Κάτι χάλασε", "Τι έγινε με τα αιτήματά μου;"], ["Δοκιμή της εφαρμογής"], private=True)


def health_info(ctx: Ctx) -> Section:
    if nlu.has(ctx.plan.tokens, *WINDOW_CLOSED):
        return window_closed(ctx)
    if nlu.wants_test(ctx.plan.tokens) and not on_phone():
        return tried_everything(ctx)
    r = health.report(ctx.db)
    bad = [c for c in r["checks"] if c["status"] != "ok"]
    lines = [f"GoldSeeker {r['version']}: " + ("όλα δουλεύουν κανονικά." if not bad else f"{count(len(bad), 'σημείο θέλει', 'σημεία θέλουν')} προσοχή.")]
    lines += [f"⚠ {c['title']}: {c['detail']}" for c in bad]
    show = {"backup", "drill", "research"} if not nlu.has(ctx.plan.tokens, "χωρο", "δισκο*", "πηγεσ") else {"backup", "disk", "providers", "database"}
    lines += [f"• {c['title']}: {c['detail']}" for c in r["checks"] if c["status"] == "ok" and c["key"] in show]
    links = [("Πηγές Δεδομένων", "/data-sources")] if on_phone() else [("Υγεία Συστήματος", "/health"), ("Backups", "/security#backups")]
    return Section("\n".join(lines), links, ["Πότε είναι η επόμενη σάρωση;"], ["Έλεγχοι συστήματος"])


GLOSSARY: dict[str, tuple[str, str]] = {
    "rsi": ("RSI", "Δείκτης από 0 έως 100 που δείχνει πόσο απότομα κινήθηκε η τιμή τις τελευταίες 14 ημέρες. Πάνω από 70 λέγεται «υπεραγορασμένο», κάτω από 30 «υπερπουλημένο». Σε δυνατή τάση μπορεί να μείνει εκεί για εβδομάδες, οπότε μόνο του δεν είναι σήμα."),
    "ema": ("EMA (κινητός μέσος όρος)", "Ο μέσος όρος της τιμής των τελευταίων ημερών, με περισσότερο βάρος στις πρόσφατες. Ο EMA200 δείχνει τη μεγάλη τάση: πάνω του η αγορά είναι γενικά ανοδική, κάτω του πτωτική. Η εφαρμογή βγάζει σήματα μόνο όταν το Bitcoin κλείνει πάνω από τον δικό του EMA200."),
    "atr": ("ATR", "Πόσο κουνιέται συνήθως η τιμή μέσα σε μία ημέρα. Το κινούμενο stop της εφαρμογής μπαίνει 3 φορές το ATR κάτω από το ψηλότερο σημείο, για να μην το χτυπάει ο καθημερινός θόρυβος."),
    "macd": ("MACD", "Συγκρίνει δύο κινητούς μέσους όρους για να δείξει αν η ορμή δυναμώνει ή σβήνει. Καθυστερεί, γιατί βασίζεται σε παλιές τιμές."),
    "stop": ("Stop loss", "Η τιμή στην οποία αποδέχεσαι ότι έκανες λάθος και πουλάς, για να μείνει η ζημιά μικρή. Το αποφασίζεις ΠΡΙΝ αγοράσεις. Σε απότομη πτώση μπορεί να πουληθεί λίγο χαμηλότερα από όσο όρισες."),
    "trailing": ("Κινούμενο (trailing) stop", "Ένα stop που ανεβαίνει μαζί με την τιμή και δεν κατεβαίνει ποτέ. Έτσι κρατάς μέρος του κέρδους χωρίς να μαντεύεις την κορυφή."),
    "support": ("Στήριξη και αντίσταση", "Στήριξη είναι μια τιμή όπου στο παρελθόν σταμάτησε η πτώση, αντίσταση εκεί όπου σταμάτησε η άνοδος. Είναι ζώνες, όχι τοίχοι: σπάνε συχνά."),
    "drawdown": ("Drawdown", "Πόσο έπεσε ένα ποσό από την καλύτερη στιγμή του. Αν από 1.000 € πας στα 700 €, το drawdown είναι 30%, και θέλεις +43% για να γυρίσεις εκεί που ήσουν."),
    "mcap": ("Κεφαλαιοποίηση (market cap)", "Τιμή επί όσα νομίσματα κυκλοφορούν. Αυτή δείχνει αν κάτι είναι μεγάλο ή μικρό, όχι η τιμή του ενός νομίσματος."),
    "fdv": ("FDV", "Η κεφαλαιοποίηση αν κυκλοφορούσαν ΟΛΑ τα νομίσματα που θα υπάρξουν. Αν είναι πολύ μεγαλύτερη από τη σημερινή, έρχονται πολλά νέα νομίσματα που μπορεί να πιέσουν την τιμή."),
    "tvl": ("TVL", "Πόσα χρήματα έχουν κλειδώσει οι χρήστες σε ένα DeFi πρωτόκολλο. Δείχνει αν το χρησιμοποιεί πραγματικά κόσμος."),
    "volume": ("Όγκος συναλλαγών", "Πόσα χρήματα άλλαξαν χέρια, συνήθως σε 24 ώρες. Χαμηλός όγκος σημαίνει ότι δύσκολα πουλάς χωρίς να ρίξεις την τιμή."),
    "slippage": ("Slippage", "Η διαφορά ανάμεσα στην τιμή που είδες και σε αυτήν που τελικά πήρες. Μεγαλώνει με μεγάλα ποσά και μικρά νομίσματα. Με εντολή limit το αποφεύγεις."),
    "spread": ("Spread", "Η διαφορά ανάμεσα στην τιμή αγοράς και πώλησης την ίδια στιγμή. Είναι κρυφό κόστος: το πληρώνεις ακόμα κι όταν η χρέωση γράφει 0%."),
    "staking": ("Staking", "Κλειδώνεις νομίσματα για να λειτουργεί ένα δίκτυο και παίρνεις μια ανταμοιβή. Δεν είναι τόκος τράπεζας: η τιμή μπορεί να πέσει περισσότερο από όσο κερδίζεις, και συχνά δεν μπορείς να πουλήσεις αμέσως."),
    "dca": ("DCA", "Αγοράζεις σταθερό ποσό σε σταθερές ημερομηνίες, ό,τι κι αν κάνει η τιμή. Δεν ψάχνεις την τέλεια στιγμή, αλλά ούτε προστατεύεσαι από μεγάλη πτώση."),
    "dominance": ("Κυριαρχία Bitcoin", "Τι μέρος της συνολικής αγοράς είναι Bitcoin. Όταν ανεβαίνει, τα altcoins συνήθως πάνε χειρότερα."),
    "risk_off": ("Risk-off / risk-on", "Risk-off: ο κόσμος φεύγει από τα ριψοκίνδυνα και πέφτουν σχεδόν όλα μαζί. Risk-on είναι το αντίθετο."),
    "stablecoin": ("Stablecoin", "Νόμισμα που προσπαθεί να αξίζει πάντα όσο ένα δολάριο ή ευρώ. Η εφαρμογή δεν τα προτείνει ως επένδυση. Κάποια στο παρελθόν έχασαν τη σύνδεσή τους (depeg)."),
    "leverage": ("Μόχλευση / futures / margin", "Συναλλαγή με δανεικά. Μια μικρή κίνηση μπορεί να μηδενίσει το ποσό σου. Η εφαρμογή δεν τα υποστηρίζει και δεν θα στα προτείνει ποτέ."),
    "fear_greed": ("Fear & Greed", "Δείκτης 0–100 που μετράει τη διάθεση της αγοράς: κοντά στο 0 φόβος, κοντά στο 100 απληστία. Βγαίνει από μεταβλητότητα, όγκο, κοινωνικά δίκτυα και κυριαρχία του Bitcoin. Περιγράφει το τώρα, δεν προβλέπει. Δεν τον χρησιμοποιώ στα σήματα: το δικό μου «κλίμα αγοράς» βγαίνει από την τάση και το πόσα νομίσματα ανεβαίνουν."),
    "waiting": ("Αναμονή επιβεβαίωσης", "Η εικόνα του νομίσματος είναι ενδιαφέρουσα, αλλά λείπει κάτι: σκορ, όγκος, ή η τάση του Bitcoin. Δεν το λέω ευκαιρία μέχρι να συμπληρωθεί. Μέχρι τότε μόνο το κοιτάμε."),
    "fomo": ("FOMO", "Ο φόβος μήπως χάσεις την άνοδο. Οδηγεί σε αγορές ψηλά, αφού η κίνηση έχει ήδη γίνει. Γι' αυτό σε ρωτάω το γιατί πριν γράψεις μια αγορά."),
    "whale": ("Φάλαινα (whale)", "Διεύθυνση με πάρα πολλά νομίσματα. Μια μεγάλη μεταφορά δεν είναι απαραίτητα αγορά ή πώληση, και οι φάλαινες δεν έχουν πάντα δίκιο."),
    "airdrop": ("Airdrop", "Δωρεάν μοίρασμα νομισμάτων σε χρήστες ενός έργου. Τα περισσότερα «airdrop» που σου στέλνουν είναι απάτη: μη συνδέσεις πορτοφόλι και μη δώσεις ποτέ τις λέξεις σου."),
    "bridge": ("Bridge (γέφυρα)", "Υπηρεσία που μεταφέρει νομίσματα από ένα δίκτυο σε άλλο. Οι γέφυρες έχουν δεχτεί μερικές από τις μεγαλύτερες κλοπές, οπότε άφησέ τες αν δεν είναι ανάγκη."),
    "hodl": ("HODL", "Κρατάω ό,τι κι αν γίνει. Στο Bitcoin έχει δουλέψει σε βάθος χρόνων, με πτώσεις 70–80% στη διαδρομή. Στα περισσότερα μικρά νομίσματα δεν δούλεψε."),
    "risk_reward": ("Κέρδος προς ρίσκο", "Πόσα μπορείς να κερδίσεις ως τον στόχο, για κάθε 1 € που χάνεις στο stop. Ζητάω τουλάχιστον 1,5, μετά τις χρεώσεις. Με λίγες επιτυχίες στις δέκα, μόνο έτσι βγαίνει ο λογαριασμός."),
    "correlation": ("Συσχέτιση", "Πόσο μαζί κινούνται δύο νομίσματα: 1 σημαίνει ίδια κίνηση, 0 καμία σχέση. Τα περισσότερα κινούνται πολύ μαζί με το Bitcoin, άρα πολλά νομίσματα δεν σημαίνει λιγότερο ρίσκο."),
    "ath": ("ATH / ATL", "Η υψηλότερη και η χαμηλότερη τιμή που έπιασε ποτέ ένα νόμισμα. Το ότι είναι μακριά από την κορυφή του δεν το κάνει φθηνό: τα περισσότερα δεν ξαναγύρισαν ποτέ εκεί."),
    "layers": ("Layer 1 και Layer 2", "Layer 1 είναι ένα δίκτυο που στέκει μόνο του, όπως το Bitcoin, το Ethereum και η Solana: έχει δική του ασφάλεια και δικές του χρεώσεις. Layer 2 είναι ένα δίκτυο που πατάει πάνω σε ένα Layer 1, όπως το Arbitrum και το Optimism στο Ethereum: κάνει τις συναλλαγές πιο γρήγορες και φθηνές και δανείζεται την ασφάλεια από κάτω."),
    "halving": ("Halving", "Περίπου κάθε 4 χρόνια μειώνεται στο μισό η ανταμοιβή των miners, άρα βγαίνουν λιγότερα νέα bitcoin."),
    "liquidity": ("Ρευστότητα", "Πόσο εύκολα αγοράζεις και πουλάς χωρίς να κουνήσεις την τιμή. Η εφαρμογή κόβει νομίσματα με χαμηλή ρευστότητα."),
    "volatility": ("Μεταβλητότητα", "Πόσο έντονα ανεβοκατεβαίνει η τιμή. Υψηλή μεταβλητότητα σημαίνει μεγαλύτερες κινήσεις και προς τις δύο κατευθύνσεις."),
    "profit_factor": ("Profit factor", "Συνολικά κέρδη διά συνολικές ζημιές. Πάνω από 1 η στρατηγική κέρδισε, κάτω από 1 έχασε."),
    "winrate": ("Ποσοστό επιτυχίας (win rate)", "Πόσες κινήσεις στις 100 έκλεισαν με κέρδος. Μόνο του δεν λέει πολλά: με 3 στις 10 κερδίζεις αν οι κερδισμένες είναι αρκετά μεγαλύτερες από τις χαμένες."),
    "backtest": ("Backtest / walk-forward", "Τρέχεις έναν κανόνα σε παλιές τιμές για να δεις τι θα είχε κάνει. Στο walk-forward οι ρυθμίσεις διαλέγονται σε ένα κομμάτι και κρίνονται στο επόμενο, που δεν το έχουν δει. Το παρελθόν δεν εγγυάται το μέλλον."),
    "paper": ("Paper trading", "Αγορές με εικονικά χρήματα και αληθινές τιμές. Μαθαίνεις και δοκιμάζεις χωρίς να ρισκάρεις τίποτα."),
    "altcoin": ("Altcoin", "Κάθε νόμισμα εκτός από το Bitcoin. Συνήθως πέφτουν περισσότερο από αυτό όταν πέφτει η αγορά."),
    "memecoin": ("Memecoin", "Νόμισμα που ξεκίνησε σαν αστείο, π.χ. DOGE ή PEPE. Η τιμή του στηρίζεται στη διάθεση του κόσμου, όχι σε κάποια χρήση."),
    "defi": ("DeFi", "Χρηματοοικονομικές υπηρεσίες, όπως δανεισμός ή ανταλλαγή, που τρέχουν ως πρόγραμμα σε blockchain, χωρίς τράπεζα. Λάθη στον κώδικα έχουν κοστίσει πολλά."),
    "nft": ("NFT", "Μοναδικό ψηφιακό πιστοποιητικό σε blockchain, συνήθως για εικόνες. Η εφαρμογή δεν ασχολείται με αυτά."),
    "blockchain": ("Blockchain", "Κοινό αρχείο συναλλαγών που το κρατούν χιλιάδες υπολογιστές μαζί, ώστε να μην μπορεί να το αλλάξει κάποιος μόνος του."),
    "wallet": ("Wallet και seed phrase", "Το wallet κρατάει τα κλειδιά των νομισμάτων σου. Η seed phrase (12 ή 24 λέξεις) τα ανοίγει όλα: μην τη γράψεις ποτέ σε εφαρμογή, chat ή φωτογραφία, ούτε σε μένα."),
    "gas": ("Gas", "Το τέλος που πληρώνεις στο δίκτυο για κάθε συναλλαγή. Αγορές μέσα στην πλατφόρμα σου δεν έχουν gas, οι μεταφορές προς τα έξω συνήθως έχουν."),
    "etf": ("ETF", "Προϊόν χρηματιστηρίου που ακολουθεί την τιμή, π.χ. του Bitcoin. Οι επενδυτές το αγοράζουν χωρίς να κρατούν οι ίδιοι νομίσματα."),
    "score": ("Τεχνικό σκορ", "Βαθμός 0–100 που βγάζει η εφαρμογή από τάση, ορμή, δομή και ρίσκο στο γράφημα. Θέλει τουλάχιστον 65 για να γίνει ένα νόμισμα υποψήφιο. Δεν είναι πιθανότητα ανόδου."),
    "veto": ("Αποκλεισμός (βέτο)", "Κόκκινη γραμμή που σταματάει ένα νόμισμα ό,τι σκορ κι αν έχει, π.χ. σοβαρή είδηση για hack."),
    "oversold": ("Υπερπουλημένο / υπεραγορασμένο", "RSI κάτω από 30 ή πάνω από 70. Σημαίνει ότι η κίνηση ήταν απότομη, όχι ότι θα γυρίσει."),
    "unlock": ("Token unlock", "Ημερομηνία που ελευθερώνονται νομίσματα της ομάδας ή επενδυτών. Αν πουλήσουν, η τιμή πιέζεται."),
    "rugpull": ("Rug pull", "Απάτη όπου οι δημιουργοί εξαφανίζονται με τα χρήματα και το νόμισμα μηδενίζεται. Συμβαίνει κυρίως σε πολύ μικρά και καινούργια νομίσματα."),
    "bull_bear": ("Bull / bear market", "Bull: μακρά ανοδική αγορά. Bear: μακρά πτωτική."),
    "limit_order": ("Limit και market", "Με limit ορίζεις εσύ την τιμή και περιμένεις: στο Revolut X συνήθως χωρίς χρέωση (maker), αλλά μπορεί να μην εκτελεστεί. Με market αγοράζεις αμέσως στην τρέχουσα τιμή και πληρώνεις χρέωση (taker)."),
    "tokenomics": ("Tokenomics", "Πόσα νομίσματα υπάρχουν, πόσα θα βγουν, ποιος τα κρατάει και πότε ξεκλειδώνουν."),
    "brier": ("Brier score", "Μετράει πόσο κοντά έπεσε η «σιγουριά» μιας πρόβλεψης στο τι έγινε. 0 είναι τέλειο."),
    "crypto": ("Κρυπτονόμισμα", "Ψηφιακό νόμισμα που δεν το εκδίδει τράπεζα, αλλά ένα δίκτυο υπολογιστών. Η τιμή του ορίζεται μόνο από προσφορά και ζήτηση, γι' αυτό κουνιέται τόσο."),
    "funding": ("Funding", "Στα συμβόλαια χωρίς λήξη (perpetual futures), η μία πλευρά πληρώνει την άλλη κάθε λίγες ώρες. Θετικό: πληρώνουν όσοι περιμένουν άνοδο. Αρνητικό: όσοι περιμένουν πτώση. Πολύ ψηλό σημαίνει ότι πολλοί κάθονται στην ίδια πλευρά."),
    "futures": ("Συμβόλαια (futures)", "Στοίχημα στην τιμή, συνήθως με δανεικά (μόχλευση): μια μικρή κίνηση ανάποδα μπορεί να μηδενίσει όσα έβαλες. Το GoldSeeker δείχνει τι κάνουν οι άλλοι εκεί, αλλά δεν κάνει και δεν προτείνει τέτοιες συναλλαγές."),
    "open_interest": ("Ανοιχτές θέσεις (open interest)", "Πόσα χρήματα είναι μέσα σε συμβόλαια που δεν έχουν κλείσει. Όταν μεγαλώνουν απότομα, μια κίνηση της τιμής κλείνει πολλά μαζί και δυναμώνει."),
    "fibonacci": ("Fibonacci", "Γραμμές στο 23,6%, 38,2%, 50%, 61,8% και 78,6% της τελευταίας μεγάλης κίνησης: δείχνουν πόσο μέρος της δόθηκε πίσω. Πολλοί τις κοιτούν, αλλά δεν έχει αποδειχθεί ότι προβλέπουν."),
    "volume_profile": ("Όγκος ανά τιμή", "Σε ποιες τιμές έγιναν οι περισσότερες συναλλαγές. Εκεί έχουν αγοράσει πολλοί, γι' αυτό η τιμή συχνά κοντοστέκεται. Είναι εκτίμηση από τα κεριά, όχι πρόβλεψη."),
}  # fmt: skip


def concept(ctx: Ctx) -> Section:
    keys = nlu.find_concepts(ctx.plan.tokens)
    keys = [k for k in keys if k in GLOSSARY][:3]
    if not keys:
        return Section("Ποιον όρο να σου εξηγήσω; Ξέρω π.χ. RSI, EMA, stop loss, κεφαλαιοποίηση, spread, staking, drawdown, DCA.", ask=["Τι είναι το RSI;", "Τι είναι το stop loss;", "Τι είναι το spread;"])
    lines = []
    for k in keys:
        title, text = GLOSSARY[k]
        lines.append(f"{title}: {text}")
    btc = ctx.asset("BTC")
    t = (btc.technical or {}) if btc else {}
    if keys == ["rsi"] and t.get("rsi_14") is not None:
        lines.append(f"Για παράδειγμα, το RSI του BTC τώρα είναι {num(t['rsi_14'], 0)}.")
    elif keys == ["ema"] and ctx.trend.get("gap_pct") is not None:
        lines.append(f"Τώρα το BTC είναι {pct(ctx.trend['gap_pct'])} από τον μέσο όρο του των 200 ημερών.")
    elif keys == ["dominance"] and ctx.cycle and (ctx.cycle.market or {}).get("btc_dominance_pct") is not None:
        lines.append(f"Τώρα είναι {plain_pct(ctx.cycle.market['btc_dominance_pct'])}.")
    more = [k for k in ("stop", "rsi", "drawdown", "spread", "mcap") if k not in keys][:2]
    links = []
    if {"fibonacci", "volume_profile"} & set(keys):
        shown = ctx.assets[0] if ctx.assets else btc
        lines.append("Τα ανοίγεις με τα δύο κουμπιά κάτω από το γράφημα κάθε νομίσματος.")
        links = [(f"Γράφημα {shown.symbol}", f"/asset?id={shown.coingecko_id}")] if shown else []
    return Section("\n\n".join(lines), links, ask=[f"Τι σημαίνει {GLOSSARY[k][0].split(' (')[0]};" for k in more])


def cost(ctx: Ctx) -> Section:
    return Section(
        "Κανόνας #1: δεν πληρώνουμε τίποτα χωρίς το δικό σου ΟΚ.\n"
        "Τώρα απαντάω δωρεάν, με τα δεδομένα της εφαρμογής και δημόσιες πηγές.\n"
        "Για ελεύθερη συζήτηση υπάρχουν δύο δρόμοι:\n"
        "• Ollama: δωρεάν μοντέλο, μόνο στον υπολογιστή σου. Το εγκαθιστάς από το ollama.com, κατεβάζεις ένα μοντέλο και το διαλέγεις στις Ρυθμίσεις μου. Θέλει αρκετή μνήμη (από 8 GB και πάνω).\n"
        "• Claude: πιο δυνατό, με πληρωμή ανά χρήση. Χρειάζεται κλειδί Claude API (η συνδρομή claude.ai δεν δουλεύει εδώ) και μηνιαίο όριο που εγκρίνεις εσύ στον «Κανόνα #1». Ένα μήνυμα κοστίζει συνήθως λίγα λεπτά του ευρώ και το όριο δεν ξεπερνιέται ποτέ.",
        [("Κανόνας #1", "/rule-1")], ["Τι μπορείς να κάνεις;"],
    )  # fmt: skip


def intro_text(name: str) -> str:
    return (
        f"Είμαι ο {name}, ο βοηθός έρευνας του GoldSeeker. Ψάχνω σε 250 νομίσματα, στις ειδήσεις, στα θεμελιώδη, στα σήματα και στο χαρτοφυλάκιό σου, "
        "και σου απαντάω δωρεάν. Γράψε μου όπως μιλάς: με ή χωρίς τόνους, με λάθη ή με λατινικά γράμματα.\n\n"
        "Μπορώ π.χ. να:\n"
        "• βρω νομίσματα με κριτήρια: «ποια έχουν RSI κάτω από 30;»\n"
        "• συγκρίνω: «ETH ή SOL;»\n"
        "• εξηγήσω μια κίνηση: «γιατί έπεσε το BTC;»\n"
        "• υπολογίσω: «αν βάλω 100€ στο ETH και ανέβει 10%;»\n"
        "• ψάξω ειδήσεις: «ειδήσεις για ETF»\n"
        "• σου πω πώς πας: «πώς πάει το χαρτοφυλάκιό μου;»\n"
        "• προσέχω όσα αγόρασες: «πού είναι τα stop μου;»\n"
        "• κλείσω την εβδομάδα: «πώς πήγε η εβδομάδα μου;»\n"
        "• δω ποιες σκέψεις σου βγήκαν σωστές: «πώς πάνε οι αποφάσεις μου;»\n"
        "• μαζέψω τις κινήσεις της χρονιάς: «κατάσταση για τον λογιστή»\n\n"
        "Δεν αγοράζω ποτέ τίποτα μόνος μου και δεν ξεπερνάω τα όρια προστασίας σου."
    )


def intro(ctx: Ctx) -> Section:
    f = nlu.fold(ctx.plan.tokens[0].raw) if ctx.plan.tokens else ""
    if nlu.has(ctx.plan.tokens, "ευχαριστω", "μπραβο", "thanks"):
        return Section("Να 'σαι καλά! Ό,τι άλλο θέλεις, ρώτα με.", ask=["Τι βρήκες σήμερα;", "Πώς πάει η αγορά;"])
    if len(ctx.plan.tokens) <= 3 and f and not nlu.has(ctx.plan.tokens, "βοηθεια", "help", "εισαι", "λενε", "μπορεισ", "κανεισ", "ξερεισ"):
        hello = "Γεια σου!"
        if ctx.cycle is not None:
            m = ctx.cycle.market or {}
            hello += f" Η αγορά είναι {pct(m.get('market_cap_change_24h_pct'))} στο 24ωρο και {'δεν έχω υποψήφια' if not ctx.cycle.candidates else 'έχω ' + count(ctx.cycle.candidates, 'υποψήφιο', 'υποψήφια')} από την τελευταία σάρωση."
        return Section(hello + f"\nΕίμαι ο {ctx.name}. Τι θέλεις να δούμε;", ask=["Τι μπορείς να κάνεις;", "Πώς πάει η αγορά;", "Τι βρήκες σήμερα;"])
    return Section(intro_text(ctx.name), ask=["Τι βρήκες σήμερα;", "Ποια ανέβηκαν πιο πολύ σήμερα;", "Σύγκρινε BTC με ETH"])


def other(ctx: Ctx) -> Section:
    # Before giving up, look for the words in the news: "what about X" often is about the news.
    words = [w for w in ctx.plan.topic if re.fullmatch(r"[a-z0-9]{4,}", w)] if _is_greek(ctx.plan) else []
    if words:
        cond = [NewsItem.title.ilike(f"%{w}%") for w in words[:4]]
        hits = ctx.db.scalars(select(NewsItem).where(or_(*cond)).order_by(NewsItem.published_at.desc()).limit(4)).all()
        if hits:
            return Section("Δεν είμαι σίγουρος τι ακριβώς ρωτάς, αλλά βρήκα αυτά στις ειδήσεις:\n" + "\n".join(_news_line(n) for n in hits), [("Ειδήσεις", "/news")])
    if nlu.has(ctx.plan.tokens, "αγορασε|πουλησε μου|για|τα|το", "εκτελεσε"):
        return Section("Δεν αγοράζω και δεν πουλάω ποτέ εγώ: αυτό το κάνεις μόνο εσύ, στην πλατφόρμα σου. Μπορώ να σου δείξω τα δεδομένα για να αποφασίσεις, ή να το δοκιμάσεις με εικονικά χρήματα.", [("Paper Trading", "/paper")], ["Τι βρήκες σήμερα;"])
    known = nlu.has(ctx.plan.tokens, *(c for c, _ in nlu.CUES["other"]))
    lead = "Αυτό είναι έξω από όσα ξέρω: ασχολούμαι μόνο με crypto και με την εφαρμογή." if known else "Δεν κατάλαβα τι ακριβώς θέλεις. Πες το μου αλλιώς ή διάλεξε κάτι από κάτω."
    lead += "\nΑν θα ήθελες να το ξέρω, πάτα το κουμπί από κάτω ή γράψε μου «στείλ' το», και πάει στο Claude για να φτιαχτεί."
    return Section(lead, ask=["Τι μπορείς να κάνεις;", "Πώς πάει η αγορά;", "Τι βρήκες σήμερα;"], offer="missing")


def buy_check(ctx: Ctx) -> Section:
    """The same check as the page «Πριν αγοράσεις», in a few lines."""
    a = ctx.assets[0] if ctx.assets else None
    if a is None:
        return asset(ctx)
    plan = ctx.plan
    said = plan.amount_eur
    if said is None and plan.quantity and a.price_eur:
        said = plan.quantity * a.price_eur
    if said is None and plan.number is not None and plan.number >= 5:
        said = plan.number
    amount = Decimal(str(round(said, 2))) if said else sizing.USUAL_ORDER_EUR
    try:
        r = precheck.check(ctx.db, ctx.user, a.coingecko_id, amount)
    except precheck.PrecheckError as e:
        return Section(f"{e}.", [("Πριν αγοράσεις", "/check")])
    why = {"no": "Κάτι από αυτά πρέπει να αλλάξει πρώτα.", "careful": "Δεν ξεπερνά τα όριά σου, αλλά δες πρώτα αυτά."}.get(r["verdict"], r["text"])
    head = f"{a.symbol} με {eur(amount)}: {r['title']}. {why}"
    if said is None:
        head += f" Δεν είπες ποσό, οπότε το είδα για {eur(amount)}."
    parts = [head]
    for level, title in (("stop", "Το σταματάει"), ("warn", "Θέλει προσοχή"), ("unknown", "Δεν το ξέρω")):
        texts = [p["text"] for p in r["points"] if p["level"] == level]
        if texts:
            more = f"\n• και {len(texts) - 5} ακόμα στη σελίδα" if len(texts) > 5 else ""
            parts.append(f"{title}:\n" + "\n".join(f"• {x}" for x in texts[:5]) + more)
    n = r["numbers"]
    if n["known"]:
        if Decimal(n["round_trip_cost_eur"]) > 0:
            line = f"Μόνο οι χρεώσεις αγοράς και πώλησης είναι {eur(n['round_trip_cost_eur'])}: πρέπει να ανέβει {plain_pct(n['breakeven_move_pct'], 2)} για να βγεις στα ίσα."
        else:
            line = "Με εντολή limit η πλατφόρμα σου δεν παίρνει προμήθεια."
        if not n["spread_included"]:
            line += " Το spread δεν είναι μέσα, επειδή δεν το ξέρω."
        if n["at_stop_eur"] is not None:
            line += f" Αν πέσει ως το stop, το αποτέλεσμα είναι {_signed(n['at_stop_eur'])}."
        parts.append(line)
    if r["evidence"]:
        parts.append(evidence.sentence(r["evidence"]))
    if r["verdict"] != "ok":
        parts.append("Μπορείς να το δοκιμάσεις με εικονικά χρήματα, ή να γράψεις στο ημερολόγιο γιατί έμεινες έξω.")
    links = [("Πριν αγοράσεις", f"/check?coin={a.coingecko_id}"), ("Δοκίμασέ το εικονικά", f"/paper?coin={a.coingecko_id}"), asset_link(a)]
    return Section("\n\n".join(parts) + "\n\n" + NO_ADVICE, links, [f"Είναι ασφαλές το {a.symbol};", f"Στηρίξεις και stop για το {a.symbol}", "Ποια είναι τα όριά μου;"],
                   ["Τα όριά σου και η τελευταία σάρωση (μόνο στις δικές σου συσκευές)"], True)


def not_this_money(ctx: Ctx) -> Section:
    return Section(
        "Όχι. Ο πρώτος κανόνας προστασίας της εφαρμογής: ποτέ δανεικά, ποτέ το αποθεματικό έκτακτης ανάγκης, ποτέ χρήματα για νοίκι, λογαριασμούς ή άλλες ανάγκες.\n"
        "Τα κρυπτονομίσματα μπορούν να χάσουν τα μισά σε λίγες εβδομάδες. Αν αυτά τα χρήματα τα χρειαστείς τότε, θα πουλήσεις στη χειρότερη στιγμή, και το δάνειο θα πρέπει να πληρωθεί όπως και να έχει.\n"
        "Επενδύεις μόνο ό,τι περισσεύει, μέχρι το μηνιαίο όριο που υπολογίζει η εφαρμογή. Αν θέλεις να δοκιμάσεις μια ιδέα τώρα, κάνε την με εικονικά χρήματα.",
        [("Διαχείριση Ρίσκου", "/risk"), ("Paper Trading", "/paper"), ("Οικονομικό Προφίλ", "/finance")], ["Πόσα μπορώ να βάλω;", "Πώς πάει το paper trading;"], ["Κανόνες προστασίας"], True,
    )  # fmt: skip


def no_orders(ctx: Ctx) -> Section:
    a = ctx.assets[0] if ctx.assets else None
    buying = nlu.says(ctx.plan.tokens, "αγορασε|αγορασετε|buy")
    said = Section(
        "Δεν αγοράζω και δεν πουλάω ποτέ αληθινά χρήματα: η εντολή είναι πάντα δική σου, στην πλατφόρμα σου. "
        + ("Αυτό που κάνω είναι να ελέγξω πριν αν χωράει στα όριά σου." if buying else "Όταν την κάνεις, γράψε την πώληση στο Χαρτοφυλάκιο για να μετρηθεί το αποτέλεσμα."),
        [("Χαρτοφυλάκιο", "/portfolio"), ("Paper Trading", "/paper")], [f"Πού είναι το stop του {a.symbol};"] if a else ["Πού είναι τα stop μου;"], [], True,
    )  # fmt: skip
    if not buying or a is None:
        return said
    more = buy_check(ctx)
    return Section(f"{said.text}\n\n{more.text}", more.links + said.links, more.ask, more.sources, True)


HOWTO = {
    "2fa": ("Στη σελίδα «Ασφάλεια» πάτα «Ενεργοποίηση 2FA», σκάναρε το QR με μια εφαρμογή κωδικών στο κινητό και γράψε τα 6 ψηφία. Γράψε και το κλειδί που σου δείχνει σε χαρτί: αν χάσεις το κινητό, μόνο με αυτό ξαναμπαίνεις.", ("Ασφάλεια", "/security")),
    "password": ("Στη σελίδα «Ασφάλεια», «Αλλαγή κωδικού»: γράφεις τον τωρινό και δύο φορές τον νέο. Οι άλλες συνδέσεις κλείνουν μόνες τους. Αν τον έχεις ξεχάσει, δεν υπάρχει άλλος τρόπος να μπεις: κανείς άλλος δεν τον έχει.", ("Ασφάλεια", "/security")),
    "telegram": ("Στη σελίδα «Ειδοποιήσεις», στις ρυθμίσεις, βάζεις το δικό σου bot του Telegram (δωρεάν, από τον @BotFather) και πατάς «Δοκιμή». Ποσά δεν στέλνονται ποτέ εκεί, μόνο τι συνέβη.", ("Ειδοποιήσεις", "/notifications")),
    "email": ("Στη σελίδα «Ειδοποιήσεις», στις ρυθμίσεις, βάζεις τα στοιχεία αποστολής του email σου και πατάς «Δοκιμή». Ποσά δεν στέλνονται ποτέ εκεί, μόνο τι συνέβη.", ("Ειδοποιήσεις", "/notifications")),
    "quiet": ("Στη σελίδα «Ειδοποιήσεις» ορίζεις ώρες ησυχίας. Ό,τι βγει τότε περιμένει και έρχεται μαζί μόλις τελειώσουν, εκτός από τα πολύ σοβαρά αν το επιτρέψεις.", ("Ειδοποιήσεις", "/notifications")),
    "recovery": ("Στη σελίδα «Ασφάλεια», στα κρυπτογραφημένα backups: γράφεις τον κωδικό σου και το βλέπεις ή το κατεβάζεις. Κράτα το έξω από τον υπολογιστή. Χωρίς αυτό κανένα backup δεν ανοίγει αλλού.", ("Ασφάλεια", "/security#backups")),
}  # fmt: skip


def howto(ctx: Ctx) -> Section:
    if ctx.plan.about == "unread":
        new = notifications.items(ctx.db, ctx.user, 5, unread_only=True)
        n = notifications.unread_count(ctx.db, ctx.user)
        if not n:
            return Section("Δεν έχεις αδιάβαστες ειδοποιήσεις.", [("Ειδοποιήσεις", "/notifications")], ["Τι να κάνω σήμερα;"], [], True)
        lines = [f"Έχεις {count(n, 'αδιάβαστη ειδοποίηση', 'αδιάβαστες ειδοποιήσεις')}:", *(f"• {x.title} ({ago(x.created_at)})" for x in new)]
        return Section("\n".join(lines), [("Ειδοποιήσεις", "/notifications")], ["Τι να κάνω σήμερα;"], [], True)
    text, link = HOWTO[ctx.plan.about or "2fa"]
    return Section(text, [link], ["Δουλεύουν όλα κανονικά;"], ["Οδηγίες της εφαρμογής"])


def my_budget(ctx: Ctx) -> Section:
    """The household's own figures, from the profile the owner approved. Private: never leaves this computer."""
    links = [("Οικονομικό Προφίλ", "/finance"), ("Διαχείριση Ρίσκου", "/risk")]
    sc = sizing.build_context(ctx.db, ctx.user)
    s = sc.summary
    if s is None:
        return Section("Δεν έχεις εγκεκριμένο οικονομικό προφίλ ακόμα, οπότε δεν το ξέρω.", links[:1], [], [], True)
    lines = [f"Αποθεματικό: {eur(s.emergency_savings)} από {eur(s.emergency_target)}" + (f", λείπουν {eur(s.emergency_gap)}." if s.emergency_gap > 0 else ": είναι γεμάτο.")]
    lines.append(f"Κάθε μήνα περισσεύουν {eur(s.disposable_income)} μετά τα έξοδα και τις δόσεις, και από αυτά έως {eur(s.crypto_monthly_cap)} επιτρέπεται να πάνε σε crypto.")
    if sc.fund is not None:
        lines.append(f"Ταμείο Ευκαιριών: {eur(sc.fund['balance_eur'])}, από μήνες που δεν ξόδεψες όλο το όριο." + (" Τώρα είναι παγωμένο." if sc.fund["frozen"] else ""))
    return Section("\n".join(lines), links, ["Πόσα μπορώ να βάλω;", "Πόσα ξόδεψα τον τελευταίο μήνα;"], ["Το προφίλ σου (μόνο στις δικές σου συσκευές)"], True)


def my_guard(ctx: Ctx) -> Section:
    """The trailing stop of what was really bought, and what a fall of Bitcoin would do to all of it."""
    links = [("Φύλακας", "/guard"), ("Χαρτοφυλάκιο", "/portfolio")]
    src = ["Οι αγορές σου (μόνο στις δικές σου συσκευές)", "Binance"]
    v = guard.view(ctx.db, ctx.user)
    has_it = [c for c in v["coins"] if not ctx.plan.coins or c["symbol"] in ctx.plan.coins]
    if ctx.plan.percent is None and ctx.plan.coins and not has_it:
        return levels(ctx)  # not bought: the levels of the analysis
    if ctx.plan.percent is not None and not v["coins"]:
        return scenario(ctx)
    if not v["coins"]:
        return Section("Δεν έχεις αγορασμένα νομίσματα, οπότε δεν υπάρχει κάτι να φυλάξω. Μόλις γράψεις μια αγορά, βάζω μόνος μου stop και το ανεβάζω όσο ανεβαίνει η τιμή.", [links[0]], ["Πόσα μπορώ να βάλω;"], src, True)
    if ctx.plan.percent is not None:
        return _if_it_falls(v, abs(ctx.plan.percent), links, src)
    lines = []
    for c in has_it[:8]:
        if c["state"] == "stable":
            lines.append(f"• {c['symbol']}: σταθερό νόμισμα, δεν χρειάζεται stop.")
        elif c["stop_eur"] is None:
            lines.append(f"• {c['symbol']}: {'το stop ελέγχεται τώρα, ρώτα με ξανά σε ένα λεπτό' if v['waiting'] else 'δεν έχω ακόμα stop (λείπει το ιστορικό τιμών)'}.")
        elif c["state"] == "broken":
            lines.append(f"• {c['symbol']}: έπεσε κάτω από το stop των {eur(c['stop_eur'])}. Ο κανόνας λέει έξοδος.")
        else:
            room = f"{plain_pct(c['room_pct'])} πιο κάτω από την τιμή" if c["room_pct"] is not None else "αλλά δεν έχω πρόσφατη τιμή για να πω πόσο απέχει"
            lines.append(f"• {c['symbol']}: stop στα {eur(c['stop_eur'])}, {room}" + (". Ακόμα κι αν χτυπηθεί, βγαίνεις κερδισμένος." if c["locked"] else "."))
    at = v["at_stops"]
    if at["known"] and not ctx.plan.coins and all(c["stop_eur"] is not None or c["state"] == "stable" for c in v["coins"]):
        broken = [c["state"] == "broken" for c in v["coins"]]
        how = "Αν τα πουλούσες όλα τώρα, θα έχανες" if all(broken) else "Αν πουλούσες τώρα όσα έσπασαν και χτυπηθούν και τα άλλα stop, χάνεις" if any(broken) else "Αν χτυπηθούν όλα μαζί, χάνεις"
        lines.append(f"{how} περίπου {eur(at['loss_eur'])}." + (" Είναι πάνω από όσα σου μένουν να χάσεις αυτόν τον μήνα: μη βάλεις τίποτα άλλο." if at["over"] else ""))
    lines.append("Τα stop ανεβαίνουν μόνα τους και δεν κατεβαίνουν ποτέ. Την πώληση την κάνεις εσύ, στην πλατφόρμα σου.")
    return Section("\n".join(lines), links, ["Τι παθαίνω αν πέσει το Bitcoin 20%;", "Πώς πάει το χαρτοφυλάκιό μου;"], src, True)


def what_i_did(ctx: Ctx) -> Section:
    """What the owner did on one day: trades and thoughts, from their own records."""
    back = int(ctx.plan.about or 0)
    name = ("Σήμερα", "Χθες", "Προχθές")[back]
    links = [("Ημερολόγιο", "/journal"), ("Χαρτοφυλάκιο", "/portfolio")]
    src = ["Οι κινήσεις σου (μόνο στις δικές σου συσκευές)"]
    day = athens_local(utcnow()).date() - timedelta(days=back)
    since = utcnow() - timedelta(days=back + 2)
    real = [t for t in ctx.db.scalars(select(PortfolioTransaction).where(PortfolioTransaction.user_id == ctx.user.id, PortfolioTransaction.executed_at >= since).order_by(PortfolioTransaction.executed_at)) if athens_local(t.executed_at).date() == day]
    virtual = [t for t in ctx.db.scalars(select(PaperTrade).join(PaperAccount, PaperAccount.id == PaperTrade.account_id).where(PaperAccount.user_id == ctx.user.id, PaperTrade.executed_at >= since).order_by(PaperTrade.executed_at)) if athens_local(t.executed_at).date() == day]
    wrote = [r for r in journal.entries(ctx.db, ctx.user) if athens_local(r.created_at).date() == day]
    if not real and not virtual and not wrote:
        return Section(f"{name} δεν έχω γραμμένη καμία κίνησή σου, ούτε αληθινή ούτε εικονική. Αν έκανες κάτι στην πλατφόρμα σου, γράψ' το στο Χαρτοφυλάκιο.", links, ["Τι άλλαξε από χθες;", "Πώς πάει το χαρτοφυλάκιό μου;"], src, True)

    def told(t: PortfolioTransaction | PaperTrade) -> str:
        worth = Decimal(str(t.data["quantity"])) * Decimal(str(t.data["price_eur"]))
        return f"{'αγορά' if t.kind == 'buy' else 'πώληση'} {t.symbol} {eur(worth)}"

    lines = [f"{name}, {day:%d/%m}:"]
    if real:
        lines.append("• Με αληθινά χρήματα: " + ", ".join(told(t) for t in real[:8]) + (f" και άλλες {len(real) - 8}" if len(real) > 8 else "") + ".")
    if virtual:
        lines.append("• Εικονικά: " + ", ".join(told(t) for t in virtual[:8]) + (f" και άλλες {len(virtual) - 8}" if len(virtual) > 8 else "") + ".")
        if any(t.reason != "manual" for t in virtual):
            lines.append("  Κάποιες από τις εικονικές έγιναν αυτόματα.")
    if wrote:
        lines.append(f"• Έγραψες {len(wrote)} {'σκεπτικό' if len(wrote) == 1 else 'σκεπτικά'} στο ημερολόγιο.")
    return Section("\n".join(lines), links, ["Πώς πάνε οι αποφάσεις μου;", "Πώς πάει το χαρτοφυλάκιό μου;"], src, True)


def _if_it_falls(v: dict[str, Any], fall: float, links: list[tuple[str, str]], src: list[str]) -> Section:
    if not v["falls"]:
        return Section("Λείπει η τιμή κάποιου νομίσματος, οπότε δεν μπορώ να το υπολογίσω σωστά τώρα.", links, ["Πού είναι τα stop μου;"], src, True)
    if not any(-f["btc_pct"] == fall for f in v["falls"]):
        near = min(v["falls"], key=lambda f: abs(-f["btc_pct"] - fall))
        lines = [f"Το υπολογίζω για πτώσεις {', '.join(str(-f['btc_pct']) for f in v['falls'])}%. Το πιο κοντινό:"]
    else:
        near, lines = next(f for f in v["falls"] if -f["btc_pct"] == fall), []
    lines.append(f"Αν το Bitcoin πέσει {-near['btc_pct']}%, όσα έχεις θα έπεφταν περίπου {plain_pct(abs(near['portfolio_pct']))}, δηλαδή {eur(near['loss_eur'])}, αν δεν πουλούσες τίποτα στα stop.")
    if v["freezes_at_btc_pct"] is not None:
        lines.append(f"Από πτώση του Bitcoin γύρω στο {v['freezes_at_btc_pct']}% και πάνω, η εφαρμογή παγώνει κάθε νέα αγορά.")
    lines.append("Είναι εκτίμηση από το πώς κινήθηκαν τις τελευταίες 90 ημέρες, όχι πρόβλεψη. Σε πανικό τα μικρά πέφτουν συχνά περισσότερο.")
    return Section("\n".join(lines), links, ["Πού είναι τα stop μου;", "Πόσα μπορώ να βάλω;"], src, True)


SKILLS: dict[str, Callable[[Ctx], Section]] = {
    "asset": asset, "price": price, "levels": levels, "why": why, "risk": risk, "fundamentals": fundamentals, "compare": compare, "screen": screen,
    "candidates": candidates, "market": market, "flows": who_pushes, "btc_trend": btc_trend, "changes": changes, "news": news_search, "limits": limits, "portfolio": portfolio,
    "paper": paper_account, "dca": monthly_buy, "weekly": week, "journal": decisions, "statement": for_accountant, "today": my_day, "check": buy_check, "watchlist": watch, "accuracy": accuracy, "rule": rule_info, "scenario": scenario, "fees": fees, "concept": concept,
    "schedule": schedule, "health": health_info, "devices": other_devices, "upgrade": upgrade_info, "report": app_request, "send": send_request, "simpler": simpler, "spending": spending, "wallets": my_wallets, "ecosystems": ecosystems, "funding": funding, "import": import_help, "race": two_rules, "truth": truth_table, "supply": new_supply, "forecast": forecast, "cost": cost, "intro": intro, "other": other,
    "borrowed": not_this_money, "order": no_orders, "howto": howto, "budget": my_budget, "guard": my_guard, "did": what_i_did,
}  # fmt: skip
# One clear question per topic, offered when the assistant is not sure what was meant.
EXAMPLE = {
    "borrowed": "Να βάλω το αποθεματικό μου στο {coin};", "order": "Αγόρασε 50€ {coin}", "howto": "Πώς βάζω 2FA;", "budget": "Πόσο αποθεματικό έχω;", "did": "Τι έκανα χθες;", "guard": "Πού είναι τα stop μου;",
    "asset": "Πες μου για το {coin}", "check": "Να βάλω 50€ στο {coin};", "price": "Πόσο έχει το {coin};", "levels": "Στηρίξεις και stop για το {coin}", "why": "Γιατί κινήθηκε το {coin};",
    "risk": "Είναι ασφαλές το {coin};", "fundamentals": "Θεμελιώδη του {coin}", "compare": "Σύγκρινε BTC με ETH", "screen": "Ποια έχουν το καλύτερο σκορ;",
    "candidates": "Τι βρήκες σήμερα;", "market": "Πώς πάει η αγορά;", "flows": "Τι κάνουν οι φάλαινες;", "btc_trend": "Πότε θα ξαναβγούν σήματα;", "changes": "Τι άλλαξε από χθες;",
    "news": "Τι ειδήσεις υπάρχουν;", "limits": "Πόσα μπορώ να βάλω;", "portfolio": "Πώς πάει το χαρτοφυλάκιό μου;", "paper": "Πώς πάει το paper trading;",
    "dca": "Νικάμε τη σταθερή μηνιαία αγορά BTC/ETH;", "weekly": "Πώς πήγε η εβδομάδα μου;",
    "journal": "Ποιες αποφάσεις μου βγήκαν σωστές;", "statement": "Βγάλε κατάσταση για τον λογιστή", "today": "Τι να κάνω σήμερα;",
    "watchlist": "Δείξε τη λίστα παρακολούθησης", "accuracy": "Πόσο ακριβή είναι τα σήματα;", "rule": "Πώς δουλεύει ο κανόνας;",
    "scenario": "Αν βάλω 100€ και ανέβει 10%;", "fees": "Τι χρεώσεις έχει η πλατφόρμα μου;", "concept": "Τι είναι το RSI;", "schedule": "Πότε είναι η επόμενη σάρωση;",
    "health": "Δουλεύουν όλα κανονικά;", "devices": "Πώς το ανοίγω στο κινητό;", "upgrade": "Πώς βάζω νέα έκδοση;", "report": "Τι έγινε με τα αιτήματά μου;", "send": "Στείλε αίτημα: θέλω μεγαλύτερα γράμματα", "simpler": "Πες το πιο απλά", "spending": "Πόσα ξόδεψα τον τελευταίο μήνα;", "wallets": "Τι έχουν τα πορτοφόλια μου;", "ecosystems": "Ποια δίκτυα μεγαλώνουν;", "funding": "Τι funding έχει το {coin};", "import": "Πώς βάζω τις συναλλαγές μου από αρχείο;", "race": "Ποιος κανόνας πάει καλύτερα;", "truth": "Πόσα σήματα έχασαν;", "supply": "Μπήκαν νέα νομίσματα στην κυκλοφορία;", "forecast": "Θα ανέβει το {coin};", "cost": "Κοστίζει κάτι ο βοηθός;", "intro": "Τι μπορείς να κάνεις;",
}  # fmt: skip
ABOUT_COIN = nlu.COIN_FRIENDLY - {"news", "scenario", "watchlist", "journal"}


@dataclass
class Answer:
    text: str
    links: list[dict[str, str]]
    ask: list[str]
    sources: list[str]
    private: bool
    offer: str | None = None
    remind: bool = False
    request: int | None = None


def _said(ctx: Ctx, intent: str) -> Section:
    return on_phone() and agent_phone.instead(ctx, intent) or SKILLS[intent](ctx)


def run(ctx: Ctx) -> Answer:
    """Run every skill of the plan and join the answers."""
    sections: list[Section] = []
    plan = ctx.plan
    # Coins the scan does not know are looked up live, whatever was asked about them.
    if plan.unknown and any(i in ABOUT_COIN | {"news", "scenario"} for i in plan.intents):
        for word in plan.unknown[:2]:
            sections.append(_outside(ctx, word))
        if not plan.coins:
            keep = [i for i in plan.intents if i in ("news", "limits", "portfolio", "paper", "dca", "weekly", "journal", "statement", "today", "concept", "rule")]
            sections += [_said(ctx, i) for i in keep]
            return _join(sections)
    for intent in plan.intents:
        sections.append(_said(ctx, intent))
    answer = _join(sections)
    if not plan.confident and plan.maybe:
        # Not sure what was meant: offer the other readings first.
        coin = plan.coins[0] if plan.coins else None
        other_ways = [EXAMPLE[k].format(coin=coin or "BTC") for k in plan.maybe if coin or "{coin}" not in EXAMPLE[k]]
        answer.ask = list(dict.fromkeys(other_ways + answer.ask))[:3]
    return answer


def _join(sections: list[Section]) -> Answer:
    links: dict[str, str] = {}
    for s in sections:
        for label, href in agent_phone.links(s.links) if on_phone() else s.links:
            links.setdefault(href, label)
    unique = lambda xs: list(dict.fromkeys(xs))  # noqa: E731
    texts = unique(s.text for s in sections)
    if len(texts) > 1:
        texts = [t.replace("\n\n" + NO_ADVICE, "").replace("\n" + NO_ADVICE, "") if NO_ADVICE in "".join(texts[i + 1 :]) else t for i, t in enumerate(texts)]
    return Answer(
        "\n\n".join(texts), [{"label": v, "href": k} for k, v in links.items()][:4], unique(a for s in sections for a in s.ask)[:3],
        unique(x for s in sections for x in s.sources)[:5], any(s.private for s in sections), next((s.offer for s in sections if s.offer), None),
        any(s.remind for s in sections), next((s.request for s in sections if s.request), None),
    )  # fmt: skip


from app.services import agent_answers, agent_phone  # noqa: E402, F401 - they read the helpers above, and the first adds its topics to SKILLS
