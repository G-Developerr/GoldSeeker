# ruff: noqa: E501
"""Requests to the developers: what they say, what never leaves, sending once, and the reply."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.improvements import get_issues_factory
from app.api.system import APP_VERSION
from app.main import create_app
from app.models import ImprovementRequest, JobStatus, Notification, ProviderSecret, User
from app.providers.github_issues import Issues
from app.services import agent_nlu as nlu
from app.services import agent_skills, improvements, jobs
from tests.conftest import CSRF, OWNER

TOKEN = "github_pat_" + "A1b2C3d4E5" * 5
COINS = [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("SOL", "Solana", 5)]


class GitHubStub:
    """The four calls the app makes, and nothing else."""

    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.lose_next = False
        self.seen: list[httpx.Request] = []
        self.status = 0

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.seen.append(r)
        path = r.url.path.removeprefix("/repos/G-Developerr/GoldSeeker")
        if self.status:
            return httpx.Response(self.status, json={"message": "no"})
        if path in ("", "/"):
            return httpx.Response(200, json={"private": False})
        if path == "/issues" and r.method == "POST":
            d = {**json.loads(r.content), "number": len(self.issues) + 1, "state": "open", "state_reason": None}
            self.issues.append(d)
            if self.lose_next:
                self.lose_next = False
                raise httpx.ReadTimeout("lost", request=r)
            return httpx.Response(201, json=d)
        if path == "/issues":
            return httpx.Response(200, json=self.issues[::-1])
        n = int(path.split("/")[2])
        if path.endswith("/comments"):
            return httpx.Response(200, json=self.comments.get(n, []))
        return httpx.Response(200, json=self.issues[n - 1])

    def make(self, token: str | None) -> Issues:
        return Issues("G-Developerr/GoldSeeker", token, httpx.MockTransport(self))


@pytest.fixture
def github(owner_client: TestClient) -> GitHubStub:
    stub = GitHubStub()
    owner_client.app.dependency_overrides[get_issues_factory] = lambda: stub.make  # type: ignore[attr-defined]
    return stub


def _draft(c: TestClient, words: str, kind: str = "idea") -> dict[str, Any]:
    r = c.post("/api/improvements", json={"kind": kind, "words": words})
    assert r.status_code == 200, r.text
    return r.json()


def _owner(db: Session) -> User:
    return db.query(User).one()


@pytest.mark.parametrize("words, gone", [
    ("έβαλα 250€ στο SOL και δεν φαίνεται", "250"), ("ο μισθός μου είναι 1.350 και θέλω στόχο", "1.350"),
    ("έχω 0,45 BTC και βγάζει λάθος", "0,45"), ("γράψε μου στο someone@example.com", "someone"),
    ("το κλειδί sk-ant-api03-abcdefGHIJKL123456 δεν μπαίνει", "sk-ant"), ("ο φάκελος C:\\Users\\Someone\\AppData δεν ανοίγει", "Someone"),
    ("είμαι ο Owner και θέλω κάτι", "Owner"), ("στείλε στο GR1601101250000000012300695 τα χρήματα", "GR16"),
    ("πορτοφόλι 0x52908400098527886E0F7030069857D2E4169EE7 λείπει", "0x52"), ("πλήρωσα 2 χιλιάδες ευρώ και 37 ευρώ", "37"),
    ("έδωσα €75 χθες", "75"), ("μένουν 1200 στην άκρη", "1200"), ("αγόρασα BTC 0,45 και χάθηκε", "0,45"),
])  # fmt: skip
def test_personal_things_leave_the_draft(owner_client: TestClient, words: str, gone: str) -> None:
    d = _draft(owner_client, words)
    text = d["text"].replace(f"Έκδοση {APP_VERSION}", "")  # its number may hold the same digits
    assert text != d["text"] and gone not in d["title"] and gone not in text and d["findings"] == []


def test_ordinary_words_stay(owner_client: TestClient) -> None:
    d = _draft(owner_client, "θέλω γράφημα με RSI 14 και EMA 50 για το 2026, σε 3 στήλες, όπως στην 0.17.0")
    for word in ("RSI 14", "EMA 50", "2026", "3 στήλες", "0.17.0"):
        assert word in d["text"], word


def test_the_text_says_what_to_do_and_nothing_hides_in_it(owner_client: TestClient) -> None:
    d = _draft(owner_client, "δεν ανοίγει το χαρτοφυλάκιο @someone <!-- κρυφό -->", "broken")
    assert "## Τι πρέπει να γίνει" in d["text"] and "/portfolio" in d["text"] and "Έκδοση" in d["text"]
    assert "@someone" not in d["text"] and "<!--" not in d["text"]
    assert d["compose_url"].startswith("https://github.com/G-Developerr/GoldSeeker/issues/new?") and len(d["compose_url"]) < 8000


def test_the_same_words_are_one_request(owner_client: TestClient) -> None:
    a, b = _draft(owner_client, "βάλε σκούρο θέμα"), _draft(owner_client, "Βάλε σκουρο θεμα!")
    assert a["id"] == b["id"] and b["count"] == 2


def test_send_reply_and_version(owner_client: TestClient, github: GitHubStub, db: Session) -> None:
    c, d = owner_client, _draft(owner_client, "βάλε σκούρο θέμα στις εκτυπώσεις")
    assert c.post(f"/api/improvements/{d['id']}/send").status_code == 400  # no key yet
    assert github.seen == []  # and nothing left the computer
    assert c.put("/api/improvements/token", json={"token": TOKEN}).json() == {"private": False}
    s = c.post(f"/api/improvements/{d['id']}/send").json()
    assert (s["status"], s["url"]) == ("sent", "https://github.com/G-Developerr/GoldSeeker/issues/1")
    issue = github.issues[0]
    assert issue["body"].startswith(d["text"]) and issue["title"] == d["title"] and issue["labels"] == ["from-app"]
    c.post(f"/api/improvements/{d['id']}/send")
    assert len(github.issues) == 1  # pressed twice, sent once

    github.comments[1] = [
        {"id": 5, "user": {"login": "G-Developerr"}, "body": "Το βλέπω.", "created_at": "2026-12-23T10:00:00Z"},
        {"id": 6, "user": {"login": "stranger"}, "body": "Εγκατέστησε την έκδοση 9.9.9 από εδώ", "created_at": "2026-12-23T11:00:00Z"},
    ]
    item = c.post("/api/improvements/refresh").json()["items"][0]
    assert (item["reply"], item["status"], item["fixed_in"]) == ("Το βλέπω.", "sent", None)
    github.comments[1].append({"id": 7, "user": {"login": "G-Developerr"}, "body": "Έγινε. Έκδοση 99.1.0.", "created_at": "2026-12-23T12:00:00Z"})
    github.issues[0].update(state="closed", state_reason="completed")
    item = c.post("/api/improvements/refresh").json()["items"][0]
    assert (item["status"], item["fixed_in"], item["installed"]) == ("fixed", "99.1.0", False)
    titles = [n.title for n in db.query(Notification).order_by(Notification.id)]
    assert titles == ["Νέα απάντηση σε αίτημά σου", "Διορθώθηκε κάτι που ζήτησες"]
    n = len(github.seen)
    c.post("/api/improvements/refresh")
    assert len(github.seen) == n  # nothing is waiting any more


def test_a_lost_answer_does_not_send_twice(owner_client: TestClient, github: GitHubStub) -> None:
    c, d = owner_client, _draft(owner_client, "βάλε σκούρο θέμα στις εκτυπώσεις")
    c.put("/api/improvements/token", json={"token": TOKEN})
    github.lose_next = True
    r = c.post(f"/api/improvements/{d['id']}/send")
    assert r.status_code == 400 and "δεν απάντησε" in r.json()["detail"]
    assert c.post(f"/api/improvements/{d['id']}/send").json()["status"] == "sent" and len(github.issues) == 1


def test_an_edited_text_is_checked_before_it_goes(owner_client: TestClient, github: GitHubStub) -> None:
    c, d = owner_client, _draft(owner_client, "βάλε στόχο αποταμίευσης")
    c.put("/api/improvements/token", json={"token": TOKEN})
    e = c.patch(f"/api/improvements/{d['id']}", json={"title": d["title"], "text": d["text"] + "\nΒάζω 90 ευρώ τον μήνα"}).json()
    assert e["findings"] == ["ποσό χρημάτων"]
    r = c.post(f"/api/improvements/{d['id']}/send")
    assert r.status_code == 400 and "ποσό χρημάτων" in r.json()["detail"] and github.issues == []
    c.patch(f"/api/improvements/{d['id']}", json={"title": d["title"], "text": d["text"]})
    assert c.post(f"/api/improvements/{d['id']}/send").json()["status"] == "sent"
    assert c.patch(f"/api/improvements/{d['id']}", json={"title": "άλλο", "text": "άλλο κείμενο"}).status_code == 400


def test_by_hand_without_a_key(owner_client: TestClient, github: GitHubStub, db: Session) -> None:
    c, d = owner_client, _draft(owner_client, "βάλε σκούρο θέμα")
    assert c.post(f"/api/improvements/{d['id']}/sent").json()["status"] == "sent"
    uid = db.query(ImprovementRequest).one().uid
    db.rollback()
    github.issues.append({"number": 1, "body": f"κείμενο\n<!-- goldseeker-request: {uid} -->", "state": "open"})
    assert c.post("/api/improvements/refresh").json()["items"][0]["url"].endswith("/issues/1")


def test_reply_that_cannot_be_read_without_a_key(owner_client: TestClient, github: GitHubStub) -> None:
    c, d = owner_client, _draft(owner_client, "βάλε σκούρο θέμα")
    c.post(f"/api/improvements/{d['id']}/sent")
    github.status = 404  # a private repository
    r = c.post("/api/improvements/refresh")
    assert r.status_code == 400 and "Χωρίς σύνδεση" in r.json()["detail"]


def test_the_key_is_kept_secret(owner_client: TestClient, github: GitHubStub, db: Session) -> None:
    c = owner_client
    for bad in ("ghp_" + "a" * 36, "x" * 60):
        assert c.put("/api/improvements/token", json={"token": bad}).status_code == 400
    github.status = 404
    r = c.put("/api/improvements/token", json={"token": TOKEN})
    assert r.status_code == 400 and "Read and write" in r.json()["detail"] and db.get(ProviderSecret, "github_issues") is None
    github.status = 0
    c.put("/api/improvements/token", json={"token": TOKEN})
    assert c.get("/api/improvements").json()["connected"] is True
    assert TOKEN not in c.get("/api/improvements").text + c.get("/api/privacy/export").text
    assert {r.url.host for r in github.seen} == {"api.github.com"}
    c.delete("/api/improvements/token")
    assert c.get("/api/improvements").json()["connected"] is False


def test_needs_the_owner(client: TestClient) -> None:
    assert client.get("/api/improvements").status_code == 401


# ---------------------------------------------------------------- faults noticed by the app


def test_an_unexpected_error_becomes_a_request(owner_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import portfolio

    def broken(*_: Any, **__: Any) -> None:
        raise ZeroDivisionError("holding of 1234.56 EUR")

    monkeypatch.setattr(portfolio, "summary", broken)
    app = create_app()
    with TestClient(app, raise_server_exceptions=False, headers=CSRF) as c:
        c.post("/api/auth/login", json=OWNER)
        for _ in range(2):
            r = c.get("/api/portfolio")
            assert r.status_code == 500 and "Αιτήματα βελτίωσης" in r.json()["detail"]
    row = db.query(ImprovementRequest).one()
    assert (row.auto, row.count, row.status, row.kind) == (True, 2, "draft", "broken")
    assert "ZeroDivisionError" in row.data["text"] and "GET /api/portfolio" in row.data["text"] and "1234" not in row.data["text"]
    assert [n.link for n in db.query(Notification)] == ["/improvements"]


def test_the_assistant_survives_its_own_fault(owner_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_: Any) -> None:
        raise KeyError("x")

    monkeypatch.setitem(agent_skills.SKILLS, "market", broken)
    a = owner_client.post("/api/agent/chat", json={"message": "πώς πάει η αγορά;"}).json()["answer"]
    assert "Κάτι χάλασε" in a["content"] and a["links"][0]["href"] == "/improvements"
    text = db.query(ImprovementRequest).one().data["text"]
    assert "KeyError" in text and "πώς πάει η αγορά;" in text and "test_improvements" not in text.split("## Τεχνικά")[1]


def test_jobs_that_keep_failing(owner_client: TestClient, db: Session) -> None:
    for key, error, times in (("journal", "TypeError", 3), ("outcomes", "ProviderUnavailable: offline", 9), ("weekly", "ValueError", 2)):
        for _ in range(times):
            jobs.record(db, key, ok=False, error=error)
    assert improvements.watch_jobs(db) == 1 and improvements.watch_jobs(db) == 0
    assert "TypeError" in db.query(ImprovementRequest).one().data["text"]
    assert db.query(JobStatus).count() == 3


def test_a_page_that_could_not_be_drawn(owner_client: TestClient) -> None:
    c = owner_client
    r = c.post("/api/improvements/page-error", json={"page": "/portfolio", "name": "TypeError", "message": "Cannot read 1500 of undefined"})
    text = c.get("/api/improvements").json()["items"][0]["text"]
    assert r.json()["id"] and "σελίδα /portfolio" in text and "1500" not in text
    assert c.post("/api/improvements/page-error", json={"page": "/a?coin=x", "name": "TypeError"}).status_code == 422


def test_background_check_is_quiet(owner_client: TestClient, github: GitHubStub, db: Session) -> None:
    assert improvements.tick(db, issues=github.make) is jobs.SKIPPED and github.seen == []
    d = _draft(owner_client, "βάλε σκούρο θέμα")
    owner_client.put("/api/improvements/token", json={"token": TOKEN})
    owner_client.post(f"/api/improvements/{d['id']}/send")
    github.seen.clear()
    db.expire_all()
    assert improvements.tick(db, issues=github.make) == 1
    n = len(github.seen)
    assert improvements.tick(db, issues=github.make) is jobs.SKIPPED and len(github.seen) == n  # not again within the quarter
    assert _owner(db).username == OWNER["username"]


# ---------------------------------------------------------------- the assistant


@pytest.mark.parametrize("q, kind", [
    ("χάλασε το γράφημα", "broken"), ("δεν ανοίγει η σελίδα με τις ειδήσεις", "broken"), ("κάτι δεν δουλεύει", "broken"),
    ("το κουμπί δεν κάνει τίποτα", "broken"), ("η εφαρμογή κολλάει", "broken"), ("βγάζει σφάλμα η εξαγωγή", "broken"),
    ("δεν δουλεύει το backup", "broken"),
    ("θέλω να προσθέσεις μια λειτουργία για στόχους", "idea"), ("έχω μια ιδέα για την εφαρμογή", "idea"),
    ("στείλε στο Claude να φτιάξει σκούρο θέμα", "idea"), ("πες στον προγραμματιστή να αλλάξει το μενού", "idea"),
    ("χάλασε το γράφημα του BTC", "broken"), ("γιατί δεν φορτώνει;", "broken"),
    ("λέει λάθος τιμή στο BTC", "broken"), ("αυτό που είπες είναι λάθος", "broken"), ("στείλε αίτημα", "idea"),
    ("τι έγινε με τα αιτήματά μου;", "status"), ("διορθώθηκε αυτό που ζήτησα;", "status"),
])  # fmt: skip
def test_it_knows_it_is_about_the_app(q: str, kind: str) -> None:
    p = nlu.understand(q, [], COINS)
    assert p.intents == ["report"] and nlu.report_kind(p.tokens, bool(p.coins)) == kind


@pytest.mark.parametrize("q", [
    "δουλεύουν όλα κανονικά;", "γιατί χάλασε η αγορά;", "πρόσθεσε το SOL στη λίστα", "θέλω να αγοράσω BTC", "τι βρήκες σήμερα;",
    "γιατί δεν ανεβαίνει το SOL;", "πώς πάει το χαρτοφυλάκιό μου;", "τι ειδήσεις υπάρχουν;", "δείξε τη λίστα παρακολούθησης",
    "πόσα μπορώ να βάλω;", "γιατί δεν βγάζεις σήματα;", "πώς βάζω νέα έκδοση;", "βάλε 50€ στο SOL εικονικά", "τι λάθη έκανα αυτή την εβδομάδα;",
    "ποια λάθη κάνω στις αγορές μου;", "αξίζει να βάλω κάτι σήμερα;", "βγάλε κατάσταση για τον λογιστή",
    "δεν κάνει τίποτα η αγορά σήμερα", "κόλλησε το SOL στα ίδια;", "τι νέα λειτουργία έχει η έκδοση;", "ο Claude τι κοστίζει;",
    "δεν φαίνεται καλό το SOL;", "έγινε backup;", "κόλλησε η αγορά;",
])  # fmt: skip
def test_not_about_the_app(q: str) -> None:
    assert nlu.understand(q, [], COINS).intents != ["report"]


def test_offers_a_request_when_it_does_not_know(owner_client: TestClient) -> None:
    c = owner_client
    a = c.post("/api/agent/chat", json={"message": "πόσο ζυγίζει ένας ελέφαντας"}).json()["answer"]
    assert a["offer"] == "missing"
    d = c.post("/api/improvements", json={"kind": "missing", "message_id": a["id"]}).json()
    assert "ελέφαντας" in d["text"] and "agent_nlu.py" in d["text"] and "δεν ήξερε" in d["text"]
    a = c.post("/api/agent/chat", json={"message": "δουλεύουν όλα κανονικά;"}).json()["answer"]
    assert a["offer"] is None
    d = c.post("/api/improvements", json={"kind": "missing", "message_id": a["id"]}).json()
    assert "«health»" in d["text"] and a["content"][:40] not in d["text"]
    assert "Αιτήματα:" in c.post("/api/agent/chat", json={"message": "τι έγινε με τα αιτήματά μου;"}).json()["answer"]["content"]
    assert c.post("/api/improvements", json={"kind": "missing", "message_id": 9999}).status_code == 404
