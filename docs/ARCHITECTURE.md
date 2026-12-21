# GoldSeeker — Technical Architecture

GoldSeeker is a self-hosted, single-owner (multi-user ready) crypto research and
personal finance platform. Guiding principles, in priority order:

1. **Capital preservation first.** Hard limits live in code, never in prompts.
2. **Rule #1: no money is spent without the owner's explicit approval.**
3. **No fabricated data.** Unknown values stay unknown and are shown as such.
4. **Numbers come from deterministic code; AI interprets, it does not calculate.**
5. **Self-hostable and portable.** No dependency on a proprietary hosted platform.

## System overview

```
 Browser ──► Next.js (frontend, :3000)
               │  /api/* proxied (same-origin, SameSite=Strict cookie)
               ▼
            FastAPI (backend, :8000) ──► PostgreSQL (TimescaleDB later for candles)
               │
               ├─ services/finance_engine   deterministic money math (Phase 1)
               ├─ services/protection       hard capital-protection limits (Phase 1)
               ├─ services/spend_guard      Rule #1 enforcement (Phase 1)
               ├─ services/venues           trading venues + fee estimates (Phase 1)
               ├─ providers/*               data adapters (Phase 2+)
               ├─ research/agents/*         A–H research agents (Phase 2–4)
               └─ worker + scheduler        3-hour research cycle (Phase 5)
```

## Components

| Layer | Technology | Notes |
|---|---|---|
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4 | Greek-first UI, dark/gold theme, responsive |
| API | FastAPI, Pydantic v2 | Typed schemas, strict validation (`extra="forbid"`) |
| Persistence | SQLAlchemy 2, Alembic | PostgreSQL in production; SQLite for tests/lite mode |
| Security | Argon2id, AES-256-GCM, TOTP | See [SECURITY.md](SECURITY.md) |
| Jobs (Phase 5) | Persistent scheduler + worker with DB job locks | No overlapping cycles; recovery after restart |
| AI (Phase 2) | Provider-independent LLM interface | Local Ollama by default (free); paid models only via Rule #1 |
| Packaging | Docker Compose; desktop wrapper in Phase 8 | |

### Why the research numbers are not produced by the LLM

Indicators, scores, risk, position size, fees and probabilities are computed by
tested Python code. LLM agents summarise evidence, look for contradictions and
explain. Every agent output is structured (JSON schema) and cites sources. This
keeps the system reproducible and stops a model from "inventing" a probability.

## Backend layout

```
backend/
  app/
    core/       config, encryption, database types, password/TOTP helpers
    models/     SQLAlchemy models (one file per domain)
    schemas/    Pydantic payloads (financial profile, summaries)
    services/   business logic (pure where possible)
    api/        HTTP routers (thin: validation + calling services)
  alembic/      migrations (checked against the models in tests and CI)
  tests/        pytest suite (runs on SQLite and PostgreSQL)
```

## Key flows

**Financial profile approval.** `PUT /api/finance/profile/draft` stores a new
encrypted version with status `draft`. The UI shows a field-level diff and a
preview of the resulting limits. Only `POST /api/finance/profile/approve` makes
it `active`; the previous version becomes `superseded`. Nothing reads drafts for
calculations.

**Capital protection.** `finance_engine.compute_summary` derives: disposable
income, emergency-reserve target and gap, phase (`deficit` / `build_reserve` /
`invest`), monthly crypto cap, max monthly loss, exposure headroom. While the
reserve is incomplete the real-money cap is €0 (paper trading only). Limits are
rounded down; costs are rounded up.

**Rule #1.** Any code path that may cost money must call
`spend_guard.authorize_spend()` first and `record_spend()` after. Without an
active owner-approved budget with remaining room, authorisation raises
`SpendNotApproved`. Unanswered requests expire and count as rejections. The
ledger always records the real cost; overruns are audited and block further use.

**Venues.** Each venue has a fee model (maker/taker or flat), optional minimum
fee and spread estimate, limit-order support and MiCA status. One venue is
active; mode `active_only` or `cheapest_enabled` drives where recommendations
are priced (Phase 4). Unknown fees are `NULL` and fee estimates refuse to guess.

## Research engine (Phase 2+) — funnel design

1. **Scan** every listed asset with cheap, free bulk endpoints (deterministic).
2. **Filter** out insufficient data, illiquid markets, scam/security red flags.
3. **Deep analysis** of ~15–25 survivors by agents A–G.
4. **Validator (agent H)** searches for contradicting evidence and can veto.
5. **Output** 0–10 ranked candidates, buyable on the active venue; zero is valid.

Every cycle and recommendation is written to an immutable signal ledger from
day one, so calibration (Brier score) has data as early as possible.

## Time

All timestamps are stored in UTC (`UTCDateTime` rejects naive datetimes) and
displayed in Europe/Athens.
