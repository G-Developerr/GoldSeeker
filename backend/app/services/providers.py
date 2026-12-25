"""Registry of external data/AI providers and their cost class.

`paid=True` providers are locked by Rule #1: they can only be used when the owner
has approved a monthly budget (see spend_guard) AND configured an API key.
Phase 2+ adapters register here under the same key they report health with.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderInfo:
    key: str
    name: str
    category: str  # market | onchain | fundamentals | derivatives | news | ai
    paid: bool
    phase: int
    docs_url: str
    notes: str = ""


PROVIDERS: tuple[ProviderInfo, ...] = (
    # Free / public sources (default)
    ProviderInfo("coingecko_demo", "CoinGecko (free Demo API)", "market", False, 2,
                 "https://docs.coingecko.com/", "Free tier with rate limits."),
    ProviderInfo("binance_public", "Binance public market data", "market", False, 2,
                 "https://developers.binance.com/docs/binance-spot-api-docs"),
    ProviderInfo("kraken_public", "Kraken public market data", "market", False, 2,
                 "https://docs.kraken.com/api/"),
    ProviderInfo("cryptocom_public", "Crypto.com Exchange public data", "market", False, 2,
                 "https://exchange-docs.crypto.com/", "Listings only."),
    ProviderInfo("revolut_x_public", "Revolut X public data", "market", False, 2,
                 "https://developer.revolut.com/docs/x-api/", "Listings only. No key."),
    ProviderInfo("binance_data_archive", "Binance historical data archive", "market", False, 6,
                 "https://data.binance.vision/", "Bulk historical candles for backtesting."),
    ProviderInfo("defillama", "DeFiLlama", "fundamentals", False, 3,
                 "https://defillama.com/docs/api"),
    ProviderInfo("github_public", "GitHub public API", "fundamentals", False, 3,
                 "https://docs.github.com/rest", "Developer activity."),
    ProviderInfo("etherscan_free", "Etherscan (free tier)", "onchain", False, 3,
                 "https://docs.etherscan.io/"),
    ProviderInfo("kraken_futures", "Kraken Futures public data", "derivatives", False, 3,
                 "https://docs.kraken.com/api/", "Funding and open positions. Read only."),
    ProviderInfo("binance_futures", "Binance Futures public data", "derivatives", False, 3,
                 "https://developers.binance.com/docs/derivatives/", "Funding. Read only."),
    ProviderInfo("ethplorer", "Ethplorer (public key)", "onchain", False, 3,
                 "https://github.com/EverexIO/Ethplorer/wiki", "Only for addresses the owner watches."),
    ProviderInfo("solana_rpc", "Solana public RPC", "onchain", False, 3,
                 "https://solana.com/docs/rpc", "Only for addresses the owner watches."),
    ProviderInfo("mempool_space", "mempool.space", "onchain", False, 3,
                 "https://mempool.space/docs/api", "Only for addresses the owner watches."),
    ProviderInfo("rss_news", "Official RSS feeds", "news", False, 3, ""),
    ProviderInfo("ollama_local", "Local LLM via Ollama", "ai", False, 2,
                 "https://ollama.com/", "Runs on your machine; needs enough RAM."),
    # Paid — locked unless the owner approves a budget
    ProviderInfo("anthropic", "Claude API", "ai", True, 2, "https://docs.anthropic.com/"),
    ProviderInfo("openai_compatible", "OpenAI-compatible API", "ai", True, 2, ""),
    ProviderInfo("nansen", "Nansen", "onchain", True, 3, "https://docs.nansen.ai/"),
    ProviderInfo("arkham", "Arkham Intelligence", "onchain", True, 3, ""),
    ProviderInfo("glassnode", "Glassnode", "onchain", True, 3, "https://docs.glassnode.com/"),
    ProviderInfo("cryptoquant", "CryptoQuant", "onchain", True, 3, ""),
    ProviderInfo("santiment", "Santiment", "onchain", True, 3, ""),
    ProviderInfo("messari", "Messari", "fundamentals", True, 2, ""),
    ProviderInfo("token_terminal", "Token Terminal", "fundamentals", True, 2, ""),
    ProviderInfo("coinglass", "CoinGlass", "derivatives", True, 3, ""),
)

_BY_KEY = {p.key: p for p in PROVIDERS}


def get_provider(key: str) -> ProviderInfo | None:
    return _BY_KEY.get(key)
