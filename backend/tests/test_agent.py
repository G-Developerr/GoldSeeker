# ruff: noqa: E501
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
from app.providers.base import ProviderUnavailable
from app.services import agent
from app.services import agent_nlu as nlu
from app.services import agent_skills as skills
from tests.market_fakes import Coin, FakeMarket, default_coins
from tests.test_phase3 import _feeds, _override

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


def fake_live(fm: FakeMarket) -> skills.Live:
    """Live lookups against the fake market: the test suite never touches the network."""
    p = fm.factory()()

    def no_details() -> Any:
        raise ProviderUnavailable("offline")

    return skills.Live(p.binance, p.coingecko, feeds=_feeds(), phase3=no_details)


def _ask(c: TestClient, text: str) -> dict[str, Any]:
    return c.post("/api/agent/chat", json={"message": text}).json()["answer"]


def _agent_client(c: TestClient, claude_factory=FakeClaude, llm=None, market=None) -> TestClient:  # type: ignore[no-untyped-def]
    from app.api import agent as agent_api

    fm = market or FakeMarket(default_coins())
    c = _override(c, fm)
    c.app.dependency_overrides[agent_api.get_live_factory] = lambda: lambda: fake_live(fm)  # type: ignore[attr-defined]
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
    assert sol.startswith("SOL") and "Τεχνικό σκορ" in sol
    intro = c.post("/api/agent/chat", json={"message": "Γεια σου!"}).json()["answer"]["content"]
    assert intro.startswith("Γεια σου!") and "Τζίνι" in intro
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
    c.put("/api/agent/settings", json={"brain": "ollama"})
    c.post("/api/agent/chat", json={"message": "πρώτη"})
    a = c.post("/api/agent/chat", json={"message": "δεύτερη"}).json()["answer"]
    assert a["brain"] == "ollama" and a["model"] == "llama-test"
    assert "Ιδιοκτήτης: πρώτη" in seen[1] and "Τζίνι: Απάντηση Ollama" in seen[1]
    assert seen[1].count("<app_facts>") == 1  # facts only with the current question


def test_facts_never_contain_financial_profile(owner_client: TestClient, db: Session) -> None:
    from app.models import User

    user = db.scalar(select(User))
    facts = agent.gather_facts(db, user, nlu.understand("πόσα μπορώ να βάλω"))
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


# ---------------------------------------------------------------- 0.10: finds and answers what was asked


def _run(c: TestClient) -> TestClient:
    assert c.post("/api/research/run").status_code == 200
    return c


def test_answers_only_what_was_asked(owner_client: TestClient) -> None:
    c = _run(_agent_client(owner_client))
    a = _ask(c, "τιμη sol")
    assert a["content"].startswith("SOL:") and "Binance" in a["content"] and "RSI" not in a["content"]
    assert a["links"][0] == {"label": "Σελίδα SOL", "href": "/asset?id=sol"}
    assert a["ask"] and "Binance (ζωντανά)" in a["sources"] and a["private"] is False
    both = _ask(c, "ETH ή SOL;")["content"]
    assert "Τεχνικό σκορ" in both and "ETH" in both and "SOL" in both
    why = _ask(c, "γιατι επεσε το eth;")["content"]
    assert "ETH" in why and "Δεν αποδεικνύουν την αιτία" in why
    assert "RSI: Δείκτης" in _ask(c, "τι ειναι το rsi")["content"]
    assert "Δεν ξέρω πού θα πάει η τιμή" in _ask(c, "θα ανεβει το sol;")["content"]


def test_follow_up_questions_keep_the_topic(owner_client: TestClient) -> None:
    c = _run(_agent_client(owner_client))
    _ask(c, "στηριξη και αντισταση για το eth")
    a = _ask(c, "και το sol;")["content"]
    assert a.startswith("SOL") and "Αντίσταση" in a


def test_screener_filters_and_sorts(owner_client: TestClient, db: Session) -> None:
    from app.models import AssetAssessment

    c = _run(_agent_client(owner_client))
    a = _ask(c, "ποια εχουν rsi κατω απο 60")["content"]
    listed = [x.split(" ")[1] for x in a.splitlines() if x[:1].isdigit()]
    rsi = {
        r.symbol: r.technical["rsi_14"]
        for r in db.scalars(select(AssetAssessment)) if r.stage != "filtered" and (r.technical or {}).get("rsi_14") is not None
    }  # fmt: skip
    want = sorted((s for s, v in rsi.items() if v < 60), key=lambda s: rsi[s])
    assert listed == want[:8]


