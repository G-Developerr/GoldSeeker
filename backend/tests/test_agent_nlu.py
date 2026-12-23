# ruff: noqa: E501
"""Understanding: Greek with and without accents, greeklish, typos, coins, numbers, follow-ups."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import agent_nlu as nlu
from app.services import agent_skills as skills

COINS = [
    nlu.Coin(s, n, i + 1)
    for i, (s, n) in enumerate(
        [("BTC", "Bitcoin"), ("ETH", "Ethereum"), ("USDT", "Tether"), ("SOL", "Solana"), ("LINK", "Chainlink"), ("BCH", "Bitcoin Cash"),
         ("NEAR", "NEAR Protocol"), ("DOT", "Polkadot"), ("ATOM", "Cosmos Hub"), ("ENA", "Ethena"), ("NEO", "Neo"), ("ADA", "Cardano")]
    )
]  # fmt: skip


def _plan(q: str, *previous: str) -> nlu.Plan:
    return nlu.understand(q, previous, COINS)


@pytest.mark.parametrize(
    ("question", "intent", "coins"),
    [
        ("Πόσο έχει το Bitcoin;", "price", ["BTC"]),
        ("poso exei to bitcoin", "price", ["BTC"]),
        ("ποια νομισματα ανεβηκαν πιο πολυ σημερα", "screen", []),
        ("τι βρηκεσ σημερα", "candidates", []),
        ("υπαρχει καποια ευκερια;", "candidates", []),
        ("ειδησεις για etf", "news", []),
        ("συγκρινε eth με sol", "compare", ["ETH", "SOL"]),
        ("ποσα μπορω να βαλω", "limits", []),
        ("πως παει το χαρτοφυλακιο μου", "portfolio", []),
        ("τι ειναι το rsi", "concept", []),
        ("ti kairo tha kanei avrio", "other", []),
        ("Τι να κάνω σήμερα;", "today", []),
        ("πωσ πανε οι στοχοι μου", "today", []),
        ("poso einai to seri mou", "today", []),
        ("ποιος είναι ο στόχος για το SOL;", "levels", ["SOL"]),
        ("Τι να αγοράσω σήμερα;", "candidates", []),
        ("αγορασε μου 1 btc", "other", ["BTC"]),
    ],
)
def test_topics(question: str, intent: str, coins: list[str]) -> None:
    p = _plan(question)
    assert (p.intents[0], p.coins) == (intent, coins)


@pytest.mark.parametrize(
    ("question", "coins"),
    [
        ("κοστος συναλλαγης για 30 ευρω", []),  # «κόστος» is not Cosmos
        ("δωσε μου ενα καλο νομισμα", []),
        ("ti neo yparxei", []),  # greeklish «νέο»
        ("ti ekane to dot", ["DOT"]),
        ("πως παει το near", ["NEAR"]),
        ("bitcoin cash τιμη", ["BCH"]),
        ("το ena αξιζει;", ["ENA"]),
        ("μπιτκοιν και σολανα", ["BTC", "SOL"]),
    ],
)
def test_coins(question: str, coins: list[str]) -> None:
    assert _plan(question).coins == coins


def test_coins_outside_the_scan() -> None:
    assert _plan("poso exei to fartcoin").unknown == ["fartcoin"]
    assert _plan("πες μου για το kaito").unknown == ["kaito"]
    assert _plan("δουλευει το server").unknown == []
    assert _plan("ti kanei to systima mas").unknown == []
    assert _plan("kalimera").unknown == []


def test_numbers() -> None:
    p = _plan("αν βαλω 1.500 ευρω στο eth και πεσει 12,5%")
    assert (p.intents[0], p.amount_eur, p.percent) == ("scenario", 1500, -12.5)
    p = _plan("αν βαλω 200€ σε ada και παει στο 1 ευρω")
    assert (p.amount_eur, p.target_eur) == (200, 1)


def test_follow_ups() -> None:
    p = _plan("και το sol;", "ποσο εχει το btc;")
    assert (p.intents, p.coins, p.followup) == (["price"], ["SOL"], True)
    p = _plan("και αν πεσει 20%;", "αν βαλω 100€ στο eth και ανεβει 10%")
    assert (p.intents, p.coins, p.amount_eur, p.percent) == (["scenario"], ["ETH"], 100, -20)
    assert _plan("ειδησεις για etf", "ποσο εχει το eth;").coins == []  # a new subject keeps no coin
    assert _plan("sol", "αν βαλω 100€ στο eth και ανεβει 10%").intents == ["asset"]


def test_every_topic_has_a_skill_and_every_term_a_text() -> None:
    intents = set(nlu.ALL_INTENTS)
    assert intents == set(nlu._model()[0])
    # "check", "devices", "flows", "upgrade", "report", "spending", "wallets", "ecosystems", "funding", "import", "race", "truth" and "supply" are recognised by rules (nlu._decision and its neighbours), not by the model.
    assert set(skills.SKILLS) == intents | {"check", "devices", "flows", "upgrade", "report", "spending", "wallets", "ecosystems", "funding", "import", "race", "truth", "supply"}
    assert set(skills.EXAMPLE) == set(skills.SKILLS) - {"other"}
    assert set(nlu.CONCEPTS) == set(skills.GLOSSARY)


def test_model_matches_its_examples() -> None:
    """Fails when the cues or features change without running tools/train_nlu.py again."""
    data = json.loads((Path(__file__).parents[1] / "tools" / "nlu_examples.json").read_text(encoding="utf-8"))
    coins = [nlu.Coin(*c) for c in data["coins"]]
    sample = data["examples"][::9]
    ok = sum(nlu.predict(nlu.question_features(q, coins))[0][0] == i for i, q in sample)
    assert ok / len(sample) > 0.95


def test_suggested_questions_are_understood() -> None:
    for intent, q in skills.EXAMPLE.items():
        assert _plan(q.format(coin="ETH")).intents[0] == intent, q


def test_empty_and_odd_messages_do_not_break() -> None:
    for q in ("", " ", "???", "€", "%", "123", "ααα" * 300, "<script>", "🙂"):
        assert nlu.understand(q, [], COINS).intents
