# Database design

PostgreSQL 16 in production, SQLite for tests and a lightweight local mode.
Schema changes go through Alembic; `tests/test_migrations.py` and CI fail if the
migrations and the models drift apart.

Conventions: integer surrogate keys, timezone-aware UTC timestamps
(`UTCDateTime`), money as `NUMERIC` (never float), encrypted columns stored as
`gs1:<key_id>:<base64>` text.

## Phase 1 tables

| Table | Purpose | Sensitive columns |
|---|---|---|
| `users` | Owner account (roles: `owner`, future `viewer`) | `password_hash` (Argon2id), `totp_secret` (**encrypted**) |
| `user_sessions` | Server-side sessions | `token_hash` (SHA-256 only, raw token never stored) |
| `audit_log` | Append-only trail (ORM blocks update/delete) | none by design — secrets and amounts are filtered out |
| `financial_profile_versions` | Versioned profile: `draft` → `active` / `rejected`, old `active` → `superseded` | `data` (**encrypted JSON**, whole profile) |
| `app_settings` | Non-secret preferences (venue mode, …) | — |
| `venues` | Trading venues and fee profiles | — |
| `provider_budgets` | Rule #1: owner-approved monthly caps per paid provider | — |
| `spend_requests` | Rule #1: system asks permission; expires = rejected | — |
| `spend_ledger` | Rule #1: every cost actually incurred | — |

The whole financial profile is a single encrypted JSON document, so salary,
expenses and holdings are never stored in plaintext columns and never appear in
indexes, logs or the audit trail.

## Phase 2 tables (migration 0002)

| Table | Purpose |
|---|---|
| `provider_status` | Health per data provider: last success/failure, error, consecutive failures, latency |
| `venue_listings` | Base symbols tradable per venue; `source` = `api` or `owner` |
| `research_cycles` | One row per scan: status, heartbeat (lock), venue + mode, funnel counts, market snapshot, data warnings, summary |
| `asset_assessments` | Every asset's outcome in a cycle (stage, reasons, prices, technicals, score, status). Immutable |
| `signal_ledger` | Every published candidate with the price at publication. Append-only: ORM guard plus a PostgreSQL trigger refusing UPDATE/DELETE |

## Planned tables

| Phase | Tables |
|---|---|
| 3 | `sources` (publisher, URL, published/retrieved time, reliability, verification status), fundamentals snapshots |
| 3–4 | `agent_runs` (model, version, prompt hash, cost), `scores`, `vetoes` |
| 4 | `portfolio_positions` (venue, entry, fees), `transactions`, `opportunity_fund_ledger` |
| 5 | `jobs` / `job_locks`, `notifications` (dedupe key), `reports` |
| 6 | `candles` (history for backtesting), `signal_outcomes` (1/7/30/90/180 days), `backtests`, `paper_trades`, `calibration_metrics` |