def test_coin_outside_the_scan_is_looked_up_live(owner_client: TestClient) -> None:
    fm = FakeMarket(default_coins(), unlisted=[Coin("ZORB", market_cap=2e6, name="Zorbcoin")])
    c = _run(_agent_client(owner_client, market=fm))
    a = _ask(c, "πες μου για το zorb")
    assert a["content"].startswith("ZORB — Zorbcoin") and "CoinGecko (ζωντανά)" in a["sources"]
    assert "δεν έχω τεχνική ανάλυση" in a["content"]
    assert "Δεν βρήκα νόμισμα" in _ask(c, "πες μου για το qwxyz")["content"]


def test_scenario_uses_the_venue_fees(owner_client: TestClient) -> None:
    c = _run(_agent_client(owner_client))
    a = _ask(c, "αν βαλω 100€ στο eth και ανεβει 10%")["content"]
    assert "+10%" in a and "Είναι υπολογισμός, όχι πρόβλεψη." in a
    b = _ask(c, "και αν πεσει 20%;")["content"]
    assert "-20%" in b and "ETH" in b


def test_private_answers_never_reach_a_model_and_are_encrypted(owner_client: TestClient, db: Session) -> None:
    seen: list[str] = []

    class FakeOllama:
        model = "llama-test"

        def complete(self, system: str, user: str, max_chars: int = 1500):  # type: ignore[no-untyped-def]
            seen.append(user)
            return SimpleNamespace(text="ok", model=self.model, provider="ollama_local")

    c = _agent_client(owner_client, llm=FakeOllama())
    c.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_cap_eur": "2"})
    c.put("/api/agent/claude-key", json={"api_key": KEY})
    question = "πως παει το χαρτοφυλακιο μου"
    a = _ask(c, question)
    assert a["private"] is True and a["brain"] == "local" and FakeClaude.calls == [] and seen == []
    rows = db.connection().exec_driver_sql("SELECT content, secret FROM agent_messages").all()
    assert all(content == "" and secret and question not in secret for content, secret in rows)
    # The owner still sees the conversation; the model does not get it later either.
    assert c.get("/api/agent/messages").json()[0]["content"] == question
    _ask(c, "Τι είναι το RSI;")
    assert question not in str(FakeClaude.calls[0]["messages"]) and "καταχωρίσει" not in str(FakeClaude.calls[0]["messages"])


def test_model_gets_the_found_answer_and_unknown_numbers_are_flagged(owner_client: TestClient) -> None:
    class Inventive(FakeClaude):
        def chat(self, system: str, messages: list[dict[str, str]]) -> claude_ai.ClaudeAnswer:
            super().chat(system, messages)
            return claude_ai.ClaudeAnswer("Θα φτάσει τα 98.765 €", claude_ai.MODEL, self.cost)

    c = _run(_agent_client(owner_client, claude_factory=Inventive))
    c.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_cap_eur": "2"})
    c.put("/api/agent/claude-key", json={"api_key": KEY})
    a = _ask(c, "τιμη sol")
    assert a["brain"] == "claude" and "98.765" in a["note"]
    assert "app_answer" in FakeClaude.calls[0]["messages"][-1]["content"]


def test_unverified_numbers() -> None:
    facts = {"price": 42512.54, "app_answer": "Στήριξη 39\u202f908,71 €"}
    assert agent.unverified_numbers("Τιμή 42.512,54 € και στήριξη 39.908,71 €, RSI 30", facts, "") == []
    assert agent.unverified_numbers("περίπου 42.500 €", facts, "") == []  # rounding is fine
    assert agent.unverified_numbers("θα πάει 55.000 €", facts, "") == ["55.000"]


def test_auto_asks_ollama_only_when_unsure(owner_client: TestClient) -> None:
    class FakeOllama:
        model = "llama-test"

        def complete(self, system: str, user: str, max_chars: int = 1500):  # type: ignore[no-untyped-def]
            return SimpleNamespace(text="ελεύθερη απάντηση", model=self.model, provider="ollama_local")

    c = _run(_agent_client(owner_client, llm=FakeOllama()))
    assert _ask(c, "τιμη sol")["brain"] == "local"
    assert _ask(c, "ξωφλ μπραβαντι κουλουπου")["brain"] == "ollama"


