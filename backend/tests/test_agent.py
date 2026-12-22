"""The named assistant: settings, grounded free answers, and Rule #1 for the Claude brain."""

from __future__ import annotations

from decimal import Decimal as D
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import claude as claude_ai
from app.models import AgentMessage, ProviderSecret, SpendLedgerEntry
from app.services import agent
from tests.market_fakes import FakeMarket, default_coins
from tests.test_phase3 import _override

KEY = "sk-ant-api03-" + "x" * 40


class FakeClaude:
    calls: list[dict[str, Any]] = []

    def __init__(self, api_key: str, fail: str | None = None, cost: str = "0.01") -> None:
        self.api_key = api_key
        self.fail = fail
        self.cost = D(cost)

    def chat(self, system: str, messages: list[dict[str, str]]) -> claude_ai.ClaudeAnswer:
        FakeClaude.calls.append({"system": system, "messages": messages, "key": self.api_key})
        if self.fail:
            raise claude_ai.ClaudeError(self.fail, D("0.002"))
        return claude_ai.ClaudeAnswer("Γεια από το Claude", claude_ai.MODEL, self.cost)


@pytest.fixture(autouse=True)
def _reset_fake() -> None:
    FakeClaude.calls = []


def _ask(c: TestClient, text: str) -> dict[str, Any]:
    return c.post("/api/agent/chat", json={"message": text}).json()["answer"]


def _agent_client(c: TestClient, claude_factory=FakeClaude, llm=None) -> TestClient:  # type: ignore[no-untyped-def]
    from app.api import agent as agent_api

    c = _override(c, FakeMarket(default_coins()))
    c.app.dependency_overrides[agent_api.get_claude_factory] = lambda: claude_factory  # type: ignore[attr-defined]
    c.app.dependency_overrides[agent_api.get_llm_factory] = lambda: lambda: llm  # type: ignore[attr-defined]
    return c


def test_default_name_and_rename(owner_client: TestClient) -> None:
    c = _agent_client(owner_client)
    s = c.get("/api/agent").json()
    assert s["name"] == "Τζίνι" and s["brain"] == "auto" and s["claude_ready"] is False
    assert "Τζίνι" in s["welcome"]
    assert c.put("/api/agent/settings", json={"name": "  Ερμής  "}).json()["name"] == "Ερμής"
    assert c.put("/api/agent/settings", json={"name": "<script>"}).status_code == 422
    assert c.put("/api/agent/settings", json={"name": "123"}).status_code == 422
    assert c.put("/api/agent/settings", json={"brain": "gpt"}).status_code == 422
    assert c.get("/api/agent").json()["name"] == "Ερμής"
    # Installs that kept the old default name follow the new default.
    assert c.put("/api/agent/settings", json={"name": "Άργος"}).status_code == 200
    assert c.get("/api/agent").json()["name"] == "Τζίνι"


def test_chat_requires_login(client: TestClient) -> None:
    assert client.post("/api/agent/chat", json={"message": "γεια"}).status_code == 401
    assert client.get("/api/agent/messages").status_code == 401


def test_free_answers_are_grounded_in_app_data(owner_client: TestClient) -> None:
    c = _agent_client(owner_client)
    r = _ask(c, "Τι βρήκες σήμερα;")
    assert r["brain"] == "local" and "Δεν έχει ολοκληρωθεί ακόμα καμία σάρωση" in r["content"]
    assert c.post("/api/research/run").status_code == 200
    a = c.post("/api/agent/chat", json={"message": "Τι βρήκες σήμερα;"}).json()["answer"]
    assert "Τελευταία σάρωση" in a["content"] and "δεν αγοράζει ποτέ" in a["content"]
    sol = c.post("/api/agent/chat", json={"message": "πες μου για το sol"}).json()["answer"]["content"]
    assert sol.startswith("SOL") and "Τιμή" in sol
    intro = c.post("/api/agent/chat", json={"message": "Γεια σου!"}).json()["answer"]["content"]
    assert intro.startswith("Είμαι ο Τζίνι")
    limits = _ask(c, "Πόσα μπορώ να επενδύσω;")["content"]
    assert "οικονομικό προφίλ" in limits
    rule = _ask(c, "Πώς ενεργοποιώ το Claude;")["content"]
    assert "Κανόνας #1" in rule
    msgs = c.get("/api/agent/messages").json()
    assert len(msgs) == 12 and msgs[0]["role"] == "user" and msgs[1]["role"] == "agent"
    assert c.delete("/api/agent/messages").json()["deleted"] == 12
    assert c.get("/api/agent/messages").json() == []


