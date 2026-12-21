from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.providers.coingecko import MarketRow
from app.services.filters import FilterConfig, reject_reasons
from app.services.technical import analyse, technical_status
from tests.market_fakes import Coin, FakeMarket

NOW = datetime.now(UTC)
ROW = MarketRow(
    "solana", "SOL", "Solana", 150.0, 8e10, 3e9, 1.0, 3.0, 8.0, -40.0, None, None, None, NOW.isoformat(), 5
)
CFG = FilterConfig()


def test_healthy_asset_passes() -> None:
    assert reject_reasons(ROW, NOW, CFG) == []


def test_filter_reasons() -> None:
    assert "stablecoin" in reject_reasons(replace(ROW, symbol="USDC", name="USDC"), NOW, CFG)
    assert "wrapped_or_derivative" in reject_reasons(
        replace(ROW, symbol="WBTC", name="Wrapped Bitcoin"), NOW, CFG
    )
    assert "market_cap_too_small" in reject_reasons(replace(ROW, market_cap_eur=1e7), NOW, CFG)
    assert "volume_too_low" in reject_reasons(replace(ROW, volume_24h_eur=1e6), NOW, CFG)
    assert "suspicious_volume" in reject_reasons(replace(ROW, volume_24h_eur=2e11), NOW, CFG)
    assert "extreme_24h_move" in reject_reasons(replace(ROW, change_24h_pct=-55.0), NOW, CFG)
    assert reject_reasons(replace(ROW, price_eur=None), NOW, CFG) == ["missing_data"]
    old = (NOW - timedelta(hours=3)).isoformat()
    assert "stale_price" in reject_reasons(replace(ROW, last_updated=old), NOW, CFG)


def _assess(kind: str, days: int = 365):  # type: ignore[no-untyped-def]
    p = FakeMarket([Coin("X", kind, days=days)]).providers()
    return analyse(p.binance.klines("XUSDT", "1d", 365), p.binance.klines("XUSDT", "4h", 200))


def test_technical_statuses() -> None:
    a = _assess("pullback")
    assert technical_status(a) == "WAIT FOR CONFIRMATION"
    assert a.score >= 65 and not a.flags
    assert a.support is not None and a.support < a.price
    assert a.invalidation is not None and a.invalidation < a.price

    hot = _assess("uptrend")
    assert "overbought" in hot.flags and technical_status(hot) == "HOLD / MONITOR"

    pump = _assess("pump")
    assert "pump" in pump.flags and technical_status(pump) == "HIGH RISK"

    down = _assess("downtrend")
    assert "downtrend" in down.flags and technical_status(down) == "AVOID"


def test_insufficient_history_is_never_scored() -> None:
    a = _assess("pullback", days=60)
    assert not a.sufficient_data and a.score == 0
    assert technical_status(a) == "INSUFFICIENT DATA"


def test_phase2_never_assigns_strong_statuses() -> None:
    for kind in ("pullback", "uptrend", "pump", "downtrend", "flat"):
        assert technical_status(_assess(kind)) not in ("STRONG RESEARCH CANDIDATE", "POTENTIAL OPPORTUNITY")


def test_timestamps_must_prove_freshness() -> None:
    assert "bad_timestamp" in reject_reasons(replace(ROW, last_updated=None), NOW, CFG)
    assert "bad_timestamp" in reject_reasons(replace(ROW, last_updated="yesterday"), NOW, CFG)
    naive_fresh = NOW.replace(tzinfo=None).isoformat()  # no timezone: read as UTC
    assert reject_reasons(replace(ROW, last_updated=naive_fresh), NOW, CFG) == []
