# ruff: noqa: E501
"""0.31: everyday questions that used to get another question's answer, and what the answers say."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import SignalLedgerEntry, User
from app.services import agent, agent_answers, agent_pages, guard, listings, paper, portfolio
from app.services import agent_nlu as nlu
from app.services import agent_skills as skills
from app.services.venues import seed_venues
from tests.test_benchmark import lately as real
from tests.test_digest import scan
from tests.test_phase6 import FakePrices, _user

COINS = [nlu.Coin(s, n, i) for i, (s, n) in enumerate((("BTC", "Bitcoin"), ("ETH", "Ethereum"), ("SOL", "Solana"), ("LINK", "Chainlink"), ("PEPE", "Pepe"), ("ALGO", "Algorand"), ("ZEC", "Zcash")), 1)]


def ask(q: str, *before: str) -> nlu.Plan:
    return nlu.understand(q, list(before), COINS)


@pytest.mark.parametrize(("q", "about"), [
    ("ποιο νόμισμά μου πάει χειρότερα;", "worst"), ("poio nomisma mou paei kalytera", "best"), ("ποιο με έχει κερδίσει πιο πολύ;", "best"), ("πού χάνω πιο πολύ;", "worst"),
    ("ποια ήταν η χειρότερη αγορά μου;", "worst_buy"), ("πόσο πρέπει να ανέβει το SOL για να πάω στο μηδέν;", "even"), ("αν το SOL πάει στα 100 πόσα κερδίζω;", "at"),
    ("πόσο θα έχανα αν το BTC πάει στις 30000;", "at"), ("έχω πολλά νομίσματα;", "mix"), ("μοιάζουν μεταξύ τους τα νομίσματά μου;", "mix"), ("πότε αγόρασα BTC;", "since"), ("πόσο καιρό έχω το ETH;", "since"),
    ("πόσα πλήρωσα σε χρεώσεις μέχρι τώρα;", "fees"), ("πόσα λεφτά έχω βάλει συνολικά σε κρυπτό;", "put"), ("πρέπει να πουλήσω το SOL;", "keep"), ("έσπασε το stop στο ETH, τι κάνω;", "keep"), ("να πουλήσω τα μισά;", "keep"),
    ("χάνω πολλά λεφτά, τι να κάνω;", "keep"), ("ποια ήταν η τελευταία μου αγορά;", "last"), ("δείξε μου τις τελευταίες κινήσεις μου", "last"), ("πόσο πάνω είμαι σήμερα;", "day"), ("ποιο έχω περισσότερο;", "mix"),
    ("πόσα παίρνω αν τα πουλήσω όλα;", "sell_all"), ("πόσες αγορές έκανα φέτος;", "count"), ("πόσα έβαλα στο ETH;", "put"), ("πόσες μέρες μένουν στο paper;", "practice"), ("πότε θα μπορώ να αγοράσω με αληθινά λεφτά;", "practice"), ("πάει καλά ο πιλότος;", "pilot"), ("άνοιξε τον αυτόματο πιλότο", "pilot"),
    ("σύγκρινε το χαρτοφυλάκιό μου με το bitcoin", "versus"), ("αν είχα πάρει μόνο bitcoin πόσα θα είχα;", "versus"),
])  # fmt: skip
def test_what_the_owner_has(q: str, about: str) -> None:
    p = ask(q)
    assert (p.intents, p.about) == (["own"], about)


@pytest.mark.parametrize(("q", "about"), [
    ("ποιος σε έφτιαξε;", "maker"), ("είσαι τεχνητή νοημοσύνη;", "ai"), ("άλλαξε το όνομά σου σε Μαξ", "rename"), ("είσαι άχρηστος", "sorry"), ("καλά χριστούγεννα!", "wishes"), ("καλημέρα, τι νέα;", "brief"),
    ("μου έστειλε κάποιος μήνυμα ότι κέρδισα 1 btc, είναι απάτη;", "scam"), ("είδα στο tiktok ένα νόμισμα που θα κάνει x100", "hype"), ("πού να κρατάω τα κρυπτο μου;", "custody"),
    ("μπορεί κάποιος να μπει στον λογαριασμό μου;", "account"), ("είναι ασφαλές το revolut x;", "venue"), ("ποια νομίσματα έχει το revolut x;", "venue_list"), ("έχει το revolut x το pepe;", "venue_has"),
    ("πώς θα βγάλω 200 ευρώ τον μήνα;", "income"), ("με 50 ευρώ τι μπορώ να κάνω;", "amount"), ("βαρέθηκα, δεν βγαίνει τίποτα", "bored"), ("φοβάμαι ότι θα πέσει κι άλλο", "fear"), ("σκάναρε τώρα", "scan"),
    ("βγάλε το ETH από τη λίστα", "unlist"), ("δεν μου ήρθε ειδοποίηση", "silent"), ("έκανες backup;", "backup"), ("πότε είναι το επόμενο halving;", "halving"), ("τι καινούριο έχει η έκδοση;", "new_here"),
    ("τι είναι το GoldSeeker;", "what_is"), ("πόσο ρευστό να κρατάω;", "cash"), ("έχασα το κλειδί του backup", "lost_key"), ("μου χάλασε το 2fa", "lost_2fa"), ("αν χαλάσει ο υπολογιστής τι γίνεται;", "broken_pc"),
    ("πώς προσθέτω αγορά;", "add"), ("πώς σβήνω μια αγορά;", "delete"), ("πώς πουλάω;", "how_trade"), ("είναι νόμιμο;", "legal"), ("thelo na kerdisw grigora", "fast"), ("βάλε stop στο SOL στα 50", "set_stop"),
    ("πότε αλλάζει το stop;", "stop_moves"), ("αξίζει το ethereum για 5 χρόνια;", "long"), ("από πού να ξεκινήσω;", "start"), ("πόσο πρέπει να περιμένω;", "wait"), ("τι είπε η fed;", "macro"), ("πόσο είναι 1 ευρώ σε δολάρια;", "fx"),
    ("πού βλέπω τα γραφήματα;", "where:/market"), ("πού αλλάζω πλατφόρμα;", "where:/venues"), ("πήγαινέ με στα πορτοφόλια", "where:/wallets"),
    ("τι κινδύνους έχω τώρα;", "exposed"), ("τι θα έκανες στη θέση μου;", "my_place"), ("ποιο είναι το ελάχιστο ποσό;", "minimum"), ("αύξησε το όριο", "raise_limit"), ("γιατί μου έστειλες ειδοποίηση;", "notes"),
    ("κλείσε τις ειδοποιήσεις", "mute"), ("άλλαξε το θέμα σε άσπρο", "theme"), ("τι ώρα κλείνει η αγορά;", "hours"), ("αντίο", "bye"), ("γιατί το sol είναι πιο ακριβό από το link;", "unit_price"),
    ("layer 2 που ανεβαίνουν", "group:layer-2"), ("ποιο ai νόμισμα είναι το καλύτερο;", "group:artificial-intelligence"), ("ποια νομίσματα της solana είναι καλά;", "group:solana-ecosystem"),
])  # fmt: skip
def test_plain_questions(q: str, about: str) -> None:
    p = ask(q)
    assert (p.intents, p.about) == (["tell"], about)


@pytest.mark.parametrize(("q", "topic"), [
    ("γιατί απορρίφθηκε το ZEC;", "verdict"), ("τι λείπει στο SOL για να γίνει ευκαιρία;", "verdict"), ("γιατί το σκορ του ALGO είναι 80;", "verdict"), ("αξίζει να αγοράσω κι άλλο LINK να ρίξω τον μέσο όρο;", "check"),
    ("ποια νομίσματα έπεσαν πάνω από 10% σήμερα;", "screen"), ("ποια σήματα έβγαλες αυτή την εβδομάδα;", "truth"), ("αν βάλω 100 ευρώ τον μήνα στο btc για 2 χρόνια;", "scenario"),
    ("θέλω να βάλω όλο μου τον μισθό στο solana", "borrowed"), ("τι είναι το seed phrase;", "concept"), ("τι θα πει αναμονή επιβεβαίωσης;", "concept"), ("ποια νομίσματα έχουν hack;", "news"),
    # and what must stay as it was
    ("πόσα κέρδισα φέτος;", "own"), ("πού είναι τα stop μου;", "guard"), ("πού να βάλω stop στο AVAX;", "levels"), ("πόσο συχνά ελέγχεις τα νομίσματά μου;", "schedule"), ("τι διαφορά έχουν τα layer 1 και layer 2;", "concept"),
    ("γιατί έπεσε το BTC;", "why"), ("ποια νομίσματα κρατάω", "portfolio"), ("τι μετράει το τεχνικό σκορ;", "concept"), ("φόβος ή απληστία επικρατεί;", "market"), ("πώς βάζω τη νέα έκδοση;", "upgrade"),
])  # fmt: skip
def test_the_right_topic(q: str, topic: str) -> None:
    assert ask(q).intents == [topic]


def test_follow_ups_about_what_the_owner_has() -> None:
    p = ask("σύγκρινε το χαρτοφυλάκιό μου με το bitcoin", "πόσο καιρό έχω το SOL;", "πόσο πρέπει να ανέβει για να έρθω στα ίσα;")
    assert (p.intents, p.about) == (["own"], "versus")  # not SOL against Bitcoin
    p = ask("και το ETH;", "πότε αγόρασα BTC;")
    assert (p.intents, p.about, p.coins) == (["own"], "since", ["ETH"])
    p = ask("πόσο πρέπει να ανέβει για να έρθω στα ίσα;", "πόσο καιρό έχω το SOL;")
    assert (p.intents, p.about, p.coins) == (["own"], "even", ["SOL"])
    assert ask("χάνω πολλά λεφτά, τι να κάνω;", "πόσο έχει το ALGO;").coins == []  # not about the last coin
    p = ask("να το πουλήσω;", "πόσο κάνει το BTC;", "και το ETH;", "το αγόρασα πότε;")
    assert (p.about, p.coins) == ("keep", ["ETH"])
    assert ask("και γιατί;", "πόσα έχω χάσει συνολικά;").about == "why"
    assert ask("γιατί μου έστειλες ειδοποίηση;", "πόσα έχω χάσει συνολικά;").about == "notes"
    p = ask("και γιατί μετράει;", "τι είναι market cap;")
    assert p.intents == ["concept"] and any(t.folded == "cap" for t in p.tokens)
    assert ask("και γιατί;", "πώς πάει η αγορά;").intents != ["own"]
    p = ask("και σε δολάρια;", "πόσο έχει το ETH;")
    assert (p.intents, p.coins) == (["price"], ["ETH"])


# ---------------------------------------------------------------- what the answers say


def _ctx(db: Session, u: User, q: str) -> skills.Ctx:
    from app.models import ResearchCycle

    return skills.Ctx(db, u, ask(q), "Τζίνι", lambda: pytest.fail("asked the network"), db.query(ResearchCycle).order_by(ResearchCycle.id.desc()).first())


def _says(db: Session, u: User, q: str) -> str:
    ctx = _ctx(db, u, q)
    return skills.SKILLS[ctx.plan.intents[0]](ctx).text


def _owner(db: Session) -> User:
    seed_venues(db)
    u = _user(db)
    scan(db, 0, {"SOL": {"price_eur": 50.0}, "ETH": {"price_eur": 1200.0}})
    real(db, u, "buy", 20, "1", "100", "sol", "SOL")
    real(db, u, "buy", 10, "0.1", "1000", "eth", "ETH")
    return u


def test_the_best_and_the_worst_of_the_owners_coins(db: Session) -> None:
    u = _owner(db)
    best, worst = _says(db, u, "ποιο νόμισμά μου πάει καλύτερα;"), _says(db, u, "ποιο νόμισμά μου πάει χειρότερα;")
    assert best.startswith("Πιο ψηλά πάει το ETH") and worst.startswith("Πιο χαμηλά πάει το SOL")
    assert "SOL, " in _says(db, u, "ποια ήταν η χειρότερη αγορά μου;").splitlines()[1]


def test_break_even_covers_the_cost_and_the_fee(db: Session) -> None:
    u = _owner(db)
    h = next(h for h in portfolio.summary(db, u, record_snapshot=False)["holdings"] if h["symbol"] == "SOL")
    even = Decimal(str(h["break_even_eur"]))
    assert even >= 100 and h["to_even_pct"] == pytest.approx(float(even) * 2 - 100, abs=0.1)
    assert guard.net_of(Decimal(1), float(even), portfolio.active_venue(db)) is not None
    assert "θέλει +" in _says(db, u, "πόσο πρέπει να ανέβει το SOL για να έρθω στα ίσα;")


def test_break_even_with_a_least_fee(db: Session) -> None:
    v = portfolio.active_venue(db)
    if v is None:
        seed_venues(db)
        v = portfolio.active_venue(db)
    assert v is not None
    v.min_fee_eur = Decimal(2)
    p = portfolio.Position(symbol="SOL", quantity=Decimal(1), cost=Decimal(100))
    assert portfolio.break_even(p, v) == pytest.approx(Decimal(102), abs=Decimal("0.2"))
    assert portfolio.break_even(p, None) is None  # an unknown fee is not a zero fee


def test_the_owners_money_in_plain_figures(db: Session) -> None:
    u = _owner(db)
    assert _says(db, u, "πόσα έβαλα στο ETH;").startswith("Έχεις βάλει 100,00 € σε ETH, σε 1 αγορά")
    assert _says(db, u, "πόσα έβαλα στο PEPE;") == "Δεν έχεις γραμμένη αγορά PEPE."
    text = _says(db, u, "πόσα παίρνω αν τα πουλήσω όλα;")
    assert "αξίζουν 170,00 € τώρα" in text and "Σου κόστισαν 200,00 €" in text
    assert "2 αγορές και 0 πωλήσεις, σε 2 νομίσματα (ETH, SOL)" in _says(db, u, "πόσες αγορές έκανα συνολικά;")


def test_every_page_of_the_menu_can_be_found() -> None:
    """The assistant's list of pages and the menu say the same names."""
    menu = (Path(__file__).parents[2] / "frontend/src/components/nav.ts").read_text(encoding="utf-8")
    named = dict(re.findall(r'href: "(/[^"]*)", label: "([^"]+)"', menu))
    ours = {p.path: p.label for p in agent_pages.PAGES}
    assert len(named) > 30 and {k: v for k, v in ours.items() if k != "/agent"} == {k: v for k, v in named.items() if k != "/agent"}


