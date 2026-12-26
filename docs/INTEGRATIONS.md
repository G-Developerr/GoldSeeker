# Integrations and API requirements

Status legend: **free** = usable at €0 (default); **paid** = locked by Rule #1
until the owner approves a monthly budget *and* adds an API key.
Active since Phase 2: CoinGecko, Binance public data, Kraken and Crypto.com listings.
Active since Phase 3: DeFiLlama, GitHub (no token: 60 requests/hour), RSS feeds of CoinDesk,
Cointelegraph, Decrypt and the Ethereum Foundation blog. All free, no key needed.
Health is shown on the Data Sources page.

| Provider | Category | Cost | Key needed | Phase | Notes |
|---|---|---|---|---|---|
| CoinGecko Demo API | market data | free | free key | 2 | Rate-limited; the asset universe, metadata and (0.27) the sectors, asked slowly so that a scan is not held up |
| Binance public REST | market data | free | no | 2 | Prices, 24h tickers, order-book depth, klines (also taker buys and number of trades, for Smart Money) |
| Binance data archive (data.binance.vision) | history | free | no | 6 | Bulk candles for backtesting |
| Kraken public REST | market data | free | no | 2 | Listings (EUR/USD/USDT pairs) |
| Crypto.com Exchange public REST | market data | free | no | 2 | Listings |
| Revolut X / Revolut app | venue | free | — | 2 | No public listing endpoint used: the owner enters the coin list |
| DeFiLlama | fundamentals | free | no | 3 | TVL, fees, revenue, chains, known breaches (`/hacks`) and (0.27) value, DEX volume and fees per network; the protocol lists (~20 MB) are cached for 12 h |
| GitHub REST | development activity | free | no | 3 | Last push, weekly commits, stars; only for coins whose CoinGecko page names a repository |
| GitHub Issues | requests to the developer | free | optional fine-grained key | 0.18 | Only what the owner sends, from the page "Αιτήματα βελτίωσης" or from the chat; without a key GitHub's own form opens filled in |
| GitHub REST, a private repository of the owner | locked copy for the phone | free | fine-grained key, Contents: read and write on that repository only | 0.45 | Off until the owner turns it on. One file per branch, no history. The phone asks the same address |
| GitHub Pages, a public repository | the program for the phone | free | no | 0.45 | Files only, no data. The same repository keeps a public copy of the news feeds and futures prices, which a browser may not ask directly (`phone/mirror.py`, every half hour) |
| Official RSS / blogs | news | free | no | 3 | Treated as untrusted data |
| Etherscan-compatible explorers | on-chain | free tier | free key | 3 | Transfers, holders |
| Solana public RPC | on-chain | free (rate-limited) | no | 0.27 | Balance and tokens of a watched address |
| Ethplorer | on-chain | free | public key `freekey` | 0.27 | Balance and tokens of a watched Ethereum address |
| mempool.space | on-chain | free | no | 0.27 | Balance of a watched Bitcoin address |
| Kraken Futures, Binance Futures (public) | derivatives | free | no | 0.27 | Funding and open positions, every 3 hours. Binance does not answer in some countries; the other is then used alone |
| Ollama (local LLM) | AI | free | no | 2 | Needs enough RAM on the host |
| Claude API (Anthropic) | AI | paid per use | yes (Console API key) | 0.4 | Assistant chat only. Needs an API key saved in the app **and** an approved monthly budget for `anthropic`; every call reserves its worst-case cost first (`guarded_spend`) and records the real cost (`record_spend`). Model `claude-opus-5-5`, fallback `claude-opus-4-8` on refusal; priced conservatively (highest rate of both, USD = EUR). A claude.ai subscription cannot be used by apps |
| OpenAI-compatible | AI | paid | yes | 2 | Locked by Rule #1 |
| Nansen, Arkham, Glassnode, CryptoQuant, Santiment | smart money / on-chain | paid | yes | 3 | Locked by Rule #1 |
| Messari, Token Terminal, Artemis | fundamentals | paid | yes | 2–4 | Locked by Rule #1 |
| CoinGlass | derivatives | paid | yes | 3 | Funding, OI, liquidations |
| Telegram Bot API | notifications | free | bot token | 5 | Create via @BotFather |
| Web Push (Apple, Google, Mozilla, Microsoft) | notifications | free | made by the app itself | 0.19.0 | On the phone; iOS 16.4+ and only from the Home Screen icon |
| SMTP | notifications | depends | credentials | 5 | |
| X / Reddit APIs | social | paid or restricted | yes | 2+ | Only where terms allow; no scraping of restricted services |

## Adapter contract

Every adapter (`backend/app/providers/`) subclasses `HttpProvider`, which:
throttles requests client-side (CoinGecko 0.4/s, Binance 8/s, Kraken 1/s);
retries timeouts, 429/418 and 5xx with exponential backoff and honours
`Retry-After`; never retries other 4xx; validates payload shape and raises
`ProviderDataError` instead of returning junk; stamps data with the retrieval
time; and reports every call to `provider_status`. While a person waits for a page (`providers/base.py`, `hurry`) it
tries once more at most, with short timeouts, and does not ask a source again for 15 seconds after it stayed silent;
the background cycles are not affected. Paid adapters must also call
`spend_guard.authorize_spend` before any billable request.

Network hosts used: `api.coingecko.com`, `data-api.binance.vision`,
`api.kraken.com`, `api.crypto.com`, `revx.revolut.com`, `api.llama.fi`, `futures.kraken.com`, `fapi.binance.com`; for watched
addresses only `api.ethplorer.io`, `api.mainnet-beta.solana.com`, `mempool.space`. Optional: a free CoinGecko Demo key in
`GOLDSEEKER_COINGECKO_API_KEY`.

## Trading venues

Venue fee schedules are seeded from public pages and stored as *unverified*
until the owner confirms them:

* Revolut X — maker 0 %, taker 0.09 % (public schedule)
* Revolut app (Standard) — about 1.49 % per trade plus a minimum fee (varies by country)
* Crypto.com, Binance, Kraken — fees unknown until entered by the owner

GoldSeeker never places orders. Any future exchange connection must use
read-only keys first and must never request withdrawal permissions.
