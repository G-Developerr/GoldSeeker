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
| `spend_ledger` | Rule #1: every cost actually incurred, and the highest possible cost of a paid call in progress or without a known end | — |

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

## Phase 3 tables (migration 0004)

Caches of public data: refreshed or pruned, unlike assessments and the ledger.

| Table | Purpose |
|---|---|
| `asset_fundamentals` | Per coin: CoinGecko details, DeFiLlama and GitHub figures as last fetched, sources that failed, fetch time (fresh for 24 h) |
| `supply_snapshots` | One circulating/total/max supply reading per coin per day, from each cycle's market data: our own inflation history |
| `asset_sparklines` | Latest 7-day price shape per coin (42 points) |
| `news_items` | RSS headlines (unique URL, sanitised title/summary, tagged coins, risk flags); kept 90 days |

Migration 0004 also indexes `asset_assessments.coingecko_id` for the asset page.

## Assistant tables (migration 0005)

| Table | Purpose |
|---|---|
| `agent_messages` | Chat with the named assistant: role (user/agent), text, which "brain" answered (local / ollama / claude), model, cost in € when paid, a short note (e.g. why Claude was not used) |
| `provider_secrets` | API keys entered in the app (the Claude API key). `secret` is AES-256-GCM encrypted (`EncryptedText`) and never returned by the API |

The assistant's name, brain and local model are `app_settings` rows (`agent.name`, `agent.brain`,
`agent.ollama_model`).

Migration 0010 adds three columns to `agent_messages`: `private` (the message is about holdings, the
paper account or a position size), `secret` (its text, AES-256-GCM encrypted; `content` is then empty)
and `meta` (links, sources and suggested questions; never private data).

## Phase 4 tables (migration 0006)

