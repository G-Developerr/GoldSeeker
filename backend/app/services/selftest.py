# ruff: noqa: E501  (Greek messages)
"""«Δοκίμασέ τα όλα»: the app tries itself, now, and says in plain words what works and what does not.

System Health reads what already happened; this does it again on the spot: the database, the encryption, the money
rules against known results, the assistant, the owner's own records, the computer's clock, and one small free
request to every source. Nothing is stored, nothing is sent about the owner, and no message goes out.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import get_cipher
from app.core.db import utcnow
from app.models import AppSetting, Notification, User
from app.providers.base import HttpProvider, ProviderError
from app.providers.binance import Binance
from app.providers.coingecko import CoinGecko
from app.providers.defillama import DefiLlama
from app.providers.futures import BinanceFutures, KrakenFutures, closed_here
from app.providers.github import GitHub
from app.providers.listings import CryptoCom, Kraken, RevolutXMarket
from app.providers.registry import record_status
from app.providers.rss import FEEDS, RssFeed
from app.schemas.finance import ExpenseItem, FinancialProfile, IncomeItem, Objectives
from app.services import channels, health, improvements
from app.services import portfolio as port
from app.services.finance_engine import compute_summary, position_size_for_stop

log = logging.getLogger("goldseeker.selftest")

CLOCK_MAX = 20.0  # seconds; a 2FA code lives for 30
PRICE_GAP_MAX = 0.03  # two sources that differ more than this are not both right
one_at_a_time = threading.Lock()


class Broken(Exception):
    """A check that failed, said in Greek."""


class AlreadyRunning(Exception):
    """A test is running."""


@dataclass(frozen=True)
class Result:
    key: str
    title: str
    status: str  # ok | warning | critical | unknown, as in System Health
    detail: str
    ms: int | None = None
    link: str | None = None


# ---------------------------------------------------------------- inside the app

def _database(db: Session, _: User) -> str:
    key, value = f"selftest:{secrets.token_hex(8)}", secrets.token_hex(16)
    try:
        db.add(AppSetting(key=key, value=value))
        db.flush()
        db.expire_all()
        if db.scalar(select(AppSetting.value).where(AppSetting.key == key)) != value:
            raise Broken("Η βάση δεν γύρισε ό,τι γράφτηκε")
    finally:
        db.rollback()
    return "Γράφει και διαβάζει σωστά."


def _encryption(db: Session, _: User) -> str:
    text = "Δοκιμή " + secrets.token_hex(8)
    locked = get_cipher().encrypt(text)
    if text in locked or get_cipher().decrypt(locked) != text:
        raise Broken("Η κρυπτογράφηση δεν γύρισε το ίδιο κείμενο")
    old = db.scalar(select(Notification).order_by(Notification.id).limit(1))
    if old is not None:
        _ = old.title  # what was locked earlier still opens with today's key
    return "Κλειδώνει και ξεκλειδώνει σωστά, και τα παλιά στοιχεία ανοίγουν."


def _money_rules(_: Session, __: User) -> str:
    """The same made-up household as in the tests, with results worked out by hand."""
    def home(savings: str) -> FinancialProfile:
        return FinancialProfile(
            income=[IncomeItem(label="Δοκιμή", monthly_amount=Decimal(2000))], expenses=[ExpenseItem(label="Δοκιμή", monthly_amount=Decimal(750))],
            emergency_savings=Decimal(savings), objectives=Objectives(),
        )  # fmt: skip

    ready, not_ready = compute_summary(home("2250")), compute_summary(home("1000"))
    size = position_size_for_stop(Decimal(4), entry=Decimal(100), stop=Decimal(95), round_trip_fee_pct=Decimal("0.2"))
    if (ready.crypto_monthly_cap, ready.max_monthly_loss, not_ready.crypto_monthly_cap, not_ready.real_money_allowed, size) != (
        Decimal(375), Decimal("37.50"), Decimal(0), False, Decimal("76.92"),
    ):  # fmt: skip
        raise Broken("Τα όρια προστασίας δεν βγαίνουν σωστά. Μην αγοράσεις με βάση την εφαρμογή μέχρι να διορθωθεί.")
    return "Όρια προστασίας και μέγεθος αγοράς βγαίνουν όπως πρέπει."


def _records(db: Session, user: User) -> str:
    n = len(port.transactions(db, user))
    port.summary(db, user)
    return f"Χαρτοφυλάκιο και κέρδη υπολογίζονται ({n} {'κίνηση' if n == 1 else 'κινήσεις'})." if n else "Χωρίς κινήσεις ακόμα. Ο υπολογισμός δουλεύει."


def _assistant(db: Session, user: User) -> str:
    from app.services import agent, agent_nlu
    from app.services import agent_skills as skills

    cycle = skills.latest_cycle(db)
    known = skills.known_coins(db, cycle)
    for question, intent in (("Τι είναι το stop loss;", "concept"), ("Πόσα μπορώ να βάλω;", "limits")):
        plan = agent_nlu.understand(question, [], known)
        ctx = skills.Ctx(db, user, plan, agent.get_name(db), skills.default_live, cycle)
        try:
            text = skills.run(ctx).text
        finally:
            ctx.close()
        if intent not in plan.intents or len(text) < 40:
            raise Broken(f"Δεν απάντησε σωστά στο «{question}»")
    return "Καταλαβαίνει και απαντά."


def _pages(_: Session, __: User) -> str:
    root = get_settings().frontend_dir
    if not root:
        return "Οι οθόνες έρχονται από άλλον διακομιστή."
    missing = [p for p in ("index.html", "agent.html", "portfolio.html", "health.html", "login.html", "sw.js") if not (Path(root) / p).is_file()]
    if missing:
        raise Broken(f"Λείπουν αρχεία του προγράμματος: {', '.join(missing)}. Εγκατάστησέ το ξανά, τα δεδομένα σου μένουν.")
    return "Όλα τα αρχεία του προγράμματος είναι στη θέση τους."


INSIDE: tuple[tuple[str, str, Callable[[Session, User], str], str], ...] = (
    ("database", "Βάση δεδομένων", _database, "/health"),
    ("encryption", "Κρυπτογράφηση", _encryption, "/security"),
    ("rules", "Όρια προστασίας", _money_rules, "/risk"),
    ("records", "Οι κινήσεις σου", _records, "/portfolio"),
    ("assistant", "Βοηθός", _assistant, "/agent"),
    ("pages", "Οθόνες", _pages, "/health"),
)


def _inside(db: Session, user: User) -> list[Result]:
    out = []
    for key, title, check, link in INSIDE:
        started = time.monotonic()
        try:
            out.append(Result(key, title, "ok", check(db, user), int((time.monotonic() - started) * 1000), link))
        except (Broken, port.PortfolioError) as e:
            db.rollback()
            out.append(Result(key, title, "critical", str(e)[:300], link=link))
        except Exception as e:  # noqa: BLE001 - finding what is broken is the point
            log.error("Self-test %s failed: %s", key, type(e).__name__)  # no message: it could hold an amount
            row = improvements.crashed(db, f"Δοκιμή: {title}", e, user=user)
            tail = " Έγραψα τι πρέπει να διορθωθεί στα Αιτήματα βελτίωσης." if row else ""
            out.append(Result(key, title, "critical", f"Δεν δουλεύει.{tail}", link="/improvements" if row else link))
    return out


# ---------------------------------------------------------------- outside: one small request to each source

@dataclass(frozen=True)
class Source:
    key: str
    title: str
    use: str
    make: Callable[..., HttpProvider]
    path: str
    params: dict[str, Any] | None = None


SOURCES: tuple[Source, ...] = (
    Source("binance", "Binance", "τιμές και γραφήματα", Binance, "/api/v3/ticker/price", {"symbol": "BTCUSDT"}),
    Source("binance_time", "", "", Binance, "/api/v3/time"),
    Source("coingecko", "CoinGecko", "αγορά και κεφαλαιοποίηση", lambda **k: CoinGecko(api_key=get_settings().coingecko_api_key or None, **k), "/simple/price", {"ids": "bitcoin", "vs_currencies": "usd"}),
    Source("kraken", "Kraken", "πού κυκλοφορεί ένα νόμισμα", Kraken, "/0/public/Time"),
    Source("cryptocom", "Crypto.com", "πού κυκλοφορεί ένα νόμισμα", CryptoCom, "/exchange/v1/public/get-tickers", {"instrument_name": "BTC_USD"}),
    Source("revolut_x", "Revolut X", "πού κυκλοφορεί ένα νόμισμα", RevolutXMarket, "/api/1.0/public/tickers", {"symbols": "BTC-USD"}),
    Source("defillama", "DefiLlama", "θεμελιώδη", DefiLlama, "/v2/chains"),
    Source("github", "GitHub", "δραστηριότητα κώδικα", GitHub, "/rate_limit"),
    Source("kraken_futures", "Kraken Futures", "funding και ανοιχτές θέσεις", KrakenFutures, "/derivatives/api/v3/tickers"),
    Source("binance_futures", "Binance Futures", "funding", BinanceFutures, "/fapi/v1/time"),
    *(Source(f"news_{f.key}", f.label, "ειδήσεις", lambda f=f, **k: RssFeed(f, **k), f.path) for f in FEEDS),
)


def _ask(s: Source, transport: httpx.BaseTransport | None, note: Callable[..., None]) -> tuple[Any, int | None, float]:
    """The answer (None when there was none), how long it took and when it came."""
    p = s.make(transport=transport, on_status=note if s.title else None)
    p.max_retries, p.heeds_outages = 1, False  # asked now, whatever happened a moment ago
    started = time.monotonic()
    try:
        data = p.get_bytes(s.path).data if s.key.startswith("news_") else p.get_json(s.path, s.params).data
        return data, int((time.monotonic() - started) * 1000), time.time()
    except ProviderError:
        return None, None, time.time()
    finally:
        p.close()


def _number(data: Any, *path: str) -> float | None:
    try:
        for k in path:
            data = data[k]
        return float(data)
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def _outside(transport: httpx.BaseTransport | None) -> tuple[list[Result], list[Result]]:
    from app.providers.base import in_a_hurry

    calls: list[tuple] = []

    def ask(s: Source) -> tuple[Any, int | None, float]:
        with in_a_hurry():
            return _ask(s, transport, lambda *a: calls.append(a))

    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        got = dict(zip((s.key for s in SOURCES), pool.map(ask, SOURCES), strict=True))
    for call in calls:  # written one by one, not by twelve threads at once
        try:
            record_status(*call)
        except Exception:  # noqa: BLE001 - as in HttpProvider: bookkeeping never breaks the answer
            log.warning("Could not record the status of %s", call[0])
    shown = [s for s in SOURCES if s.title]
    closed = {key for key, ok, error, _ in calls if not ok and closed_here(key, error)}
    sources = [
        Result(s.key, s.title, "ok", f"Απαντά ({s.use}).", got[s.key][1], "/data-sources") if got[s.key][0] is not None
        else Result(s.key, s.title, "ok", f"Δεν δίνει στοιχεία σε αυτή τη χώρα ({s.use}). Αρκεί το Kraken.", link="/data-sources") if s.key in closed
        else Result(s.key, s.title, "warning", f"Δεν απαντά τώρα ({s.use}). Η εφαρμογή δείχνει τα τελευταία στοιχεία που έχει.", link="/data-sources")
        for s in shown
    ]  # fmt: skip
    if all(r.status != "ok" for r in sources):
        return [], [Result("internet", "Internet", "critical", "Καμία πηγή δεν απαντά: ο υπολογιστής δεν έχει internet, ή κάποιο πρόγραμμα ασφαλείας κόβει το GoldSeeker. Τα στοιχεία σου ανοίγουν κανονικά, αλλά οι τιμές δεν ανανεώνονται.")]

    extra = []
    server, came = _number(got["binance_time"][0], "serverTime"), got["binance_time"][2]
    if server is None:
        extra.append(Result("clock", "Ρολόι υπολογιστή", "unknown", "Δεν μπόρεσα να το συγκρίνω τώρα."))
    elif abs(gap := came - server / 1000) > CLOCK_MAX:
        way = "μπροστά" if gap > 0 else "πίσω"
        extra.append(Result("clock", "Ρολόι υπολογιστή", "warning", f"Πάει {_long(abs(gap))} {way}. Οι κωδικοί 2FA μπορεί να μη γίνονται δεκτοί: βάλε αυτόματη ώρα στις ρυθμίσεις του υπολογιστή.", link="/security"))
    else:
        extra.append(Result("clock", "Ρολόι υπολογιστή", "ok", "Σωστή ώρα. Οι κωδικοί 2FA θα δουλεύουν."))
    a, b = _number(got["binance"][0], "price"), _number(got["coingecko"][0], "bitcoin", "usd")
    if a and b:
        gap = abs(a - b) / b
        pct = f"{gap * 100:.1f}%".replace(".", ",")
        extra.append(
            Result("prices", "Τιμές από δύο πηγές", "ok", f"Συμφωνούν για το Bitcoin (διαφορά {pct}).") if gap <= PRICE_GAP_MAX
            else Result("prices", "Τιμές από δύο πηγές", "warning", f"Διαφέρουν {pct} στο Bitcoin. Έλεγξε την τιμή και στην πλατφόρμα σου πριν αποφασίσεις.", link="/data-sources")
        )  # fmt: skip
    return sources, extra


def _long(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} δευτερόλεπτα"
    if seconds < 5400:
        return f"{seconds / 60:.0f} λεπτά"
    return f"{seconds / 3600:.0f} ώρες" if seconds < 172800 else f"{seconds / 86400:.0f} ημέρες"


# ---------------------------------------------------------------- all together

def _messages(db: Session) -> Result:
    st = channels.public_state(db)
    on = [label for key, label in (("push", "οθόνη κινητού"), ("telegram", "Telegram"), ("email", "email")) if st[key]["configured"]]
    if not on:
        return Result("messages", "Μηνύματα στο κινητό", "unknown", "Δεν έχεις συνδέσει κάτι. Οι ειδοποιήσεις μένουν μέσα στην εφαρμογή.", link="/notifications")
    return Result("messages", "Μηνύματα στο κινητό", "ok", f"Έτοιμα: {', '.join(on)}. Για να δεις ότι φτάνουν, πάτα «Στείλε δοκιμαστικό» στις Ειδοποιήσεις.", link="/notifications")


def run(db: Session, user: User, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    if not one_at_a_time.acquire(blocking=False):
        raise AlreadyRunning
    try:
        started = time.monotonic()
        inside = _inside(db, user)
        db.rollback()  # no transaction stays open while the sources are asked
        sources, extra = _outside(transport)
        kept = [Result(c["key"], c["title"], c["status"], c["detail"], link=c["link"]) for c in health.check_backups(db, utcnow())]
        groups = [("Μέσα στην εφαρμογή", inside), ("Για να μη χαθεί τίποτα", [*kept, _messages(db)]), ("Internet και πηγές", extra + sources)]
        every = [r for _, rows in groups for r in rows]
        return {
            "status": max((r.status for r in every if r.status != "unknown"), key=lambda s: health.ORDER[s], default="unknown"),
            "at": datetime.now(UTC),
            "seconds": round(time.monotonic() - started, 1),
            "ok": sum(r.status == "ok" for r in every),
            "total": sum(r.status != "unknown" for r in every),
            "groups": [{"title": t, "items": [r.__dict__ for r in rows]} for t, rows in groups],
        }
    finally:
        one_at_a_time.release()