def test_no_paid_call_without_budget(owner_client: TestClient, db: Session) -> None:
    c = _agent_client(owner_client)
    assert c.put("/api/agent/claude-key", json={"api_key": KEY}).json()["key_saved"] is True
    # Key saved but no budget: auto never calls Claude.
    a = c.post("/api/agent/chat", json={"message": "γεια"}).json()["answer"]
    assert a["brain"] == "local" and FakeClaude.calls == []
    # Even when the owner explicitly picks Claude, Rule #1 blocks it and says so.
    c.put("/api/agent/settings", json={"brain": "claude"})
    a = c.post("/api/agent/chat", json={"message": "γεια"}).json()["answer"]
    assert a["brain"] == "local" and FakeClaude.calls == [] and "Κανόνας #1" in a["note"]
    assert db.scalars(select(SpendLedgerEntry)).all() == []


def test_claude_used_only_with_key_and_budget(owner_client: TestClient, db: Session) -> None:
    c = _agent_client(owner_client)
    c.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_cap_eur": "2"})
    a = c.post("/api/agent/chat", json={"message": "γεια"}).json()["answer"]
    assert a["brain"] == "local" and FakeClaude.calls == []  # budget but no key
    c.put("/api/agent/claude-key", json={"api_key": KEY})
    assert c.get("/api/agent").json()["claude_ready"] is True
    a = c.post("/api/agent/chat", json={"message": "Τι είναι το RSI;"}).json()["answer"]
    assert a["brain"] == "claude" and a["content"] == "Γεια από το Claude" and D(a["cost_eur"]) == D("0.01")
    call = FakeClaude.calls[0]
    assert call["key"] == KEY and "Τζίνι" in call["system"]
    last = call["messages"][-1]["content"]
    assert last.startswith("<app_facts>") and last.endswith("Ερώτηση: Τι είναι το RSI;")
    assert all(m["role"] in ("user", "assistant") for m in call["messages"])
    assert call["messages"][0]["role"] == "user"
    ledger = db.scalars(select(SpendLedgerEntry)).all()
    assert [e.amount_eur for e in ledger] == [D("0.01")]


def test_claude_never_exceeds_the_cap(owner_client: TestClient, db: Session) -> None:
    c = _agent_client(owner_client, claude_factory=lambda k: FakeClaude(k, cost="0.05"))
    # Cap smaller than one call's worst case: no call is made at all.
    c.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_cap_eur": "0.01"})
    c.put("/api/agent/claude-key", json={"api_key": KEY})
    a = c.post("/api/agent/chat", json={"message": "γεια"}).json()["answer"]
    assert a["brain"] == "local" and FakeClaude.calls == []
    assert "Κανόνας #1" in a["note"]


def test_claude_failure_falls_back_and_records_billed_cost(owner_client: TestClient, db: Session) -> None:
    c = _agent_client(owner_client, claude_factory=lambda k: FakeClaude(k, fail="Το Claude αρνήθηκε"))
    c.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_cap_eur": "2"})
    c.put("/api/agent/claude-key", json={"api_key": KEY})
    a = c.post("/api/agent/chat", json={"message": "γεια"}).json()["answer"]
    assert a["brain"] == "local" and "Το Claude αρνήθηκε" in a["note"]
    assert [e.amount_eur for e in db.scalars(select(SpendLedgerEntry))] == [D("0.002")]


def test_claude_key_is_encrypted_and_never_returned(owner_client: TestClient, db: Session) -> None:
    c = _agent_client(owner_client)
    assert c.put("/api/agent/claude-key", json={"api_key": "not-a-key"}).status_code == 422
    c.put("/api/agent/claude-key", json={"api_key": KEY})
    raw = db.connection().exec_driver_sql("SELECT secret FROM provider_secrets").scalar()
    assert KEY not in raw
    assert KEY not in c.get("/api/agent").text
    assert db.get(ProviderSecret, "anthropic").secret == KEY
    assert c.delete("/api/agent/claude-key").json()["key_saved"] is False
    assert c.get("/api/agent").json()["claude"]["key_saved"] is False


