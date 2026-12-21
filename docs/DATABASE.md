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

## Planned tables

| Phase | Tables |
|---|---|
| 2 | `assets`, `asset_listings` (per venue), `candles` (Timescale hypertable), `provider_status`, `sources` (publisher, URL, published/retrieved time, reliability, verification status) |
| 2–4 | `research_cycles`, `agent_runs` (model, version, prompt hash, cost), `candidate_assessments`, `scores`, `vetoes` |
| 4 | `portfolio_positions` (venue, entry, fees), `transactions`, `opportunity_fund_ledger` |
| 5 | `jobs` / `job_locks`, `notifications` (dedupe key), `reports` |
| 6 | `signal_ledger` (immutable, append-only), `signal_outcomes` (1/7/30/90/180 days), `backtests`, `paper_trades`, `calibration_metrics` |
