# ruff: noqa: E501
"""0.23.0: two questions in one sentence, short follow-ups, and everyday words the assistant did not know."""

from __future__ import annotations

import pytest

from app.services import agent_nlu as nlu

COINS = [nlu.Coin(s, n, i) for i, (s, n) in enumerate((("BTC", "Bitcoin"), ("ETH", "Ethereum"), ("SOL", "Solana"), ("LINK", "Chainlink"), ("ADA", "Cardano"), ("SUI", "Sui")), 1)]


def ask(q: str, *before: str) -> nlu.Plan:
    return nlu.understand(q, before, COINS)


@pytest.mark.parametrize(("q", "topics", "coins"), [
    ("πώς πάει η αγορά και τι έχω στο χαρτοφυλάκιο", {"market", "portfolio"}, []),
    ("τι νέα έχει το sol και πού να βάλω στοπ", {"news", "levels"}, ["SOL"]),
    ("πόσα μπορώ να βάλω αυτόν τον μήνα; και τι μου προτείνεις;", {"limits", "candidates"}, []),
    ("πώς πάει η αγορά και πού να βάλω στοπ στο sol", {"market", "levels"}, ["SOL"]),
    ("πόσο έχει το btc και γιατί πέφτει", {"price", "why"}, ["BTC"]),
    ("είναι ασφαλές το link και ποιος το έφτιαξε", {"risk", "fundamentals"}, ["LINK"]),
])  # fmt: skip
def test_two_questions_get_two_answers(q: str, topics: set[str], coins: list[str]) -> None:
    p = ask(q)
    assert set(p.intents) == topics and p.coins == coins and p.confident


@pytest.mark.parametrize(("q", "topic"), [
    ("στηρίξεις και αντιστάσεις για το btc", "levels"), ("αγορές και πωλήσεις για τον λογιστή", "statement"), ("τι είναι στήριξη και αντίσταση", "concept"),
    ("κέρδη και ζημιές μου", "portfolio"), ("ποια ανέβηκαν και ποια έπεσαν σήμερα", "screen"), ("πες μου για το sol και το eth", "compare"),
])  # fmt: skip
def test_one_question_with_an_and_stays_one(q: str, topic: str) -> None:
    assert ask(q).intents == [topic]


def test_short_follow_ups_keep_the_coin_and_the_amount() -> None:
    p = ask("να αγοράσω λοιπόν;", "πες μου για το link")
    assert p.intents == ["check"] and p.coins == ["LINK"] and p.amount_eur is None
    p = ask("και αν βάλω 200;", "να βάλω 50€ στο sol")
    assert p.intents == ["check"] and p.coins == ["SOL"] and p.amount_eur == 200
    p = ask("για πες και του link", "γιατί έπεσε το eth")
    assert p.intents == ["why"] and p.coins == ["LINK"]
    p = ask("ποιο από τα δύο όμως;", "πώς είναι το sui", "και το ada;")
    assert p.intents == ["compare"] and p.coins == ["SUI", "ADA"]
    p = ask("ποιοι το σπρώχνουν;", "πώς είναι το sol")
    assert p.intents == ["flows"] and p.coins == ["SOL"]
    p = ask("κι αν είχα βάλει 200 ευρώ;", "πόσο ανέβηκε το sol")
    assert p.intents == ["scenario"] and p.coins == ["SOL"] and p.amount_eur == 200
    p = ask("γράφτηκε κάτι σχετικό;", "γιατί πέφτει το ada")
    assert p.intents == ["news"] and p.coins == ["ADA"]
    # Without a coin before, or when asking for another one, it is still a search.
    assert ask("να αγοράσω λοιπόν;", "πώς πάει η αγορά").coins == []
    assert ask("τι άλλο να αγοράσω;", "πες μου για το link").intents == ["candidates"]


@pytest.mark.parametrize(("q", "topic"), [
    ("ειδοποίησέ με αν πέσει το btc στις 40000", "watchlist"), ("αντέχει η τσέπη μου άλλη μια αγορά", "limits"), ("ποιο είναι το πλαφόν μου", "limits"),
    ("τι φοβάσαι για το ada", "risk"), ("με 50€ παίρνω link ή όχι", "check"), ("θέλω να προσθέσεις γράφημα στην εβδομάδα", "report"),
    ("ποια νομίσματα κρατάω", "portfolio"), ("χρεώνεις κάτι", "cost"), ("λειτουργούν οι πηγές σου", "health"), ("σε ποια τιμή να μπω στο ada", "levels"),
])  # fmt: skip
def test_everyday_words(q: str, topic: str) -> None:
    assert ask(q).intents[0] == topic


@pytest.mark.parametrize(("q", "before", "topic", "coins"), [
    ("ποιοι το φτιάχνουν;", "γιατί έπεσε το sui", "fundamentals", ["SUI"]), ("έχει γίνει ποτέ χακ;", "πες μου για το ada", "risk", ["ADA"]),
    ("και στοπ πού;", "να πάρω link τώρα;", "levels", ["LINK"]), ("οπότε να μπω ή να περιμένω;", "γιατί ανέβηκε το sol", "check", ["SOL"]),
])  # fmt: skip
def test_words_that_point_back(q: str, before: str, topic: str, coins: list[str]) -> None:
    p = ask(q, before)
    assert (p.intents[0], p.coins) == (topic, coins)


@pytest.mark.parametrize("q", ["βρήκες τίποτα καλό να αγοράσω;", "ποια νομίσματα παρακολουθώ", "δείξε μου αυτά που έπεσαν πιο πολύ", "πώς πάει η αγορά;", "τι να μαγειρέψω", "ποιες αποφάσεις μου ήταν λάθος"])
def test_a_general_question_does_not_take_the_last_coin(q: str) -> None:
    alone, after = ask(q), ask(q, "πες μου για το sol")
    assert after.intents == alone.intents and after.coins == []


def test_a_polite_ending_is_not_a_second_question() -> None:
    p = ask("Λέω να βάλω 100€ στο bitcoin, τι λες;")
    assert p.intents == ["check"] and p.amount_eur == 100