def test_ollama_models_leave_out_cloud_ones(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from app.ai import llm

    models = [{"name": "llama3.2:3b"}, {"name": "gpt-oss:120b-cloud"}, {"name": "x", "remote_host": "https://ollama.com"}]
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"models": models}))
    assert llm.ollama_models("http://localhost:11434", ok) == ["llama3.2:3b"]
    assert llm.ollama_models("http://localhost:11434", httpx.MockTransport(lambda r: httpx.Response(500))) is None

    monkeypatch.setattr(agent, "ollama_models", lambda url: ["llama3.2:3b"])
    c = _agent_client(owner_client)
    assert c.put("/api/agent/settings", json={"ollama_model": "gpt-oss:120b-cloud"}).status_code == 422
    assert c.put("/api/agent/settings", json={"ollama_model": "llama3.2:3b"}).status_code == 200
    assert c.get("/api/agent/ollama").json() == {"running": True, "models": ["llama3.2:3b"], "selected": "llama3.2:3b"}
    assert c.get("/api/agent").json()["ollama"]["configured"] is True


# ---------------------------------------------------------------- 0.10: periods, conversions, honest limits


def test_quantities_and_conversions(owner_client: TestClient, db: Session) -> None:
    c = _run(_agent_client(owner_client))
    r = _ask(c, "0.5 sol πόσο κάνει;")
    assert r["content"].startswith("0,5 SOL = ") and "πριν από χρεώσεις" in r["content"]
    r = _ask(c, "πόσα sol παίρνω με 50€;")
    assert "παίρνεις περίπου" in r["content"] and "50" in r["content"]
    mine = _ask(c, "έχω 0.5 sol πόσο κάνει;")  # what the owner holds stays private
    row = db.scalars(select(AgentMessage).order_by(AgentMessage.id.desc())).first()
    assert "0,5 SOL" in mine["content"] and row is not None and "0,5" not in (row.content or "")


def test_change_over_a_named_period(owner_client: TestClient) -> None:
    fm = FakeMarket(default_coins())
    c = _run(_agent_client(owner_client, market=fm))
    r = _ask(c, "πόσο ανέβηκε το sol σε 3 μήνες;")["content"]
    assert "SOL σε 3 μήνες: " in r and "σε ευρώ" in r
    assert "έναν χρόνο" in _ask(c, "και σε έναν χρόνο;")["content"]
    fm.fail.add("klines:EURUSDT")  # no exchange rate: no euro figure, never a dollar one passed as euro
    assert "Δεν έχω ιστορικό τιμής του SOL" in _ask(c, "πόσο ανέβηκε το sol σε 5 μήνες;")["content"]


def test_all_time_high_comes_from_the_source(owner_client: TestClient) -> None:
    c = _run(_agent_client(owner_client))
    r = _ask(c, "ποιο είναι το ιστορικό υψηλό του sol;")["content"]
    assert "Ιστορικό υψηλό του SOL: περίπου" in r and "50" in r


def test_past_scenario_uses_what_really_happened(owner_client: TestClient) -> None:
    c = _run(_agent_client(owner_client))
    r = _ask(c, "αν είχα βάλει 100€ στο sol πριν από 6 μήνες πόσα θα είχα;")["content"]
    assert "μέχρι σήμερα το SOL έκανε" in r and "δεν λέει τι θα γίνει" in r
    assert "Πες μου από πότε" in _ask(c, "αν είχα βάλει 100€ στο sol;")["content"]


def test_low_risk_question_never_offers_high_risk_coins(owner_client: TestClient, db: Session) -> None:
    from app.models import AssetAssessment

    c = _run(_agent_client(owner_client))
    r = _ask(c, "ποια νομίσματα έχουν χαμηλό ρίσκο;")["content"]
    assert "χωρίς όσα έχουν υψηλό ρίσκο" in r
    risky = {a.symbol for a in db.scalars(select(AssetAssessment).where(AssetAssessment.status == "HIGH RISK"))}
    assert not any(line.split()[1:2] == [s] for line in r.splitlines() for s in risky)


def test_sell_question_gives_levels_not_an_order(owner_client: TestClient) -> None:
    c = _run(_agent_client(owner_client))
    r = _ask(c, "να πουλήσω το sol;")["content"]
    assert r.count("Δεν θα σου πω «πούλα»") == 1


def test_a_question_outside_its_world_is_not_answered_with_something_else() -> None:
    p = nlu.understand("πόσο ζυγίζει ένας ελέφαντας")
    assert p.intents == ["other"] and not p.confident