def test_the_law_of_the_rule_that_lost_is_told_as_measured(db: Session) -> None:
    text = _says(db, _user(db), "γιατί χάνει ο κανόνας;")
    study = (Path(__file__).parents[2] / "docs/SIGNAL_STUDY.md").read_text(encoding="utf-8")
    assert "+3,0% το 2024" in text and "+3.0 % in 2024, -2.6 % in 2025 and -1.0 % in 2026" in study


def test_a_target_price_uses_what_the_owner_has(db: Session) -> None:
    u = _owner(db)
    text = _says(db, u, "αν το SOL πάει στα 100 πόσα κερδίζω;")
    assert text.startswith("Έχεις 1 SOL, που σου κόστισαν 100,00 €")


def test_nothing_is_told_to_sell(db: Session) -> None:
    u = _owner(db)
    at = {o.symbol: o.at for o in guard.opened(portfolio.transactions(db, u))}
    guard._kept[(u.id, "sol")] = guard.Stop("sol", "SOL", at["SOL"], 100.0, 90.0, "atr", 90.0, None, utcnow() - timedelta(days=5), utcnow())
    text = _says(db, u, "πρέπει να πουλήσω το SOL;")
    assert "η απόφαση είναι δική σου" in text and "Ο κανόνας λέει έξοδος" in text and "ETH" not in text