def test_ollama_brain_and_history(owner_client: TestClient, db: Session) -> None:
    seen: list[str] = []

    class FakeOllama:
        model = "llama-test"

        def complete(self, system: str, user: str, max_chars: int = 1500):  # type: ignore[no-untyped-def]
            seen.append(user)
            return SimpleNamespace(text="Απάντηση Ollama", model=self.model, provider="ollama_local")

    c = _agent_client(owner_client, llm=FakeOllama())
    c.post("/api/agent/chat", json={"message": "πρώτη"})
    a = c.post("/api/agent/chat", json={"message": "δεύτερη"}).json()["answer"]
    assert a["brain"] == "ollama" and a["model"] == "llama-test"
    assert "Ιδιοκτήτης: πρώτη" in seen[1] and "Τζίνι: Απάντηση Ollama" in seen[1]
    assert seen[1].count("<app_facts>") == 1  # facts only with the current question


def test_facts_never_contain_financial_profile(owner_client: TestClient, db: Session) -> None:
    from app.models import User

    user = db.scalar(select(User))
    facts = agent.gather_facts(db, user, "πόσα μπορώ να βάλω")
    assert set(facts) == {"now_utc", "cycle", "recent_news", "risk_news", "limits"}
    assert facts["limits"] is None  # no approved profile yet
    for word in ("income", "expenses", "savings", "debt"):
        assert word not in str(facts)


def test_cost_bounds_are_conservative() -> None:
    usage = SimpleNamespace(input_tokens=1000, output_tokens=500, cache_creation_input_tokens=0,
                            cache_read_input_tokens=0, iterations=None)
    # 1000 * 5$/M + 500 * 25$/M = 0.0175 (priced at the higher fallback rate, USD->EUR 1:1)
    assert claude_ai.cost_eur(usage) == D("0.017500")
    worst = claude_ai.max_cost_eur("s" * 2000, [{"role": "user", "content": "q" * 2000}])
    assert worst > claude_ai.cost_eur(SimpleNamespace(input_tokens=2100, output_tokens=2000))
    attempt = SimpleNamespace(input_tokens=1000, output_tokens=500)
    fallback = SimpleNamespace(input_tokens=10, output_tokens=10, iterations=[attempt, attempt])
    assert claude_ai.cost_eur(fallback) == D("0.035000")


def test_claude_chat_request_shape() -> None:
    sent: dict[str, Any] = {}

    def create(**kw: Any) -> Any:
        sent.update(kw)
        return SimpleNamespace(
            stop_reason="end_turn", model=claude_ai.MODEL,
            content=[SimpleNamespace(type="thinking", thinking=""),
                     SimpleNamespace(type="text", text=" Γεια ")],
            usage=SimpleNamespace(input_tokens=100, output_tokens=50),
        )

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    ans = claude_ai.ClaudeChat(KEY, client=fake).chat("sys", [{"role": "user", "content": "q"}])  # type: ignore[arg-type]
    assert ans.text == "Γεια" and ans.cost_eur > 0
    assert sent["model"] == "claude-opus-5-5" and sent["max_tokens"] == claude_ai.MAX_OUTPUT_TOKENS
    assert sent["fallbacks"] == [{"model": "claude-opus-4-8"}] and "thinking" not in sent


def test_claude_refusal_is_an_error_with_cost() -> None:
    def create(**kw: Any) -> Any:
        return SimpleNamespace(stop_reason="refusal", model=claude_ai.MODEL, content=[],
                               usage=SimpleNamespace(input_tokens=100, output_tokens=5))

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    with pytest.raises(claude_ai.ClaudeError) as e:
        claude_ai.ClaudeChat(KEY, client=fake).chat("sys", [{"role": "user", "content": "q"}])  # type: ignore[arg-type]
    assert e.value.cost_eur and e.value.cost_eur > 0


def test_messages_store_brain(db: Session) -> None:
    db.add(AgentMessage(role="agent", content="x", brain="local"))
    db.commit()
    assert agent.messages(db)[0].brain == "local"
