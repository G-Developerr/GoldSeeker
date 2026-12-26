"""Universe filters (funnel stage 2). Each rejection carries machine-readable reasons."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.providers.coingecko import MarketRow

STABLECOINS = {
    "USDT",
    "USDC",
    "DAI",
    "FDUSD",
    "TUSD",
    "USDE",
    "USDS",
    "PYUSD",
    "USDD",
    "FRAX",
    "LUSD",
    "GUSD",
    "USDP",
    "EURC",
    "EURS",
    "EURT",
    "BUSD",
    "USD1",
    "RLUSD",
    "USDX",
    "SUSD",
    "CRVUSD",
    "GHO",
    "USDB",
    "USD0",
    "XAUT",
    "PAXG",  # gold-backed tokens track gold, not crypto
}
DERIVATIVE_NAME = re.compile(
    r"\b(wrapped|bridged|staked|liquid staking|restaked|wormhole|binance-peg)\b", re.I
)
DERIVATIVE_SYMBOL = re.compile(
    r"^(W(BTC|ETH|BNB|SOL|AVAX|MATIC|TRX|BETH|EETH)|STETH|WSTETH|RETH|CBETH|"
    r"WEETH|EZETH|METH|JITOSOL|MSOL|BNSOL|CBBTC|LBTC|SOLVBTC|BTCB|TBTC|STSOL)$"
)
STABLE_NAME = re.compile(r"\b(usd|dollar|euro|stables?|stablecoin)\b", re.I)


def is_stable(symbol: str) -> bool:
    return symbol.upper() in STABLECOINS


@dataclass(frozen=True)
class FilterConfig:
    min_market_cap_eur: float = 50_000_000
    min_volume_24h_eur: float = 5_000_000
    min_volume_to_mcap: float = 0.002  # below: illiquid relative to size
    max_volume_to_mcap: float = 1.5  # above: possible wash trading / manipulation
    max_abs_change_24h_pct: float = 40
    max_data_age_minutes: int = 60


def reject_reasons(row: MarketRow, retrieved_at: datetime, cfg: FilterConfig) -> list[str]:
    reasons: list[str] = []
    if row.symbol in STABLECOINS or (
        STABLE_NAME.search(row.name) and row.change_30d_pct is not None and abs(row.change_30d_pct) < 2
    ):
        reasons.append("stablecoin")
    if DERIVATIVE_NAME.search(row.name) or DERIVATIVE_SYMBOL.match(row.symbol):
        reasons.append("wrapped_or_derivative")
    if row.price_eur is None or row.market_cap_eur is None or row.volume_24h_eur is None:
        reasons.append("missing_data")
        return reasons
    if row.market_cap_eur < cfg.min_market_cap_eur:
        reasons.append("market_cap_too_small")
    if row.volume_24h_eur < cfg.min_volume_24h_eur:
        reasons.append("volume_too_low")
    if row.market_cap_eur > 0:
        ratio = row.volume_24h_eur / row.market_cap_eur
        if ratio < cfg.min_volume_to_mcap:
            reasons.append("illiquid_for_size")
        if ratio > cfg.max_volume_to_mcap:
            reasons.append("suspicious_volume")
    if row.change_24h_pct is not None and abs(row.change_24h_pct) > cfg.max_abs_change_24h_pct:
        reasons.append("extreme_24h_move")
    # Freshness must be provable: a missing or unreadable timestamp is not "fresh".
    try:
        updated = datetime.fromisoformat((row.last_updated or "").replace("Z", "+00:00"))
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        if retrieved_at - updated > timedelta(minutes=cfg.max_data_age_minutes):
            reasons.append("stale_price")
    except (ValueError, TypeError):
        reasons.append("bad_timestamp")
    return reasons


REASON_EL = {
    "stablecoin": "Stablecoin (δεν είναι επένδυση ανάπτυξης)",
    "wrapped_or_derivative": "Wrapped/staked παράγωγο άλλου νομίσματος",
    "missing_data": "Λείπουν δεδομένα τιμής/όγκου/κεφαλαιοποίησης",
    "market_cap_too_small": "Πολύ μικρή κεφαλαιοποίηση",
    "volume_too_low": "Πολύ χαμηλός όγκος συναλλαγών",
    "illiquid_for_size": "Χαμηλή ρευστότητα για το μέγεθός του",
    "suspicious_volume": "Ύποπτα υψηλός όγκος (πιθανό wash trading)",
    "extreme_24h_move": "Ακραία κίνηση 24 ωρών",
    "stale_price": "Παλιά τιμή",
    "bad_timestamp": "Μη έγκυρη χρονοσφραγίδα",
    "not_on_venue": "Δεν διατίθεται στην πλατφόρμα αγοράς σου",
    "no_candle_source": "Δεν βρέθηκε ιστορικό τιμών",
    "candles_unavailable": "Αποτυχία λήψης ιστορικού τιμών",
    "below_analysis_cap": "Εκτός ορίου βαθιάς ανάλυσης (χαμηλότερος όγκος)",
    "own_coin": "Δικό σου νόμισμα: αναλύθηκε για να το παρακολουθείς, έξω από τα σήματα",
    "wide_spread": "Μεγάλο spread στο βιβλίο εντολών",
    "price_mismatch": "Η τιμή δεν ταιριάζει μεταξύ πηγών (πιθανώς άλλο νόμισμα με το ίδιο σύμβολο)",
    "pegged_price": "Σταθερή τιμή: συμπεριφέρεται σαν stablecoin",
    "below_risk_off_threshold": "Πτωτική αγορά: χρειάζεται τεχνικό σκορ ≥ 75",  # cycles before 0.9.0
    "btc_below_ema200": "Το Bitcoin έκλεισε κάτω από τον μέσο όρο των 200 ημερών: κανένα νέο σήμα",
    "btc_trend_unknown": "Άγνωστη τάση του Bitcoin: κανένα νέο σήμα μέχρι να υπάρξουν δεδομένα",
    "listing_sync_failed": "Αποτυχία ενημέρωσης λίστας νομισμάτων",
    "fx_unavailable": "Άγνωστη ισοτιμία: τα επίπεδα δεν μετατράπηκαν σε ευρώ",
    "risk_veto": "Σοβαρό ρίσκο στον έλεγχο πολλών παραγόντων (δες την αξιολόγηση)",
    "below_candidate_cap": "Εκτός ορίου υποψηφίων (υπήρχαν καλύτερα)",
    "spread_unknown": "Δεν ελέγχθηκε η ρευστότητα (το βιβλίο εντολών δεν απάντησε)",
    "empty_order_book": "Άδειο βιβλίο εντολών (καμία προσφορά αγοράς ή πώλησης)",
    "overbought": "Υπεραγορασμένο (RSI > 75)",
    "pump": "Απότομη άνοδος",
    "overextended": "Πολύ πάνω από τον EMA50",
    "downtrend": "Πτωτική τάση",
    "extreme_volatility": "Ακραία μεταβλητότητα",
}
