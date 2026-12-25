# ruff: noqa: E501
"""0.31: what an independent review of the new answers found, one test for each kind of mistake."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import PortfolioTransaction, SignalLedgerEntry, User
from app.services import agent_answers, automation, digest, guard, portfolio
from app.services import agent_nlu as nlu
from app.services import agent_skills as skills
from app.services.venues import seed_venues
from tests.test_benchmark import lately as real
from tests.test_digest import headline, scan
from tests.test_guard_030 import NOW, days, opened
from tests.test_phase6 import _user

NAMES = (("BTC", "Bitcoin"), ("ETH", "Ethereum"), ("SOL", "Solana"), ("LINK", "Chainlink"), ("USDT", "Tether"))
COINS = [nlu.Coin(s, n, i) for i, (s, n) in enumerate(NAMES, 1)]


def ask(q: str, *before: str) -> nlu.Plan:
    return nlu.understand(q, list(before), COINS)


class Live:
    binance = None

    def __init__(self, rate: float | None = None) -> None:
        self.rate = rate

    def binance_price(self, _: str) -> float | None:
        return self.rate

    def close(self) -> None:
        pass


def says(db: Session, u: User, q: str, live: Callable[[], Any] = Live) -> str:
    p = ask(q)
    return skills.SKILLS[p.intents[0]](skills.Ctx(db, u, p, "Τζίνι", live, skills.latest_cycle(db))).text


@pytest.fixture
def u(db: Session) -> User:
    seed_venues(db)
    guard.reset()
    return _user(db)


def keep(db: Session, u: User, symbol: str, stop: float, broken: datetime | None = None) -> None:
    o = next(o for o in guard.opened(portfolio.transactions(db, u)) if o.symbol == symbol)
    guard._kept[(u.id, o.coingecko_id)] = guard.Stop(o.coingecko_id, symbol, o.at, o.price_eur, stop, "atr", stop, None, broken, utcnow())  # noqa: SLF001


BELOW = {"btc_trend": {"state": "below", "close": 80.0, "ema_200": 100.0, "gap_pct": -20.0}}


# ---------------------------------------------------------------- nothing bought, everything sold, something unknown


def test_an_unknown_price_is_not_nothing_bought(db: Session, u: User) -> None:
    scan(db, 0, {"ETH": {"price_eur": 50.0}})
    real(db, u, "buy", 10, "1", "50", "zzz", "ZZZ")
    for q in ("ποιο νόμισμά μου πάει καλύτερα;", "ποια ήταν η χειρότερη αγορά μου;", "έχω πολλά νομίσματα;", "πόσο πάνω είμαι σήμερα;"):
        text = says(db, u, q)
        assert "Δεν έχεις γράψει" not in text and "τιμή" in text, q
    real(db, u, "buy", 10, "1", "100", "eth", "ETH")
    text = says(db, u, "ποιο νόμισμά μου πάει χειρότερα;")
    assert "Έχεις μόνο" not in text and "Δεν έχω τιμή για ZZZ" in text


def test_an_unknown_fee_is_not_nothing_bought(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 50.0}})
    real(db, u, "buy", 10, "1", "100", "sol", "SOL")
    v = portfolio.active_venue(db)
    assert v is not None
    v.fee_model, v.flat_fee_pct = "flat", None
    db.commit()
    assert "χρέωση πώλησης" in says(db, u, "ποιο νόμισμά μου πάει καλύτερα;")
    assert "άγνωστο" not in says(db, u, "πόσα έχω χάσει συνολικά;")


def test_everything_sold_is_not_nothing_bought(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 50.0}})
    real(db, u, "buy", 10, "1", "100", "sol", "SOL")
    real(db, u, "sell", 5, "1", "90", "sol", "SOL")
    for q in ("ποιο νόμισμά μου πάει καλύτερα;", "πόσα παίρνω αν τα πουλήσω όλα;", "να πουλήσω;", "ποιο έχω περισσότερο;"):
        assert "έχουν πουληθεί" in says(db, u, q), q


def test_an_old_price_is_not_shown_as_todays(db: Session, u: User) -> None:
    scan(db, 72, {"SOL": {"price_eur": 50.0, "change_24h_pct": 25.0}})
    real(db, u, "buy", 10, "1", "100", "sol", "SOL")
    for q in ("ποιο νόμισμά μου πάει καλύτερα;", "πόσα παίρνω αν τα πουλήσω όλα;", "πόσο πρέπει να ανέβει το SOL για να έρθω στα ίσα;", "πρέπει να πουλήσω το SOL;", "πόσα λεφτά έχω βάλει συνολικά;"):
        text = says(db, u, q)
        assert "παλιά τιμή: SOL (πριν από 3 ημέρες)" in text and "Τώρα είναι" not in text and "Αν πουλούσες τώρα" not in text, q
    assert "+25" not in says(db, u, "πόσο πάνω είμαι σήμερα;")


# ---------------------------------------------------------------- stops and the rule


def test_no_stop_yet_is_not_a_loss_of_zero(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 130.0}})
    real(db, u, "buy", 10, "10", "100", "sol", "SOL")
    guard._tried.update((u.id, o.coingecko_id, o.at) for o in guard.opened(portfolio.transactions(db, u)))  # noqa: SLF001 - looked at, no history
    for q in ("τι κινδύνους έχω τώρα;", "φοβάμαι ότι θα πέσει κι άλλο"):
        text = says(db, u, q)
        assert "Αν χτυπηθούν όλα τα stop" not in text and "Χωρίς stop ακόμα: SOL" in text and "Για SOL δεν έχω αρκετό ιστορικό" in text


def test_stops_that_were_not_read_yet_are_not_missing(db: Session, u: User) -> None:
    """The stops live in memory: for a minute after the app opens nobody has looked."""
    scan(db, 0, {"SOL": {"price_eur": 60.0}})
    real(db, u, "buy", 30, "1", "100", "sol", "SOL")
    for q in ("έσπασε το stop, τι κάνω;", "πού είναι τα stop μου;", "τι κινδύνους έχω τώρα;", "φοβάμαι ότι θα πέσει κι άλλο"):
        assert "λεπτό" in says(db, u, q) and "ακόμα stop" not in says(db, u, q), q
    assert any(t["title"] == "Τα stop σου ελέγχονται τώρα" for t in digest.build(db, u)["top"])
    guard._tried.update((u.id, o.coingecko_id, o.at) for o in guard.opened(portfolio.transactions(db, u)))  # noqa: SLF001
    assert "λεπτό" not in says(db, u, "πού είναι τα stop μου;")
    assert not any("ελέγχονται" in t["title"] for t in digest.build(db, u)["top"])


def test_the_stops_are_read_before_the_morning_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    monkeypatch.setattr(automation.jobs, "run", lambda _db, name, *_a, **_k: ran.append(name))
    automation.tick()
    assert ran.index("guard") < ran.index("daily_report") and ran.count("guard") == 1


def test_a_theft_elsewhere_is_not_put_on_the_coin(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 60.0}, "ETH": {"price_eur": 900.0}})
    headline(db, "SOL validators suspend a penalty", "An attacker stole votes")
    headline(db, "ETH wallet provider hacked for $5M", "", symbols=("ETH",))
    ctx = skills.Ctx(db, u, ask("SOL ή ETH;"), "Τζίνι", Live, skills.latest_cycle(db))
    said = {a.symbol: skills.red_flags(ctx, a)[0] for a in ctx.rows}
    assert "ίσως για άλλο έργο" in said["SOL"][0] and said["ETH"][0].startswith("Είδηση τελευταίων 72 ωρών")


def test_the_rule_holds_nothing_below_the_ema200(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 110.0}}, BELOW)
    real(db, u, "buy", 10, "1", "100", "sol", "SOL")
    keep(db, u, "SOL", 95)
    place, hold = says(db, u, "τι θα έκανες στη θέση μου;"), says(db, u, "πρέπει να πουλήσω το SOL;")
    assert "μένει" not in place and "SOL: έξοδος" in place
    assert "λέει κράτα" not in hold and "βγαίνει από όλα" in hold


def test_a_stop_that_starts_again_never_stands_lower() -> None:
    closes = days([*[100.0] * 40, 101, 102, 80, 81, 82, 103, 104, 104, 104])
    first = guard._leg(opened(8, 100), closes, 95.0, NOW)  # noqa: SLF001
    again = guard.follow(opened(8, 100), closes, 95.0, NOW)
    assert first is not None and again is not None and first.broken_at is not None
    assert again.start == "again" and again.stop_eur >= first.stop_eur


def test_a_coin_that_came_back_is_not_called_under_its_stop(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 150.0}})
    real(db, u, "buy", 10, "1", "100", "sol", "SOL")
    keep(db, u, "SOL", 95, utcnow() - timedelta(days=3))
    said = " ".join(x for t in digest.build(db, u)["top"] for x in t.get("says", [t["title"]]))
    assert "κάτω από το stop του" not in said and "ξαναγύρισε" in said


# ---------------------------------------------------------------- sums


def test_dollars_are_not_euros(db: Session, u: User) -> None:
    scan(db, 0, {"ETH": {"price_eur": 900.0}})
    real(db, u, "buy", 10, "1", "1000", "eth", "ETH")
    q = "αν το ETH πάει στα 1250 δολάρια πόσα κερδίζω;"
    assert "ισοτιμία" in says(db, u, q)
    text = says(db, u, q, lambda: Live(1.25))
    assert "Στα 1.000,00 € θα έπαιρνες" in text and "0,00 € συνολικά" in text
    assert "= 40,00 €" in says(db, u, "πόσο είναι 50 δολάρια σε ευρώ;", lambda: Live(1.25))
    assert "= 80,00 €" in says(db, u, "πόσα ευρώ είναι 100$;", lambda: Live(1.25))


def test_break_even_and_at_price_agree(db: Session, u: User) -> None:
    scan(db, 0, {"ETH": {"price_eur": 900.0}})
    real(db, u, "buy", 10, "100", "1000", "eth", "ETH")
    assert "τιμή 1.000,00 €" in says(db, u, "πόσο πρέπει να ανέβει το ETH για να έρθω στα ίσα;")
    assert "δηλαδή 0,00 €" in says(db, u, "αν το ETH πάει στα 1000 πόσα κερδίζω;")


def test_the_length_of_time_is_not_the_amount(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(db, 0, {"BTC": {"price_eur": 50000.0, "candle_pair": "BTCEUR"}})

    class Flat:
        def __init__(self, *_: Any) -> None: ...

        def eur(self, *_: Any) -> Decimal:
            return Decimal(50000)

    monkeypatch.setattr(agent_answers.benchmark, "Prices", Flat)
    two = says(db, u, "αν βάζω κάθε μήνα στο BTC για 2 χρόνια;")
    six = says(db, u, "αν βάζω 30 ευρώ τον μήνα στο BTC για 6 μήνες;")
    assert "100,00 € τον μήνα στο BTC επί 2 χρόνια" in two and "30,00 € τον μήνα στο BTC επί 6 μήνες" in six
    assert "Δεν βρήκα το FOOX" in says(db, u, "αν βάζω 100 ευρώ τον μήνα στο FOOX για 2 χρόνια;")


def test_the_right_words_for_the_figure(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 110.0}, "ETH": {"price_eur": 130.0}})
    real(db, u, "buy", 40, "10", "100", "sol", "SOL")
    real(db, u, "buy", 40, "0.1", "100", "eth", "ETH")
    assert "το μικρότερο κέρδος είναι στο ETH" in says(db, u, "ποιο νόμισμά μου πάει χειρότερα;")
    assert "τόσο μικρό" not in says(db, u, "έχω 20000 ευρώ τι να κάνω;")
    assert "τόσο μικρό" in says(db, u, "με 50 ευρώ τι μπορώ να κάνω;")


def test_what_brought_the_result(db: Session, u: User, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(db, 0, {"SOL": {"price_eur": 50.0}, "ETH": {"price_eur": 1200.0}})
    real(db, u, "buy", 10, "1", "100", "sol", "SOL")
    real(db, u, "buy", 10, "0.1", "1000", "eth", "ETH")
    monkeypatch.setattr(agent_answers.benchmark, "portfolio_comparison", lambda *_, **__: {"known": True, "mine": {"return_pct": 5.0}, "simple": {"return_pct": 50.0}})
    text = agent_answers.why_mine(skills.Ctx(db, u, ask("και γιατί;"), "Τζίνι", Live, skills.latest_cycle(db))).text
    assert "SOL (-50,00 €)" in text and "ETH (" not in text and "οι δικές σου επιλογές" in text


def test_held_coins_and_periods(db: Session, u: User) -> None:
    scan(db, 0, {"USDT": {"price_eur": 0.85}, "SOL": {"price_eur": 100.0}})
    real(db, u, "buy", 30, "1000", "0.9", "usdt", "USDT")
    assert "δεν το έχεις" not in says(db, u, "πόσο καιρό έχω το USDT;")
    real(db, u, "buy", 400, "1", "90", "sol", "SOL")
    assert says(db, u, "πόσες αγορές έκανα σήμερα;").startswith("Σήμερα δεν")
    assert says(db, u, "πόσες αγορές έκανα την περσινή χρονιά;").startswith("Πέρυσι")
    assert says(db, u, "πόσες αγορές έκανα τον προηγούμενο μήνα;").startswith("Τον προηγούμενο μήνα")


def test_signals_since_yesterday_start_at_midnight(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 100.0}})
    c, at = skills.latest_cycle(db), utcnow() - timedelta(hours=49)
    assert c is not None
    db.add(SignalLedgerEntry(cycle_id=c.id, created_at=at, symbol="SOL", coingecko_id="sol", status="x", price_eur_at_publication=100.0, price_retrieved_at=at,
                             technical_score=70, invalidation=90.0, thesis={}, engine_version="t"))
    db.commit()
    assert "Δεν βγήκε κανένα σήμα από χθες" in says(db, u, "ποια σήματα έβγαλες χθες;")


def test_another_platform_is_not_answered_with_mine(db: Session, u: User) -> None:
    assert "Kraken" in says(db, u, "ποια νομίσματα έχει η kraken;")
    text = says(db, u, "είναι ασφαλές το binance;")
    assert "Binance, που δεν είναι η ενεργή" in text and "Revolut" not in text
    for q, name, fee in (("τι χρεώνει το crypto.com;", "Crypto.com Exchange", "0,50%"), ("τι χρεώσεις έχει η εφαρμογή crypto.com;", "Crypto.com App", "0,80%"),
                         ("τι χρεώσεις έχει η binance;", "Binance", "0,10%"), ("τι χρεώσεις έχει η πλατφόρμα μου;", "Revolut X", "0,09%")):
        text = says(db, u, q)
        assert text.startswith(f"{name}:") and fee in text and "δημόσια σελίδα" in text, (q, text)
    assert "Crypto.com Exchange" in says(db, u, "ποια νομίσματα έχει το crypto.com;")


# ---------------------------------------------------------------- which question it was


@pytest.mark.parametrize(("q", "intent", "about"), [
    ("βαρέθηκα", "tell", "bored"), ("δεν βοηθάς", "tell", "sorry"), ("δεν με καταλαβαίνεις", "tell", "sorry"), ("κάνε σάρωση", "tell", "scan"), ("ξεκίνα σάρωση", "tell", "scan"),
    ("πόσα λεφτά έχω βάλει μέχρι σήμερα;", "own", "put"), ("με 50 ευρώ τι να κάνω;", "tell", "amount"), ("μπορεί το SOL να πάει στο μηδέν;", "forecast", None), ("πόσο πρέπει να ανέβει το SOL για να πάω στο μηδέν;", "own", "even"),
    ("έχασα τον κωδικό μου, τι κάνω;", "tell", "lost_password"), ("να κλείσω το πρόγραμμα;", "health", None), ("να κρατάω ημερολόγιο;", "journal", None), ("να κρατήσω μετρητά;", "tell", "cash"),
    ("είμαι μέσα στα όριά μου, τι μπορώ να αγοράσω;", "limits", None), ("να το κρατήσω;", "own", "keep"), ("να κλείσω τη θέση;", "own", "keep"), ("πουλάω ή κρατάω;", "own", "keep"),
    ("αν πουλήσω τώρα πόσο φόρο πληρώνω;", "tell", "tax"), ("πόσα κερδίζω τον μήνα;", "portfolio", None), ("ποιο είναι το καλύτερο νόμισμα να έχω;", "candidates", None),
    ("πώς ξεκινάω το backtest;", "tell", "where:/backtesting"), ("πόσα έβαλα χθες;", "own", "put"), ("πόσα έβαλα τον Νοέμβριο;", "own", "put"), ("πόσα έβαλα στην άκρη αυτόν τον μήνα;", "own", "saved"), ("πόσα λεφτά έβαλα αυτόν τον μήνα;", "own", "put"), ("να κλείσω το προγραμμα;", "health", None), ("πώς αρχίζω paper trading;", "paper", None), ("ποιο νόμισμα έχει πληθωρισμό;", "supply", None),
])  # fmt: skip
def test_which_question(q: str, intent: str, about: str | None) -> None:
    p = ask(q)
    assert p.intents[0] == intent and (about is None or p.about == about)


def test_what_to_do_is_part_of_the_answer() -> None:
    assert ask("έχασα τον κωδικό μου, τι κάνω;").intents == ["tell"]


def test_half_is_not_all() -> None:
    assert ask("πόσα θα πάρω αν πουλήσω τα μισά;").about != "sell_all"


def test_what_went_in_during_a_stretch(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 100.0}})
    assert "Σήμερα δεν" not in says(db, u, "πόσα λεφτά έχω βάλει σήμερα;")  # nothing was ever bought: that is the answer
    real(db, u, "buy", 400, "1", "90", "sol", "SOL")
    assert says(db, u, "πόσα λεφτά έχω βάλει σήμερα;").startswith("Σήμερα δεν έβαλες νέα χρήματα")
    assert says(db, u, "πόσα έβαλα χθες;").startswith("Χθες δεν")
    today = utcnow().astimezone(agent_answers.ATHENS).replace(hour=0, minute=0, second=1)  # a moment that is always today
    db.add(PortfolioTransaction(user_id=u.id, kind="buy", symbol="SOL", coingecko_id="sol", executed_at=today.astimezone(UTC), data={"quantity": "2", "price_eur": "50", "fee_eur": "0"}))
    db.commit()
    text = says(db, u, "πόσα έβαλα σήμερα;")
    assert text.startswith("Σήμερα έβαλες 100,00 €, σε 1 αγορά (SOL)")
    assert "Έχεις βάλει συνολικά 190,00 €" in says(db, u, "πόσα λεφτά έχω βάλει μέχρι σήμερα;")


def test_a_coin_bought_after_the_stop_did_not_fall_from_it(db: Session, u: User) -> None:
    scan(db, 0, {"SOL": {"price_eur": 60.0}})
    real(db, u, "buy", 30, "1", "100", "sol", "SOL")
    real(db, u, "buy", 5, "9", "65", "sol", "SOL")
    txs = portfolio.transactions(db, u)
    broke = txs[-1].executed_at - timedelta(days=5)  # between the two
    assert agent_answers._kept_since(txs, "SOL", broke) == 1  # noqa: SLF001
    keep(db, u, "SOL", 90, broke)
    text = agent_answers.why_mine(skills.Ctx(db, u, ask("και γιατί;"), "Τζίνι", Live, skills.latest_cycle(db))).text
    assert "κάτω περίπου 30,00 €" in text
    assert "Κανένα stop δεν στέκει πια" in says(db, u, "τι κινδύνους έχω τώρα;")


@pytest.mark.parametrize(("q", "before", "intent"), [
    ("γιατί πέφτει η αγορά;", "τι είναι το stop loss;", "why"), ("γιατί δεν βγαίνουν σήματα;", "ποια είναι τα όριά μου;", "btc_trend"), ("γιατί πέφτει η αγορά;", "πόσα έχω χάσει συνολικά;", "why"),
    ("και γιατί;", "πόσα έχω χάσει συνολικά;", "own"), ("τι φταίει;", "πώς πάει το χαρτοφυλάκιό μου;", "own"), ("γιατί;", "ποια είναι τα όριά μου;", "limits"), ("και σε δολάρια;", "πώς πάει το χαρτοφυλάκιό μου;", "portfolio"),
])  # fmt: skip
def test_a_full_question_is_not_swallowed_by_the_one_before(q: str, before: str, intent: str) -> None:
    assert ask(q, before).intents[0] == intent
