"""Claude API (Anthropic) for the assistant's chat. PAID: every call is Rule #1 guarded.

The caller must wrap `chat()` in `spend_guard.guarded_spend(db, "anthropic", max_cost_eur(...))`
and then `record_spend(...)` with `cost_eur(usage)`. This module never decides on its own to
spend: it only prices requests and performs the call it is given.

Pricing is deliberately conservative so that a cap can never be exceeded by rounding:
- every token is priced at the highest rate of the primary model and its fallback model;
- USD is converted to EUR at 1:1 (1 USD has been worth less than 1 EUR, so this overstates
  the cost in EUR);
- the reservation assumes the full `max_tokens` output on both the primary model and the
  fallback model (a refusal mid-answer is billed and the fallback then answers again).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_UP, Decimal
from typing import Any

import anthropic

MODEL = "claude-opus-5-5"
FALLBACK_MODEL = "claude-opus-4-8"
# USD per million tokens (Anthropic first-party prices).
PRICES_USD_PER_MTOK: dict[str, tuple[Decimal, Decimal]] = {
    MODEL: (Decimal("4"), Decimal("20")),
    FALLBACK_MODEL: (Decimal("5"), Decimal("25")),
}
INPUT_RATE = max(p[0] for p in PRICES_USD_PER_MTOK.values())
OUTPUT_RATE = max(p[1] for p in PRICES_USD_PER_MTOK.values())
USD_TO_EUR = Decimal("1")  # conservative, see module docstring
MAX_OUTPUT_TOKENS = 2000  # thinking + answer
CHARS_PER_TOKEN_LOWER_BOUND = 2  # Greek text tokenises densely; overestimate tokens
MTOK = Decimal(1_000_000)


class ClaudeError(Exception):
    """The call did not produce an answer (network, key, refusal...). Message is safe to show.

    `cost_eur` is set when the API billed the call anyway (e.g. a refusal), so it can be recorded.
    `assumed` means the request left but no answer came back: it may have been billed, so
    `cost_eur` is the highest it can have cost.
    """

    def __init__(self, message: str, cost_eur: Decimal | None = None, assumed: bool = False) -> None:
        super().__init__(message)
        self.cost_eur = cost_eur
        self.assumed = assumed


# The connection was never made, so nothing was sent and nothing can be billed.
_NOT_SENT = {"ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError", "UnsupportedProtocol"}
# A gateway gave up waiting: the model may have worked on the request.
_TIMED_OUT_STATUS = {408, 502, 504}
NO_ANSWER = "Το Claude δεν απάντησε. Μπορεί να χρεώθηκε, οπότε γράφτηκε το ανώτατο πιθανό κόστος."


@dataclass(frozen=True)
class ClaudeAnswer:
    text: str
    model: str
    cost_eur: Decimal


def _eur(usd: Decimal) -> Decimal:
    # The ledger keeps four decimals: round up here, or the database would round some costs down.
    return (usd * USD_TO_EUR).quantize(Decimal("0.0001"), rounding=ROUND_UP)


def estimate_input_tokens(system: str, messages: list[dict[str, str]]) -> int:
    chars = len(system) + sum(len(m["content"]) + 16 for m in messages)
    return chars // CHARS_PER_TOKEN_LOWER_BOUND + 64


def max_cost_eur(system: str, messages: list[dict[str, str]]) -> Decimal:
    """Upper bound of what one chat call can cost (primary attempt + fallback attempt)."""
    tokens_in = Decimal(estimate_input_tokens(system, messages))
    one_attempt = tokens_in * INPUT_RATE / MTOK + Decimal(MAX_OUTPUT_TOKENS) * OUTPUT_RATE / MTOK
    return _eur(one_attempt * 2)


def _tokens(u: Any) -> tuple[int, int, int, int]:
    return (
        int(getattr(u, "input_tokens", 0) or 0),
        int(getattr(u, "cache_creation_input_tokens", 0) or 0),
        int(getattr(u, "cache_read_input_tokens", 0) or 0),
        int(getattr(u, "output_tokens", 0) or 0),
    )


def _usd(tokens: tuple[int, int, int, int]) -> Decimal:
    inp, cache_write, cache_read, out = tokens
    return (
        Decimal(inp) * INPUT_RATE
        + Decimal(cache_write) * INPUT_RATE * Decimal("1.25")
        + Decimal(cache_read) * INPUT_RATE * Decimal("0.1")
        + Decimal(out) * OUTPUT_RATE
    ) / MTOK


def cost_eur(usage: Any) -> Decimal:
    """Cost of a finished call from the API's usage report (conservative rates)."""
    total = _usd(_tokens(usage))
    iterations = getattr(usage, "iterations", None) or []
    if iterations:
        summed = [0, 0, 0, 0]
        for it in iterations:
            for i, v in enumerate(_tokens(it)):
                summed[i] += v
        total = max(total, _usd((summed[0], summed[1], summed[2], summed[3])))
    return _eur(total)


class ClaudeChat:
    name = "anthropic"

    def __init__(self, api_key: str, client: anthropic.Anthropic | None = None) -> None:
        # The key is passed explicitly: the app never picks up credentials from the machine.
        # No automatic retries: a call that timed out may already be billed, and only one call
        # has been reserved under the owner's cap (Rule #1).
        self._client = client or anthropic.Anthropic(api_key=api_key, timeout=90.0, max_retries=0)

    def chat(self, system: str, messages: list[dict[str, str]], max_chars: int = 4000) -> ClaudeAnswer:
        """One chat turn. Raises ClaudeError (with `cost_eur` when the call was billed)."""
        try:
            response = self._client.beta.messages.create(
                model=MODEL,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                messages=messages,  # type: ignore[arg-type]
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks=[{"model": FALLBACK_MODEL}],
            )
        except anthropic.AuthenticationError as exc:
            raise ClaudeError("Το κλειδί του Claude API δεν έγινε δεκτό.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ClaudeError("Το κλειδί του Claude API δεν έχει δικαίωμα για αυτό το μοντέλο.") from exc
        except anthropic.RateLimitError as exc:
            raise ClaudeError("Το Claude API έχει όριο αιτημάτων αυτή τη στιγμή. Δοκίμασε σε λίγο.") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code in _TIMED_OUT_STATUS:
                raise ClaudeError(NO_ANSWER, max_cost_eur(system, messages), assumed=True) from exc
            raise ClaudeError(f"Το Claude API απάντησε με σφάλμα ({exc.status_code}).") from exc
        except anthropic.APIError as exc:  # no connection, timeout, cut off or unreadable answer
            if type(exc.__cause__).__name__ in _NOT_SENT:
                raise ClaudeError("Δεν υπάρχει σύνδεση με το Claude API.") from exc
            raise ClaudeError(NO_ANSWER, max_cost_eur(system, messages), assumed=True) from exc
        usage = response.usage
        cost = cost_eur(usage)
        if response.stop_reason == "refusal":
            raise ClaudeError("Το Claude αρνήθηκε να απαντήσει σε αυτή την ερώτηση.", cost)
        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
        if not text:
            raise ClaudeError("Το Claude δεν έδωσε απάντηση.", cost)
        if response.stop_reason == "max_tokens":
            text += " …"
        return ClaudeAnswer(text=text[:max_chars], model=str(response.model), cost_eur=cost)

