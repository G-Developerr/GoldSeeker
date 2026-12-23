# ruff: noqa: E501
"""0.25.0: what the audits of accounts, Rule #1, the assistant and the finance profile proved."""

from __future__ import annotations

import threading
from decimal import Decimal as D
from typing import Any

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.ai import claude as claude_ai
from app.core import security
from app.core.db import session_factory, utcnow
from app.core.format import coin_price
from app.main import create_app
from app.models import ProviderSecret, SpendLedgerEntry, User
from app.services import agent, auth, backtest, backups, improvements, paper, sizing
from app.services import spend_guard as sg
from tests.conftest import CSRF, OWNER
from tests.test_agent import KEY, FakeClaude, _agent_client
from tests.test_push import GOOGLE, Phone

NEW = "New-Secret-Horse-77"


def _ledger(db: Session) -> list[tuple[str, str]]:
    db.expire_all()
    return [(f"{r.amount_eur:.4f}", r.description) for r in db.scalars(select(SpendLedgerEntry).order_by(SpendLedgerEntry.id))]


def _approve(c: TestClient, *, expenses: str = "800", savings: str = "50000", crypto: str = "0", **objectives: Any) -> None:
    body = {
        "income": [{"label": "a", "monthly_amount": "2000"}], "expenses": [{"label": "b", "monthly_amount": expenses, "essential": True}], "liabilities": [],
        "available_cash": "3000", "emergency_savings": savings, "existing_investments": "0", "crypto_holdings_value": crypto, "objectives": objectives,
    }  # fmt: skip
    r = c.put("/api/finance/profile/draft", json=body)
    assert r.status_code == 200, r.text
    d = r.json()
    assert c.post("/api/finance/profile/approve", json={"version": d["version"], "content_hash": d["content_hash"]}).status_code == 200


# ---------------------------------------------------------------- Rule #1

def test_the_highest_cost_is_in_the_ledger_before_the_paid_call(db: Session, owner_client: TestClient) -> None:
    """The app may be closed while the answer is being written: the call must still count."""
    sg.set_budget(db, "anthropic", D("5"), user_id=1)
    with sg.guarded_spend(db, "anthropic", D("0.80"), "x") as held:
        other = session_factory()()  # what a restart would find
        assert _ledger(other) == [("0.8000", f"x: {sg.UNFINISHED}")]
        assert sg.remaining(other, "anthropic") == D("4.20")
        other.close()
        sg.record_spend(db, "anthropic", D("0.05"), "real", held)
    assert _ledger(db) == [("0.0500", "real")]
    with pytest.raises(RuntimeError):  # nobody knows what this one cost
        with sg.guarded_spend(db, "anthropic", D("0.30"), "y"):
            raise RuntimeError
    with sg.guarded_spend(db, "anthropic", D("0.30"), "z"):
        pass  # nothing was paid
    assert _ledger(db) == [("0.0500", "real"), ("0.3000", f"y: {sg.UNFINISHED}")]


