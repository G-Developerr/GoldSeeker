# Integrations and API requirements

Status legend: **free** = usable at €0 (default); **paid** = locked by Rule #1
until the owner approves a monthly budget *and* adds an API key.
No integration is active in Phase 1; adapters arrive from Phase 2.

| Provider | Category | Cost | Key needed | Phase | Notes |
|---|---|---|---|---|---|
| CoinGecko Demo API | market data | free | free key | 2 | Rate-limited; good for the asset universe and metadata |
| Binance public REST | market data | free | no | 2 | Prices, 24h tickers, order-book depth, klines |
| Binance data archive (data.binance.vision) | history | free | no | 2 | Bulk candles for backtesting |
| Kraken public REST | market data | free | no | 2 | Cross-check prices, EUR pairs |
| DeFiLlama | fundamentals | free | no | 2 | TVL, fees, revenue, chains |
| GitHub REST | development activity | free | optional token | 2 | Commits, contributors, releases |
| Official RSS / blogs | news | free | no | 2 | Treated as untrusted data |
| Etherscan-compatible explorers | on-chain | free tier | free key | 3 | Transfers, holders |
| Solana public RPC | on-chain | free (rate-limited) | no | 3 | |
| Ollama (local LLM) | AI | free | no | 2 | Needs enough RAM on the host |
| Claude API / OpenAI-compatible | AI | paid | yes | 2 | Locked by Rule #1 |
| Nansen, Arkham, Glassnode, CryptoQuant, Santiment | smart money / on-chain | paid | yes | 3 | Locked by Rule #1 |
| Messari, Token Terminal, Artemis | fundamentals | paid | yes | 2–4 | Locked by Rule #1 |
| CoinGlass | derivatives | paid | yes | 3 | Funding, OI, liquidations |
| Telegram Bot API | notifications | free | bot token | 5 | Create via @BotFather |
| SMTP | notifications | depends | credentials | 5 | |
| X / Reddit APIs | social | paid or restricted | yes | 2+ | Only where terms allow; no scraping of restricted services |

## Adapter contract (Phase 2)

Every adapter will: declare `paid`, rate limits and terms; stamp data with
source and retrieval time; validate responses against schemas; cache with
explicit freshness; report outages to `provider_status`; never bypass access
controls; and call `spend_guard.authorize_spend` before any billable request.

## Trading venues

Venue fee schedules are seeded from public pages and stored as *unverified*
until the owner confirms them:

* Revolut X — maker 0 %, taker 0.09 % (public schedule)
* Revolut app (Standard) — about 1.49 % per trade plus a minimum fee (varies by country)
* Crypto.com, Binance, Kraken — fees unknown until entered by the owner

GoldSeeker never places orders. Any future exchange connection must use
read-only keys first and must never request withdrawal permissions.
