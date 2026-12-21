from __future__ import annotations

import httpx
import pytest

from app.ai.llm import LLMUnavailable, OllamaProvider


def _ollama(handler) -> OllamaProvider:  # type: ignore[no-untyped-def]
    return OllamaProvider("http://ollama:11434/", "test-model", transport=httpx.MockTransport(handler))


def test_ollama_answer_is_trimmed_and_capped() -> None:
    seen: list[httpx.Request] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json={"message": {"content": "  " + "α" * 3000 + "  "}})

    res = _ollama(handler).complete("sys", "user", max_chars=100)
    assert res.text == "α" * 100 and res.model == "test-model" and res.provider == "ollama_local"
    assert seen[0].url.path == "/api/chat"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(200, json={"nope": 1}),
        httpx.Response(200, json={"message": {"content": " "}}),
        httpx.Response(200, content=b"not json"),
    ],
)
def test_ollama_failures_become_unavailable(response: httpx.Response) -> None:
    with pytest.raises(LLMUnavailable):
        _ollama(lambda _r: response).complete("s", "u")
