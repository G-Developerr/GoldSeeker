# ruff: noqa: E501
"""What the assistant says inside the phone, where the computer's answer would be wrong."""

from __future__ import annotations

import sys
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import ImprovementRequest
from tests.test_agent import _agent_client, _ask

THERE = "Αυτά γίνονται στον υπολογιστή, όχι από εδώ."


@pytest.fixture()
def phone(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    c = _agent_client(owner_client)
    monkeypatch.setattr(sys, "platform", "emscripten")
    return c


@pytest.mark.parametrize("q, words, never", [
    ("πώς το ανοίγω στο κινητό;", "Το έχεις ήδη", "Tailscale"),
    ("δουλεύεις με κλειστό υπολογιστή;", "εδώ τρέχω μόνος μου", "Όχι:"),
    ("τρέχεις όταν κλείνω την εφαρμογή;", "Θέλω όμως την εφαρμογή ανοιχτή", "ρολόι"),
    ("πότε είναι η επόμενη σάρωση;", "παίρνω ό,τι έκανε ο υπολογιστής", "κοιμισμένο"),
    ("στείλε μου ειδοποιήσεις στο κινητό", "Με κλειστή εφαρμογή δεν μπορώ", "κλειδωμένη"),
    ("έχασα το κινητό μου, τι κάνω;", THERE, "Όλα ήρεμα"),
    ("πως βαζω 2fa στο κινητο", THERE, "δεν έχεις 2FA"),
    ("άλλαξα κινητό και δεν έχω τους κωδικούς 2fa", THERE, "δεν έχεις 2FA"),
    ("πώς αλλάζω κωδικό;", THERE, "Όλα ήρεμα"),
    ("πώς βάζω telegram;", THERE, "Όλα ήρεμα"),
    ("πού είναι το κλειδί ανάκτησης;", THERE, "Όλα ήρεμα"),
    ("είναι ασφαλής ο λογαριασμός μου;", "σε φυλάει το κλείδωμα του κινητού", "Λείπει"),
    ("έκανες backup;", "Τα backups τα κάνει ο υπολογιστής", "Δεν έχει γίνει"),
    ("χάλασε ο υπολογιστής μου, χάνω τα πάντα;", "Τα δεδομένα σου δεν χάθηκαν", "Όλα ήρεμα"),
    ("τι έκδοση έχω;", "κατεβαίνει μόνη της", "Υγεία"),
    ("πώς σου αλλάζω όνομα;", "αλλάζει στον υπολογιστή", "Όλα ήρεμα"),
    ("είσαι τεχνητή νοημοσύνη;", "μόνο στον υπολογιστή", "Ollama"),
    ("δεν μου έρχονται ειδοποιήσεις", "Με κλειστή εφαρμογή", "δοκιμαστικό"),
    ("πού είναι η υγεία συστήματος;", "είναι μόνο στον υπολογιστή", "Όλα ήρεμα"),
    ("πού βρίσκω την ασφάλεια;", "είναι μόνο στον υπολογιστή", "Όλα ήρεμα"),
    ("από πού να ξεκινήσω;", "Οικονομικό Προφίλ", "2FA"),
    ("δουλεύουν όλα κανονικά;", "GoldSeeker", "Backups"),
    ("δοκίμασέ τα όλα", "GoldSeeker", "Ρολόι υπολογιστή"),
    ("κάτι χάλασε", "κλείσεις εντελώς την εφαρμογή", "Backups"),
    ("τι να κάνω σήμερα;", "Με αυτή τη σειρά", "2FA"),
])  # fmt: skip
def test_answers_fit_the_phone(phone: TestClient, q: str, words: str, never: str) -> None:
    a = _ask(phone, q)
    assert words in a["content"] and never not in a["content"]
    assert not [x for x in a["links"] if x["href"].startswith(("/security", "/health"))]  # the phone's menu has neither


def test_the_same_questions_on_the_computer_are_answered_as_before(owner_client: TestClient) -> None:
    c = _agent_client(owner_client)
    for q in ("πώς το ανοίγω στο κινητό;", "είναι ασφαλής ο λογαριασμός μου;", "έκανες backup;", "τι έκδοση έχω;", "δουλεύεις με κλειστό υπολογιστή;"):
        a = _ask(c, q)
        assert THERE not in a["content"] and "εδώ τρέχω μόνος μου" not in a["content"] and "σε φυλάει το κλείδωμα" not in a["content"]


def test_a_request_from_the_phone_waits_for_the_computer(phone: TestClient, db: Session) -> None:
    """The key of GitHub is the computer's: the request is kept as wanted, and leaves there after the yes."""
    a = _ask(phone, "στείλε αίτημα: θέλω μεγαλύτερα γράμματα στα γραφήματα")
    assert "μόλις πεις ναι στον υπολογιστή" in a["content"]
    row = db.query(ImprovementRequest).one()
    assert (row.status, row.data["wanted"], row.issue_number) == ("draft", True, None)
    assert "1 περιμένει το ναι σου στον υπολογιστή" in _ask(phone, "τι έγινε με τα αιτήματά μου;")["content"]

    made: dict[str, Any] = phone.post("/api/improvements/send", json={"kind": "idea", "words": "θέλω ένα μικρό ρολόι στη σύνοψη"}).json()
    assert made["problem"] is None and made["item"]["wanted"] and made["item"]["status"] == "draft"
    written = phone.post("/api/improvements", json={"kind": "idea", "words": "θέλω άλλο χρώμα στα κουμπιά της αγοράς"}).json()
    assert not written["wanted"]
    assert phone.post(f"/api/improvements/{written['id']}/send").json()["wanted"]