def test_a_ledger_that_cannot_be_written_keeps_the_highest_cost(db: Session, owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    sg.set_budget(db, "anthropic", D("5"), user_id=1)
    with sg.guarded_spend(db, "anthropic", D("0.80")) as held:
        def locked(*_a: Any, **_k: Any) -> None:
            raise OperationalError("x", {}, Exception("database is locked"))

        with monkeypatch.context() as m:
            m.setattr(sg, "active_budget", locked)
            sg.record_spend(db, "anthropic", D("0.05"), "real", held)  # no exception: the answer still reaches the owner
    assert [a for a, _ in _ledger(db)] == ["0.8000"]


def test_a_refused_call_costs_nothing(db: Session, owner_client: TestClient) -> None:
    sg.set_budget(db, "anthropic", D("5"), user_id=1)
    db.add(ProviderSecret(provider_key="anthropic", secret=KEY))
    db.commit()

    class Refused(FakeClaude):
        def chat(self, *_a: Any, **_k: Any) -> Any:
            raise claude_ai.ClaudeError("όχι")

    with pytest.raises(LookupError):
        agent._try_claude(db, "Τζίνι", "Τι είναι το RSI;", {}, Refused)
    assert _ledger(db) == []


def test_a_restore_during_a_paid_call_does_not_count_it_twice(db: Session, owner_client: TestClient) -> None:
    sg.set_budget(db, "anthropic", D("5"), user_id=1)
    blob, _ = _backup(db)
    with sg.guarded_spend(db, "anthropic", D("0.80")) as held:
        backups.restore(db, blob)
        sg.record_spend(db, "anthropic", D("0.05"), "real", held)
    assert _ledger(db) == [("0.0500", "real")]


def _backup(db: Session) -> tuple[bytes, str]:
    run = backups.create(db, "manual")
    assert run.file_name
    return backups.file_path(db, run.file_name).read_bytes(), run.file_name


# ---------------------------------------------------------------- accounts

def _device(c: TestClient, agent_name: str, password: str = OWNER["password"], code: str | None = None) -> tuple[TestClient, int]:
    n = TestClient(c.app)
    n.headers.update({**CSRF, "user-agent": agent_name})
    r = n.post("/api/auth/login", json={"username": OWNER["username"], "password": password, "totp_code": code})
    return n, r.status_code


def test_a_lost_phone_stays_quiet_after_a_restore(owner_client: TestClient, db: Session) -> None:
    pc, _ = _device(owner_client, "pc")
    lost, _ = _device(owner_client, "lost")
    assert lost.post("/api/push/devices", json=Phone().body(GOOGLE)).status_code == 200
    sid = next(s["id"] for s in pc.get("/api/auth/sessions").json() if s["user_agent"] == "lost")
    assert pc.post(f"/api/auth/sessions/{sid}/revoke").status_code == 200
    blob, _ = _backup(db)
    backups.restore(db, blob)
    for i in range(sid + 1):  # the numbers of the sessions start again
        later, status = _device(owner_client, f"pc{i}")
        assert status == 200
        assert later.get("/api/push").json()["devices"] == []


def test_a_restore_keeps_todays_password_and_2fa(owner_client: TestClient, db: Session) -> None:
    c = owner_client
    db.add(ProviderSecret(provider_key="anthropic", secret=KEY))
    db.commit()
    _, name = _backup(db)
    db.delete(db.get(ProviderSecret, "anthropic"))
    db.commit()
    totp = pyotp.parse_uri(c.post("/api/auth/totp/begin").json()["otpauth_uri"])
    assert c.post("/api/auth/totp/confirm", json={"code": totp.now()}).status_code == 200
    assert c.post("/api/auth/password", json={"current_password": OWNER["password"], "new_password": NEW}).status_code == 200
    r = c.post("/api/system/backups/restore", json={"password": NEW, "confirm": backups.CONFIRM_TEXT, "name": name})
    assert r.status_code == 200, r.text
    assert "κλειδί: Claude" in r.json()["message"]
    assert _device(c, "old")[1] == 401
    assert _device(c, "no code", NEW)[1] == 401
    assert _device(c, "new", NEW, totp.now())[1] == 200


def test_2fa_codes_cannot_be_tried_on_the_confirm_page(owner_client: TestClient) -> None:
    c = owner_client
    totp = pyotp.parse_uri(c.post("/api/auth/totp/begin").json()["otpauth_uri"])
    assert c.post("/api/auth/totp/confirm", json={"code": totp.now()}).status_code == 200
    assert c.post("/api/auth/totp/confirm", json={"code": totp.now()}).status_code == 400  # says nothing about the code
    assert 429 in {c.post("/api/auth/totp/confirm", json={"code": "000000"}).status_code for _ in range(12)}


def test_a_password_checked_before_it_changed_opens_nothing(owner_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    real, changed = security.verify_password, []

    def verify(hashed: str, given: str) -> bool:
        ok = real(hashed, given)
        if not changed:  # the owner changes it at this very moment
            changed.append(1)
            other = session_factory()()
            other.scalars(select(User)).one().password_hash = security.hash_password(NEW)
            other.commit()
            other.close()
        return ok

    monkeypatch.setattr(security, "verify_password", verify)
    with pytest.raises(auth.AuthError):
        auth.login(db, OWNER["username"], OWNER["password"], None, None, None)
    assert auth.login(db, OWNER["username"], NEW, None, None, None).token


def test_wrong_passwords_that_were_read_together_all_count(owner_client: TestClient, db: Session) -> None:
    a, b = session_factory()(), session_factory()()
    for s in (a, b):  # both have read "0 failures"
        assert s.scalars(select(User)).one().failed_logins == 0
        s.commit()
    for s in (a, b):
        with pytest.raises(auth.AuthError):
            auth.login(s, OWNER["username"], "wrong-password", None, None, None)
        s.close()
    db.expire_all()
    assert db.scalars(select(User)).one().failed_logins == 2


def test_one_owner_even_when_two_setups_start_together(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    TestClient(create_app())
    real = security.hash_password

    def slow(p: str) -> str:
        if threading.current_thread().name != "nested":
            monkeypatch.setattr(security, "hash_password", real)
            other = session_factory()()
            auth.create_owner(other, "first", OWNER["password"])
            other.close()
        return real(p)

    monkeypatch.setattr(security, "hash_password", slow)
    with pytest.raises(auth.SetupClosedError):
        auth.create_owner(db, "second", OWNER["password"])
    db.expire_all()
    assert [u.username for u in db.scalars(select(User))] == ["first"]


# ---------------------------------------------------------------- what must not reach GitHub
# Made-up examples, written in two pieces so that tools/check_private.py does not take them for real ones.

@pytest.mark.parametrize("line", [
    "ο μισθός μου είναι 1.350", "παίρνω 1350 τον μήνα", "Κάλεσέ με στο 69" + "12345678", "Έχω 0,5 BTC", "Ο φάκελος /home" + "/maria/goldseeker δεν ανοίγει",
    r"Ο φάκελος C:\Users" + r"\Maria\AppData δεν ανοίγει",
])  # fmt: skip
def test_an_edited_request_with_personal_figures_is_not_sent(db: Session, owner_client: TestClient, line: str) -> None:
    user = db.scalars(select(User)).one()
    row = improvements.draft(db, user, "broken", "δεν ανοίγει το γράφημα")
    assert improvements.left_in(row, user) == []
    improvements.edit(db, user, row.id, row.data["title"], row.data["text"].split(improvements.MARK)[0] + "\n" + line)
    assert improvements.left_in(row, user)
    improvements.edit(db, user, row.id, row.data["title"], row.data["text"].split(improvements.MARK)[0].replace(line, "Από το 2026, σε 2 νομίσματα"))
    assert improvements.left_in(row, user) == []  # the app's own version and lines of code are not personal


# ---------------------------------------------------------------- limits, figures, odd input

def test_the_assistant_counts_what_was_already_bought(owner_client: TestClient) -> None:
    c = _agent_client(owner_client)
    assert c.post("/api/research/run").status_code == 200
    _approve(c)

    def ask() -> dict[str, Any]:
        return c.post("/api/agent/chat", json={"message": "Πόσα μπορώ να βάλω;"}).json()["answer"]

    first = ask()
    assert "360,00 €" in first["content"] and not first["private"]
    buy = {"kind": "buy", "coingecko_id": "bitcoin", "symbol": "BTC", "quantity": "0.001", "price_eur": "100000", "fee_eur": "0", "executed_at": utcnow().isoformat()}
    assert c.post("/api/portfolio/transactions", json=buy).status_code == 200
    then = ask()
    assert "Έχεις ήδη βάλει 100,00 €, άρα απομένουν 260,00 €" in then["content"]
    assert then["private"]  # what was bought stays on this computer


@pytest.mark.parametrize(("profile", "why"), [
    ({"expenses": "2500"}, "deficit"), ({"desired_monthly_investment": "0"}, "no_budget"), ({"crypto": "100000", "max_crypto_exposure_pct": "10"}, "exposure_full"),
])  # fmt: skip
def test_the_assistant_gives_the_real_reason_for_a_zero(owner_client: TestClient, profile: dict[str, Any], why: str) -> None:
    c = _agent_client(owner_client)
    _approve(c, **profile)
    text = c.post("/api/agent/chat", json={"message": "Πόσα μπορώ να βάλω;"}).json()["answer"]["content"]
    assert sizing.BLOCKER_EL[why] in text and "χτίζεται το αποθεματικό" not in text


def test_an_exposure_limit_with_many_digits_does_not_break_the_page(owner_client: TestClient) -> None:
    _approve(owner_client, max_crypto_exposure_pct="99.99999999999999999999")
    assert owner_client.get("/api/finance/profile").json()["active"]["data"]["objectives"]["max_crypto_exposure_pct"] == "99.99"  # never more than typed


@pytest.mark.parametrize("q", ["κατάσταση για τον λογιστή ²⁰²⁵", "τι χρεώσεις έχει για 999999999999999999999999999999€", "9" * 330 + " BTC σε ευρώ"])
def test_odd_numbers_do_not_break_the_assistant(owner_client: TestClient, q: str) -> None:
    c = _agent_client(owner_client)
    text = c.post("/api/agent/chat", json={"message": q}).json()["answer"]["content"]
    assert "χάλασε" not in text and "inf" not in text


def test_a_loss_on_the_first_day_is_a_drawdown() -> None:
    assert backtest.max_drawdown([0.8, 0.8]) == 20.0
    assert backtest.max_drawdown([1.1, 0.99]) == 10.0


def test_price_levels_of_a_few_euros_keep_their_digits() -> None:
    assert [coin_price(v) for v in (1.2345, 1.2389, 5, 9.99999, 48.273, 0.0001234, None)] == [
        "1,2345 €", "1,2389 €", "5,00 €", "10,00 €", "48,27 €", "0,0001234 €", "άγνωστη"]  # fmt: skip


def test_the_saved_day_of_paper_trading_says_what_the_screen_says() -> None:
    assert [paper._cents(D(v)) for v in ("999.825", "999.824", "0.005")] == ["999.83", "999.82", "0.01"]


def test_a_candidate_says_whether_it_is_already_watched(owner_client: TestClient) -> None:
    c = _agent_client(owner_client)
    assert c.post("/api/research/run").status_code == 200
    items = c.get("/api/opportunities").json()["items"]
    assert items and not any(i["watched"] for i in items)
    coin = items[0]["asset"]
    r = c.post("/api/watchlist", json={"coingecko_id": coin["coingecko_id"]})
    assert r.status_code in (200, 201), r.text
    assert [i["watched"] for i in c.get("/api/opportunities").json()["items"]].count(True) == 1