def test_with_nothing_bought_the_answers_say_so(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    scan(db, 0, {"SOL": {}})
    for q in ("ποιο νόμισμά μου πάει καλύτερα;", "έχω πολλά νομίσματα;", "να πουλήσω τα μισά;", "πόσα λεφτά έχω βάλει συνολικά;", "ποια ήταν η χειρότερη αγορά μου;"):
        assert _says(db, u, q) == agent_answers.NOTHING, q
    assert "Δεν έχεις όμως ανοιχτές αγορές" in _says(db, u, "φοβάμαι ότι θα πέσει κι άλλο")
    assert "Δεν έχεις γράψει αληθινές κινήσεις" in _says(db, u, "πόσα πλήρωσα σε χρεώσεις μέχρι τώρα;")


def test_every_plain_answer_can_be_given(db: Session) -> None:
    u = _owner(db)

    from app.models import ResearchCycle

    c = db.query(ResearchCycle).order_by(ResearchCycle.id.desc()).first()
    assert c is not None
    c.market = {**(c.market or {}), "btc_trend": {"state": "below", "close": 80.0, "ema_200": 100.0, "gap_pct": -20.0}}
    db.commit()

    class Down:
        """No network: every answer must still say something true."""

        binance = None

        def binance_price(self, _: str) -> None:
            return None

        def price_eur(self, _: str) -> None:
            return None

    for about in [*agent_answers.PLAIN, *(f"where:{p.path}" for p in agent_pages.PAGES), "cash", "long", "start", "wait", "rule_result", "macro", "fx", "exposed", "my_place", "minimum", "notes", "bye", "unit_price", "custody", "account", "venue", "venue_list", "backup", "brief", "fear", "new_here", "sorry", "wishes", "income", "amount"]:
        ctx = _ctx(db, u, "τι νέα;")
        ctx.plan.intents, ctx.plan.about = ["tell"], about
        ctx.live_factory = lambda: Down()
        s = agent_answers.tell(ctx)
        assert len(s.text) > 35 and all(x[1].startswith("/") for x in s.links), about


def test_what_is_the_owners_stays_encrypted(db: Session) -> None:
    u = _owner(db)
    for q in ("ποιο νόμισμά μου πάει καλύτερα;", "φοβάμαι ότι θα πέσει κι άλλο", "καλημέρα, τι νέα;"):
        row = agent.chat(db, u, q)[1]
        assert row.private and row.content == "" and row.secret


def test_the_platform_list_is_never_guessed(db: Session) -> None:
    u = _owner(db)
    assert "Δεν ξέρω ποια νομίσματα έχει" in _says(db, u, "έχει το revolut x το ETH;")
    v = portfolio.active_venue(db)
    assert v is not None
    listings.replace_listings(db, v.key, {"BTC", "ETH"}, "owner")
    db.commit()
    assert _says(db, u, "έχει το revolut x το ETH;").startswith("Ναι")
    assert _says(db, u, "έχει το revolut x το SOL;").startswith("Όχι")


def test_why_a_coin_is_not_a_candidate(db: Session) -> None:
    text = _says(db, _owner(db), "γιατί απορρίφθηκε το SOL;")
    assert text.startswith("SOL, από τη σάρωση") and "Τεχνικό σκορ" in text
    assert text.count("μέσο όρο των 200 ημερών") <= 1  # one reason is said once


def test_the_signals_of_the_week(db: Session) -> None:
    u = _owner(db)
    assert "Δεν βγήκε κανένα σήμα την εβδομάδα" in _says(db, u, "ποια σήματα έβγαλες αυτή την εβδομάδα;")
    assert db.query(SignalLedgerEntry).count() == 0


def test_a_monthly_purchase_is_told_about_the_past_only(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _owner(db)
    src = FakePrices({"BTCUSDT": 100.0, "EURUSDT": 1.0})
    monkeypatch.setattr(paper, "BinancePrices", lambda _: src)
    ctx = _ctx(db, u, "αν βάλω 100 ευρώ τον μήνα στο btc για 2 χρόνια;")
    ctx.live_factory = lambda: type("L", (), {"binance": None})()
    assert ctx.plan.about == "monthly"


def test_the_day_is_judged_by_the_coins(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    scan(db, 0, {"BTC": {"change_24h_pct": 3.0}})
    ctx = _ctx(db, u, "γιατί πέφτουν όλα;")
    assert skills._premise(ctx, 3.0, "Η αγορά") == ["Στις τελευταίες 24 ώρες δεν πέφτει: η αγορά είναι +3,0%."]
    assert skills._premise(ctx, -3.0, "Η αγορά") == [] and skills._premise(ctx, None, "Η αγορά") == []


def test_amounts_under_a_euro_are_shown_as_money() -> None:
    assert skills._signed("0.2758") == "+0,28 €" and skills._signed(-1.5) == "-1,50 €"




def test_today_and_why(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_venues(db)
    u = _user(db)
    scan(db, 0, {"SOL": {"price_eur": 50.0, "change_24h_pct": 25.0}, "ETH": {"price_eur": 1200.0, "change_24h_pct": -20.0}})
    real(db, u, "buy", 20, "1", "100", "sol", "SOL")
    real(db, u, "buy", 10, "0.1", "1000", "eth", "ETH")
    text = _says(db, u, "πόσο πάνω είμαι σήμερα;")
    assert "• SOL: +10,00 €" in text and "• ETH: -30,00 €" in text and "άλλαξαν -20,00 €" in text
    monkeypatch.setattr(agent_answers.benchmark, "portfolio_comparison", lambda *_, **__: None)
    ctx = _ctx(db, u, "πόσο πάνω είμαι σήμερα;")
    ctx.live_factory = lambda: type("L", (), {"binance": None})()
    text = agent_answers.why_mine(ctx).text
    assert text.startswith("Τώρα είσαι -30") and "SOL (-50" in text


def test_the_latest_trades(db: Session) -> None:
    u = _owner(db)
    one = _says(db, u, "ποια ήταν η τελευταία μου αγορά;")
    assert "αγορά ETH, 100,00 € στα 1.000,00 €" in one and "SOL" not in one
    assert _says(db, u, "δείξε μου τις τελευταίες κινήσεις μου").startswith("Οι τελευταίες 2 από 2:")


def test_every_ready_question_is_understood() -> None:
    """The questions that the chat page offers, each with the topic it must reach."""
    text = (Path(__file__).parents[2] / "frontend/src/lib/questions.ts").read_text(encoding="utf-8")
    items = [q for block in re.findall(r"items: \[(.*?)\]", text) for q in re.findall(r'"([^"]+)"', block)]
    assert len(items) >= 15
    for q in items:
        p = nlu.understand(q, [], COINS)
        assert p.intents[0] != "other", q
    assert ask("Αν τα πουλούσα όλα τώρα;").about == "sell_all"
    assert ask("Αν πέσει το Bitcoin 20%;").intents == ["guard"] and ask("αν πέσει το sol 20%;").intents == ["scenario"]


def test_no_notifications_gets_help_and_an_offer(db: Session) -> None:
    ctx = _ctx(db, _owner(db), "δεν μου έρχονται ειδοποιήσεις")
    s = agent_answers.tell(ctx)
    assert "δοκιμαστικό" in s.text and s.offer == "broken"