| Table | Purpose |
|---|---|
| `asset_assessments` (+2 columns) | `composite_score` (0–100) and `evaluation` (factors, weights, coverage, vetoes, warnings, status reason): written once with the assessment, immutable |
| `asset_price_history` | Cache: ~120 completed daily closes per analysed asset (replaced every cycle), for correlations |
| `watchlist_items` | Assets the owner follows; `note` is encrypted (`EncryptedText`); optional price alerts |
| `portfolio_transactions` | Buys/sells the owner recorded by hand. Quantity, price, fee, note and "from fund" live in encrypted `data` (`EncryptedJSON`); kind, symbol, date stay plain for queries |
| `portfolio_snapshots` | One encrypted reading per day (worth of one unit, the day's best, value, money in/out) for the drawdown freeze |
| `fund_approvals` | The owner's OK to use the Opportunity Fund for one asset: encrypted amount, 7-day expiry, one use, revocable |

Scoring weights are the `app_settings` row `scoring.weights`; each cycle records the weights it used.

## Phase 5 tables (migration 0007)

| Table | Purpose |
|---|---|
| `daily_reports` | One per Europe/Athens day: market facts from the latest finished cycle (candidates, scores, prices, invalidation levels, red-flag headlines, cycles of the last 24 h) and the diff against the previous report. No personal data; written once |
| `notifications` | Per user: kind, severity, `dedup_key` (same event not repeated within its window), encrypted `title`/`body`, link, read time and per-channel delivery state (`off`, `held` during quiet hours or until a channel answers again, `sent`, `failed`) |

Telegram and email credentials and the phones that get notifications are encrypted rows in
`provider_secrets` (`notify_telegram`, `notify_email`, `notify_push`); notification preferences are the `app_settings` row `notifications:<user id>`,
the report hour `daily_report_hour`.

## Phase 6 tables (migration 0008)

| Table | Purpose |
|---|---|
| `signal_outcomes` | One row per (signal, horizon 1/7/30/90/180 days), written once and never changed: Binance pair and candle interval, entry (first open after publication) and exit (last close before the horizon), return in the quote and in euro (EURUSDT), MAE/MFE, stop/target touched and which came first, BTC/ETH euro returns over the same window, or `unavailable` with the reason |
| `paper_accounts` | Virtual euro account per owner; a reset closes it and opens a new one. Encrypted `data`: start amount, stops/targets per coin, BTC price at the start |
| `paper_trades` | Virtual buys and sells (`manual`, `stop`, `target`, `trail`, `regime`) with the research pair; encrypted quantity, fill price, fee, market price |
| `paper_snapshots` | One encrypted reading per Athens day of equity, cash and positions value |
| `backtest_runs` | Walk-forward backtests: parameters, progress, status and the result (folds, out-of-sample curve, benchmarks, calibration, trades). Market data only; the last 20 are kept |

Candles are not stored: outcomes, paper checks and backtests read Binance public candles when needed.

## Phase 7 tables (migration 0009)

| Table | Purpose |
|---|---|
| `job_status` | One row per background job: last run, last success, last failure and error, duration, consecutive failures, totals |
| `job_failures` | Recent job failures (last 300). Jobs that touch money keep only the exception type |
| `backup_runs` | Each backup, restore drill and restore: trigger, status, file name, size, SHA-256, row count, error. Never the contents |

Backups exclude `user_sessions`, `job_status`, `job_failures` and `backup_runs`. The backup
settings (schedule, how many to keep, folder) are the `app_settings` row `backups`.

## 0.11 table (migration 0011)

| Table | Purpose |
|---|---|
| `weekly_reviews` | One per owner and week (`week_end`: the Sunday it closes, Europe/Athens), written once. `data` is **encrypted JSON**: it names paper and real results. The hour is the `app_settings` row `weekly_review_hour` |

The comparison with a fixed monthly purchase is computed when asked and not stored; its amount and
BTC share are part of the encrypted `paper_accounts.data` (`dca`).

## 0.13 table (migration 0012)

| Table | Purpose |
|---|---|
| `decision_entries` | One per decision: source (`real`, `paper`, `idea`), action, coin, trade link (unique; set to NULL if the trade is deleted), `decided_at`, `created_at`, `horizon_days`, `next_check_at`. `data` is **encrypted JSON**: reasons, confidence, the owner's words, the lesson, what the research said then, and the 7/30/90-day results |

The yearly statement is computed from `portfolio_transactions` when asked and is not stored.

## Planned tables

| Phase | Tables |
|---|---|
| 3 | on-chain flows and holder concentration (when a labelled-wallet source exists) |
| 5 | `agent_runs` (model, version, prompt hash, cost) |

## 0.26.0 tables (migration 0014)

| Table | Purpose |
|---|---|
| `monthly_actuals` | What really came in and went out in one month, one row per owner and month; `data` is encrypted (`EncryptedJSON`). An amount not written yet is NULL, never 0 |
| `assessment_archives` | Rows of `asset_assessments` older than 90 days, packed: one compressed row per scan. Immutable |

Only rows of coins that never went past the filters are packed. Candidates, analysed coins, rows with a trading
pair and the last row of every coin stay where they are. The packed copy is read back and compared with the
original before the originals are removed, in the same transaction; the scan's page shows both.

## 0.27.0 tables (migration 0015)

| Table | Purpose |
|---|---|
| `market_pictures` | The latest networks, sectors, ETH/BTC, futures and token contracts, one row per kind, replaced at each refresh; since 0.29 also `race` (two rules on virtual money) and `truth` (result of each published signal). Market data only. `retrieved_at` stays when a refresh fails, so old figures keep their own time |
| `wallets` | Watched addresses, one row each; the address, its name and what it held are encrypted (`EncryptedJSON`). Never a private key |

## 0.32.0 (migration 0016)

| Table | Purpose |
|---|---|
| `reminders` | The owner's reminders: when, how often, and `data` (`EncryptedJSON`: the words, whether they may leave the app). `told_at` and the next `due_at` are written after the notification: if that fails, the next minute tries again, and the key of the notification keeps it from being told twice |

`agent_messages.secret_meta` (`EncryptedJSON`) takes the links and next questions of private answers; the plain ones of earlier versions
are moved there when the app starts.

## 0.33.0 (migration 0017)

| Table | Purpose |
|---|---|
| `waits` | A day of waiting before a purchase; `data` (`EncryptedJSON`): amount, price at the start, the change after a day. A change nobody could measure ends as `unknown` |
| `monthly_plans` | One row per owner; `data` (`EncryptedJSON`): amount, share of Bitcoin, day. `told_month` keeps the reminder to one a month |
| `proof_documents` | Papers of purchases. `content` (`EncryptedText`) is the file, read only when it is asked for; `data` (`EncryptedJSON`): name, kind, the transactions it covers |

No table for the phone (0.45): the GitHub key and the key of the lock are the encrypted row `phone_link` of `provider_secrets`, what waits for the
owner's yes is the row `phone_inbox`, and what is known about each phone (last look, answered entries) the setting `phone_link`.

The key pair of Revolut X is in `provider_secrets` (encrypted). `ref` in a transaction's encrypted data is the exchange's order, so that
the same order is not counted twice.
