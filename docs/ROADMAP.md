# Development roadmap

Each phase ends with: automated tests passing (SQLite + PostgreSQL), lint and
type checks, dependency audit, documentation update, and a pushed commit.
A feature is listed as done only when it is implemented **and** tested.

## Phase 1 — Foundation ✅

- [x] Architecture, database design, security architecture, rulebook (docs/)
- [x] FastAPI backend, PostgreSQL + Alembic migrations (verified up/down)
- [x] Owner setup, login, lockout, rate limiting, sessions, TOTP 2FA, audit log
- [x] AES-256-GCM encryption with key rotation
- [x] Financial profile with draft → approve/reject versioning and diff
- [x] Finance engine and capital protection profiles
- [x] Trading venues (Revolut X active, Revolut app, Crypto.com, Binance, Kraken), fee comparison
- [x] Rule #1 spend guard, budgets, requests, ledger
- [x] GDPR export and financial-data deletion
- [x] Next.js dashboard (Greek), responsive, honest "planned" markers
- [x] Docker Compose stack, encrypted backup/restore scripts (tested)
- [x] GitHub Actions CI (tests, lint, types, build, audits, Docker build, gitleaks)

## Phase 2 — Market intelligence (next)

1. Provider framework: adapter interface, timestamps, rate-limit tracking,
   caching, outage detection, response validation, `provider_status` table.
2. Free adapters: CoinGecko (Demo), Binance public, Kraken public, Revolut X
   public market data (if available), DeFiLlama, GitHub, RSS.
3. Historical candles from the Binance data archive (incl. delisted pairs to
   avoid survivorship bias) into TimescaleDB/PostgreSQL.
4. Asset universe + per-venue listings (only buyable assets are recommended).
5. Deterministic technical analysis (RSI, MACD, EMA 20/50/100/200, Bollinger,
   ATR, support/resistance, multi-timeframe) with unit tests on known series.
6. Scam/liquidity filters (volume, depth, holder concentration where available).
7. LLM interface + local Ollama provider; agents A (market), B (fundamentals),
   D (technical), F (risk) with structured outputs and citations.
8. Signal ledger starts recording from the first research run.

## Phase 3 — Smart money

Public explorers (Etherscan-compatible, Solana RPC), exchange flow heuristics,
transfer vs purchase classification, holder concentration. Paid sources
(Nansen, Arkham, Glassnode, CryptoQuant, Santiment) as locked adapters.

## Phase 4 — Investment intelligence

Scoring model with configurable weights and risk vetoes, agent G (position
sizing with venue fees), agent H (validator with veto), scenario simulation
(€50…€1,000 and custom), portfolio, Opportunity Fund, correlation limits.

## Phase 5 — Automation

Persistent scheduler, 3-hour cycle with job locking and restart recovery, daily
report with diff vs previous report, Telegram/email/in-app notifications with
deduplication, quiet hours.

## Phase 6 — Learning

Immutable signal ledger outcomes (1/7/30/90/180 days), MAE/MFE, benchmarks
(BTC, ETH, cash), walk-forward backtesting lab, paper trading, Brier score and
calibration curves.

## Phase 7 — ERP completion

Historical reports, system health (provider freshness, job failures, AI cost),
scheduled encrypted backups, restore drill.

## Phase 8 — Distribution

Desktop wrapper, Windows/macOS/Linux builds, GitHub releases, upgrade guide.
