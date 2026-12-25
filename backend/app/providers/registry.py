"""Builds the provider set used by a research cycle and records provider health."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.db import session_factory, utcnow
from app.models import ProviderStatus
from app.providers.binance import Binance
from app.providers.coingecko import CoinGecko
from app.providers.listings import CryptoCom, Kraken, RevolutXMarket


def record_status(provider_key: str, ok: bool, error: str | None, latency_ms: float) -> None:
    """Persist provider health in its own short transaction (safe from worker threads)."""
    try:
        _record(provider_key, ok, error, latency_ms)
    except IntegrityError:  # two threads created the row at once: the second one retries
        _record(provider_key, ok, error, latency_ms)


def _record(provider_key: str, ok: bool, error: str | None, latency_ms: float) -> None:
    with session_factory()() as db:
        st = db.get(ProviderStatus, provider_key)
        if st is None:
            st = ProviderStatus(
                provider_key=provider_key, consecutive_failures=0, total_calls=0, total_failures=0
            )
            db.add(st)
        st.total_calls += 1
        st.last_latency_ms = round(latency_ms, 1)
        if ok:
            st.last_success_at = utcnow()
            st.consecutive_failures = 0
        else:
            st.last_failure_at = utcnow()
            st.last_error = (error or "error")[:255]
            st.consecutive_failures += 1
            st.total_failures += 1
        db.commit()


@dataclass
class Providers:
    coingecko: CoinGecko
    binance: Binance
    kraken: Kraken
    cryptocom: CryptoCom
    revolut_x: RevolutXMarket

    def close(self) -> None:
        for p in (self.coingecko, self.binance, self.kraken, self.cryptocom, self.revolut_x):
            p.close()


def default_providers() -> Providers:
    s = get_settings()
    return Providers(
        coingecko=CoinGecko(api_key=s.coingecko_api_key or None, on_status=record_status),
        binance=Binance(on_status=record_status),
        kraken=Kraken(on_status=record_status),
        cryptocom=CryptoCom(on_status=record_status),
        revolut_x=RevolutXMarket(on_status=record_status),
    )
