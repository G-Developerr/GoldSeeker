# ruff: noqa: E501
"""0.28: the owner's own coins are analysed in every scan, without touching the rule."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import (
    AssetAssessment,
    NewsItem,
    ResearchCycle,
    SignalLedgerEntry,
    User,
    Wallet,
    WatchlistItem,
)
from app.services import own_coins, plain, research
from app.services.venues import seed_venues
from tests.market_fakes import Coin, FakeMarket, default_coins
from tests.test_benchmark import lately as real
from tests.test_phase6 import _user


def follow(db: Session, u: User, symbol: str) -> None:
    db.add(WatchlistItem(user_id=u.id, coingecko_id=symbol.lower(), symbol=symbol, name=symbol.title()))
    db.commit()


def scan(db: Session, fm: FakeMarket, **cfg) -> tuple[ResearchCycle, dict[str, AssetAssessment]]:  # type: ignore[no-untyped-def]
    p = fm.providers()
    try:
        c = research.run_cycle(db, p, cfg=research.CycleConfig(**cfg))
    finally:
        p.close()
    return c, {a.symbol: a for a in db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == c.id))}


def crowd() -> list[Coin]:
    return [Coin("BTC", "uptrend", 1.5e12, 3e10)] + [Coin(f"C{i}", "pullback", 1e9 + i, 1e8 + i * 1e6) for i in range(6)]


def test_bought_coins_come_first_then_wallets_then_the_watchlist(db: Session) -> None:
    u = _user(db)
    follow(db, u, "SOL")
    real(db, u, "buy", 1, "1", "10", "cardano", "ADA")
    db.add(WatchlistItem(user_id=u.id, coingecko_id="cardano", symbol="ADA", name="Cardano"))
    db.add(Wallet(user_id=u.id, network="ethereum", data={"address": "0x0", "label": "w", "coins": {"ethereum": "1"}}))
    db.commit()
    got = own_coins.of_user(db, u)
    assert [c.kinds for c in got] == [["real", "watch"], ["wallet"], ["watch"]]
    assert got[0].name == "Cardano" and own_coins.to_analyse(db) == ["cardano", "ethereum", "sol"]


def test_a_followed_coin_below_the_cap_is_analysed_and_changes_nothing_else(db: Session) -> None:
    seed_venues(db)
    before, plain_rows = scan(db, FakeMarket(crowd()), max_deep=4)
    assert plain_rows["C0"].reasons == ["below_analysis_cap"] and plain_rows["C0"].technical is None
    follow(db, _user(db), "C0")
    after, rows = scan(db, FakeMarket(crowd()), max_deep=4)
    a = rows["C0"]
    assert a.stage == "filtered" and a.reasons and a.reasons[0] == research.OWN
    assert a.technical and a.technical["invalidation_eur"] and a.technical_score is not None
    assert a.composite_score is not None and a.evaluation and a.evaluation["status_reason"] == "followed"
    assert a.technical["spread_pct"] is not None
    # Same funnel, same candidates, same climate as without it.
    assert (after.analysed, after.passed_filters, after.candidates) == (before.analysed, before.passed_filters, before.candidates)
    assert after.market["breadth_pct"] == before.market["breadth_pct"] and after.market["flow"] == before.market["flow"]
    signals = db.scalars(select(SignalLedgerEntry.symbol).where(SignalLedgerEntry.cycle_id == after.id)).all()
    assert "C0" not in signals
    assert "δικό σου" in plain.glance(a)[0]["text"] and len(plain.glance(a)) > 1


def test_a_small_coin_outside_the_market_list_is_fetched_with_its_faults(db: Session) -> None:
    seed_venues(db)
    follow(db, _user(db), "TINY")
    fm = FakeMarket(crowd())
    tiny = Coin("TINY", "uptrend", 2e6, 1e4)
    fm.unlisted = [tiny]
    c, rows = scan(db, fm)
    assert c.universe_size == 7  # the market list itself is as before
    # The fake exchange has no pair for it: said so, with the reasons it would not be a candidate.
    assert {"market_cap_too_small", "volume_too_low", "no_candle_source"} <= set(rows["TINY"].reasons)
    assert rows["TINY"].price_eur

    fm = FakeMarket([*crowd(), tiny])
    _, rows = scan(db, fm)
    assert rows["TINY"].reasons[:2] == [research.OWN, "market_cap_too_small"] and rows["TINY"].technical_score is not None
    assert "Δεν πέρασε τα φίλτρα" in plain.glance(rows["TINY"])[0]["text"]


def test_a_missing_answer_for_own_coins_does_not_stop_the_scan(db: Session, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.providers.base import ProviderError
    from app.providers.coingecko import CoinGecko

    seed_venues(db)
    follow(db, _user(db), "GONE")
    whole = CoinGecko.markets

    def markets(self, pages=1, per_page=250, ids=None, sector=None):  # type: ignore[no-untyped-def]
        if ids:
            raise ProviderError("busy")
        return whole(self, pages, per_page, ids, sector)

    monkeypatch.setattr(CoinGecko, "markets", markets)
    c, _ = scan(db, FakeMarket(crowd()))
    assert c.status == "partial" and any(w.startswith("own_coins_unavailable") for w in c.data_warnings)


def test_followed_coins_are_never_upgraded_only_made_more_careful(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    for s in ("BTC", "DOWN", "USDT"):
        follow(db, u, s)
    _, rows = scan(db, FakeMarket(default_coins(), spreads={"DOWNUSDT": 2.0}))
    assert rows["BTC"].status == "HOLD / MONITOR" and rows["BTC"].evaluation["status"] == "HOLD / MONITOR"
    assert "technical_high_risk" not in rows["DOWN"].evaluation["vetoes"]
    assert rows["DOWN"].status == "HIGH RISK" and "wide_spread" in rows["DOWN"].evaluation["vetoes"]
    assert rows["USDT"].technical is None  # nothing to analyse in a stablecoin


def test_a_downtrend_stays_avoid_and_another_coins_hack_is_only_a_warning(db: Session) -> None:
    seed_venues(db)
    follow(db, _user(db), "DOWN")
    now = utcnow()
    db.add(NewsItem(source="coindesk", url="https://x/1", title="Other bridge hacked", summary="DOWN was listed there", published_at=now, fetched_at=now, symbols=["DOWN"], flags=["hack"]))
    db.commit()
    _, rows = scan(db, FakeMarket(default_coins()))
    assert rows["DOWN"].status == "AVOID" and rows["DOWN"].evaluation["vetoes"] == []
    assert "news_hack" in rows["DOWN"].evaluation["warnings"]
    db.add(NewsItem(source="coindesk", url="https://x/2", title="DOWN network hacked", published_at=now, fetched_at=now, symbols=["DOWN"], flags=["hack"]))
    db.commit()
    _, rows = scan(db, FakeMarket(default_coins()))
    assert rows["DOWN"].status == "HIGH RISK" and rows["DOWN"].evaluation["vetoes"] == ["critical_news:hack"]