def test_levels_mention_a_break_of_the_earlier_level(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    c = _run(_agent_client(owner_client))
    assert "προηγούμενο επίπεδο ακύρωσης" not in _ask(c, "στήριξη και stop για το sol")["content"]
    monkeypatch.setattr(skills.watchlist, "fixed_invalidation", lambda *a: 1e9)
    assert "έπεσε κάτω από το προηγούμενο επίπεδο ακύρωσης" in _ask(c, "στήριξη και stop για το sol")["content"]


@pytest.mark.parametrize("q, word, link", [
    ("πώς το ανοίγω στο κινητό;", "κωδικό QR", "/devices"),
    ("δουλεύει σε iPhone;", "iPhone", "/devices"),
    ("έχει εφαρμογή για android;", "Android", "/devices"),
    ("παίζει σε Mac;", "Linux", "/devices"),
    ("έχασα το κινητό μου, τι κάνω;", "Κλείσιμο σύνδεσης", "/devices"),
    ("τι κάνω αν χαθεί το κινητό;", "Κλείσιμο σύνδεσης", "/devices"),
    ("στείλε μου ειδοποιήσεις στο κινητό", "Telegram", "/notifications"),
    ("πως βαζω 2fa στο κινητο", "QR", "/security"),
    ("άλλαξα κινητό και δεν έχω τους κωδικούς 2fa", "κλειδί", "/security"),
    ("θέλω να βλέπω το χαρτοφυλάκιο από το κινητό", "και με κλειστό τον υπολογιστή", "/devices"),
    ("χάλασε ο υπολογιστής μου, χάνω τα πάντα;", "κλειδί ανάκτησης", "/security#backups"),
    ("πώς μεταφέρω τα δεδομένα μου σε άλλον υπολογιστή;", "κλειδί ανάκτησης", "/security#backups"),
    ("τρέχει η έρευνα όταν κλείνω το laptop;", "Όχι:", "/health"),
    ("δουλεύεις με κλειστό laptop;", "Όχι:", "/health"),
    ("τρέχεις όταν ο mac είναι σε αναστολή;", "Όχι:", "/health"),
])
def test_other_devices(owner_client: TestClient, q: str, word: str, link: str) -> None:
    a = _ask(_agent_client(owner_client), q)
    assert word in a["content"] and link in [x["href"] for x in a["links"]]
    assert "Με αυτή τη σειρά:\n1. Ο λογαριασμός" not in a["content"]  # not today's list under the answer


@pytest.mark.parametrize("q", ["τι είναι ο κινητός μέσος όρος;", "πόσο έχει το BTC;", "κινήθηκε κάτι σήμερα;",
                               "παίζει καμιά ευκαιρία;", "να βάλω 50€ στο SOL από το κινητό;",
                               "πώς πάει το χαρτοφυλάκιό μου, γράφω από κινητό", "υπάρχει ευκαιρία; γράφω από το τηλέφωνο",
                               "τι έγινε σήμερα; είμαι από κινητό και θέλω να δω σύνοψη", "πώς κάνω backup από το κινητό;",
                               "πόσα έχω κερδίσει για να πάρω καινούριο κινητό;", "μπορώ να πάρω κινητό με τα κέρδη μου;",
                               "πόσο έχει το pepe στο κινητό;", "έχασα λεφτά, το είδα από το κινητό"])
def test_not_about_devices(q: str) -> None:
    assert nlu.understand(q, [], [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("SOL", "Solana", 5)]).intents != ["devices"]


@pytest.mark.parametrize("q", ["πώς βάζω τη νέα έκδοση;", "πως κανω update το goldseeker", "τι έκδοση έχω;", "υπάρχει νεότερη έκδοση;",
                               "πώς αναβαθμίζω την εφαρμογή;", "θα χάσω τα δεδομένα μου αν βάλω την καινούργια έκδοση;"])
def test_a_newer_version(owner_client: TestClient, q: str) -> None:
    from app.api.system import APP_VERSION

    a = _ask(_agent_client(owner_client), q)
    assert APP_VERSION in a["content"] and "/health#upgrade" in [x["href"] for x in a["links"]]


@pytest.mark.parametrize("q", ["πότε είναι η αναβάθμιση του SOL;", "δώσε μου ένα update", "τι νέα έχουμε;", "αναβάθμιση δικτύου",
                               "κάνε μου μια ενημέρωση για την αγορά", "κατέβασε ο bitcoin νέα έκδοση;", "δουλεύουν όλα κανονικά;"])
def test_not_about_a_newer_version(q: str) -> None:
    assert nlu.understand(q, [], [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("SOL", "Solana", 5)]).intents != ["upgrade"]
