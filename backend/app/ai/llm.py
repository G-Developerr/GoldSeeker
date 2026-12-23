"""Provider-independent LLM interface.

Phase 2 ships a local Ollama provider (free, runs on the owner's machine). Paid
providers must go through Rule #1 (spend_guard) and are not enabled by default.

Safety rules for every call:
- Only GoldSeeker's own computed facts are sent (no salary/expenses, no raw web text yet).
- Output is treated as untrusted text: length-limited, never executed, never parsed
  for numbers that drive decisions. Numbers shown to the owner come from code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import get_settings


class LLMUnavailable(Exception):
    pass


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    provider: str


class LLMProvider(Protocol):
    name: str

    def complete(self, system: str, user: str, max_chars: int = 1500) -> LLMResult: ...


def _direct(url: str) -> bool:
    """Is it on this computer? Then a proxy of the system is not asked, nor shown what the owner wrote."""
    return (httpx.URL(url).host or "") in ("127.0.0.1", "localhost", "::1")


class OllamaProvider:
    name = "ollama_local"

    def __init__(self, url: str, model: str, transport: httpx.BaseTransport | None = None) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self._transport = transport

    def complete(self, system: str, user: str, max_chars: int = 1500) -> LLMResult:
        try:
            env = not _direct(self.url)
            with httpx.Client(timeout=120, transport=self._transport, trust_env=env) as client:
                r = client.post(
                    f"{self.url}/api/chat",
                    json={
                        "model": self.model,
                        "stream": False,
                        "options": {"temperature": 0.2},
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user},
                        ],
                    },
                )
                r.raise_for_status()
                text = r.json()["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            raise LLMUnavailable(f"Ollama unavailable: {type(exc).__name__}") from exc
        if not isinstance(text, str) or not text.strip():
            raise LLMUnavailable("Empty answer")
        return LLMResult(text=text.strip()[:max_chars], model=self.model, provider=self.name)


def ollama_models(url: str, transport: httpx.BaseTransport | None = None) -> list[str] | None:
    """Models installed in the owner's Ollama; None when it is not running.

    Ollama also lists "cloud" models: they run on somebody else's servers and may cost money,
    so they are left out (Rule #1, and the owner's data stays here)."""
    try:
        with httpx.Client(timeout=2, transport=transport, trust_env=not _direct(url)) as client:
            r = client.get(f"{url.rstrip('/')}/api/tags")
            r.raise_for_status()
            rows = r.json()["models"]
        return sorted(
            m["name"]
            for m in rows
            if not (m.get("remote_host") or m.get("remote_model"))
            and not any(w in m["name"].lower() for w in ("cloud", "embed"))
        )
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        return None


def default_llm() -> LLMProvider | None:
    s = get_settings()
    if not s.ollama_model:
        return None
    return OllamaProvider(s.ollama_url, s.ollama_model)
