from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetAssessment, ResearchCycle, SignalLedgerEntry, Venue
from app.models.market import ImmutableRecordError
from app.services import listings, research, scheduler
from app.services.venues import activate, seed_venues, set_enabled
from tests.market_fakes import Coin, FakeMarket, default_coins


@pytest.fixture
def seeded(db: Session) -> Session:
    """The active platform is the simple Revolut app: it publishes no list of coins, so the owner gives it."""
    seed_venues(db)
    activate(db, "revolut_app", None)  # type: ignore[arg-type]
    set_enabled(db, "revolut_x", False, None)  # type: ignore[arg-type]
    return db


def _run(db: Session, fm: FakeMarket, **cfg) -> ResearchCycle:  # type: ignore[no-untyped-def]
    p = fm.providers()
    try:
        return research.run_cycle(db, p, cfg=research.CycleConfig(**cfg))
    finally:
        p.close()


def _assets(db: Session, cycle: ResearchCycle) -> dict[str, AssetAssessment]:
    rows = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id)).all()
    return {a.symbol: a for a in rows}


def test_full_cycle_with_unknown_venue_listings(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins()))
    assert c.status == "completed"  # the list of the Revolut app is unknown -> data warning, not a guess
    assert any(w.startswith("venue_listing_unknown:revolut_app") for w in c.data_warnings)
    assert c.universe_size == 11
    a = _assets(seeded, c)
    assert len(a) == 11  # every asset's outcome is recorded
    assert a["USDT"].reasons == ["stablecoin"]
    assert "wrapped_or_derivative" in a["WBTC"].reasons
    assert "market_cap_too_small" in a["TINY"].reasons
    assert a["NOBN"].reasons == ["no_candle_source"]
    assert a["NEWC"].status == "INSUFFICIENT DATA"
    assert a["DOWN"].status == "AVOID"
    assert a["PUMP"].status == "HIGH RISK" or "extreme_24h_move" in a["PUMP"].reasons
    assert a["BTC"].status == "HOLD / MONITOR"  # overbought: no chasing
    cands = sorted((x for x in a.values() if x.stage == "candidate"), key=lambda x: x.rank_in_cycle or 0)
    assert {x.symbol for x in cands} == {"SOL", "ADA"}
    assert all(x.status == "WAIT FOR CONFIRMATION" and x.venue_available is None for x in cands)
    assert all(x.data_quality is not None and x.data_quality <= 70 for x in cands)  # unknown venue lowers it
    assert c.candidates == 2
    ledger = seeded.scalars(select(SignalLedgerEntry)).all()
    assert {e.symbol for e in ledger} == {"SOL", "ADA"}
    assert all(e.venue_key == "revolut_app" and e.price_eur_at_publication > 0 for e in ledger)
    assert c.market["regime"] in ("risk_on", "neutral")
    assert c.market["btc_dominance_pct"] == 56.4
    assert "Υποψήφια" in (c.summary_text or "") and "δεν είναι πρόταση αγοράς" in (c.summary_text or "")
    assert c.summary_source == "deterministic"


def test_owner_listing_restricts_to_buyable_assets(seeded: Session) -> None:
    listings.set_owner_listings(seeded, "revolut_app", "btc, eth, ada", user_id=None)  # type: ignore[arg-type]
    c = _run(seeded, FakeMarket(default_coins()))
    assert c.status == "completed" and c.data_warnings == []
    a = _assets(seeded, c)
    assert "not_on_venue" in a["SOL"].reasons and a["SOL"].venue_available is False
    assert a["BTC"].stage == "analysed"  # always analysed for the market regime
    assert [x.symbol for x in a.values() if x.stage == "candidate"] == ["ADA"]
    assert a["ADA"].venue_available is True and a["ADA"].data_quality == 100


def test_zero_candidates_is_a_valid_result(seeded: Session) -> None:
    coins = [Coin("BTC", "uptrend", 1.5e12, 3e10), Coin("DOWN", "downtrend")]
    c = _run(seeded, FakeMarket(coins))
    assert c.candidates == 0
    assert "κράτα μετρητά" in (c.summary_text or "")
    assert seeded.scalars(select(SignalLedgerEntry)).all() == []


def test_universe_failure_fails_openly(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), fail={"coingecko"}))
    assert c.status == "failed" and "δεν φορτώθηκε" in (c.error or "")
    assert c.finished_at is not None
    assert seeded.scalars(select(AssetAssessment)).all() == []


def test_partial_sources_degrade_but_do_not_invent(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), fail={"global", "klines:ADAUSDT"}))
    assert c.status == "partial"
    assert any(w.startswith("global_market_unavailable") for w in c.data_warnings)
    assert "btc_dominance_pct" not in c.market
    a = _assets(seeded, c)
    assert a["ADA"].reasons == ["candles_unavailable"] and a["ADA"].technical is None


def test_binance_down_means_no_analysis(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), fail={"binance"}))
    assert c.status == "partial" and c.analysed == 0 and c.candidates == 0
    assert c.market["regime"] == "unknown"


def test_wide_spread_blocks_candidate(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), spreads={"SOLUSDT": 1.2}))
    a = _assets(seeded, c)
    assert a["SOL"].status == "HIGH RISK" and "wide_spread" in a["SOL"].reasons
    assert [x.symbol for x in a.values() if x.stage == "candidate"] == ["ADA"]


def test_caps_on_analysis_and_candidates(seeded: Session) -> None:
    coins = [Coin("BTC", "uptrend", 1.5e12, 3e10)] + [
        Coin(f"C{i}", "pullback", 1e9 + i, 1e8 + i * 1e6) for i in range(6)
    ]
    c = _run(seeded, FakeMarket(coins), max_deep=4, max_candidates=2)
    a = _assets(seeded, c)
    assert c.analysed == 4 and c.candidates == 2
    assert sum(1 for x in a.values() if x.reasons == ["below_analysis_cap"]) == 3
    assert "C0" not in {x.symbol for x in a.values() if x.stage == "candidate"}  # lowest volume cut first


def test_cycle_lock_and_stale_release(seeded: Session) -> None:
    c = research.start_cycle(seeded, "manual")
    with pytest.raises(research.CycleAlreadyRunning):
        research.start_cycle(seeded, "manual")
    c.heartbeat_at = utcnow() - timedelta(minutes=31)
    seeded.commit()
    c2 = research.start_cycle(seeded, "scheduled")
    seeded.refresh(c)
    assert c.status == "failed" and "Διακόπηκε" in (c.error or "")
    assert c2.status == "running"


def test_records_are_immutable(seeded: Session) -> None:
    _run(seeded, FakeMarket(default_coins()))
    entry = seeded.scalars(select(SignalLedgerEntry)).first()
    assert entry is not None
    entry.price_eur_at_publication = 1.0
    with pytest.raises(ImmutableRecordError):
        seeded.commit()
    seeded.rollback()
    with pytest.raises(ImmutableRecordError):
        seeded.delete(entry)
        seeded.commit()
    seeded.rollback()
    asset = seeded.scalars(select(AssetAssessment)).first()
    assert asset is not None
    asset.status = "STRONG RESEARCH CANDIDATE"
    with pytest.raises(ImmutableRecordError):
        seeded.commit()
    seeded.rollback()


def test_llm_narrative_is_optional_and_appended(seeded: Session) -> None:
    from app.ai.llm import LLMResult, LLMUnavailable

    class FakeLLM:
        def complete(self, system: str, user: str) -> LLMResult:
            assert "ΜΟΝΟ τα δεδομένα" in system and "SOL" in user
            return LLMResult(text="Η αγορά είναι ήρεμη.", model="test-model", provider="ollama")

    class DownLLM:
        def complete(self, system: str, user: str) -> LLMResult:
            raise LLMUnavailable("offline")

    p = FakeMarket(default_coins()).providers()
    c = research.run_cycle(seeded, p, llm=FakeLLM())
    assert c.summary_source == "deterministic+ollama:test-model"
    assert "Η αγορά είναι ήρεμη." in (c.summary_text or "")
    c2 = research.run_cycle(seeded, p, llm=DownLLM())
    assert c2.summary_source == "deterministic" and c2.status != "failed"


def test_scheduler_runs_only_when_due(seeded: Session) -> None:
    fm = FakeMarket(default_coins())
    first = scheduler.run_if_due(fm.factory(), lambda: None)
    assert first is not None
    assert scheduler.run_if_due(fm.factory(), lambda: None) is None  # next one in 3 hours
    c = seeded.get(ResearchCycle, first)
    assert c is not None and c.trigger == "scheduled" and c.status in ("completed", "partial")
    assert scheduler.next_run_at(seeded) - c.started_at == timedelta(hours=3)


# ---------------- API ----------------


def _api(owner_client: TestClient, fm: FakeMarket) -> TestClient:
    from app.api import research as research_api
    from app.api import venues as venues_api

    app = owner_client.app
    app.dependency_overrides[research_api.get_runner] = lambda: fm.factory(record=True)  # type: ignore[attr-defined]
    app.dependency_overrides[research_api.get_llm_factory] = lambda: lambda: None  # type: ignore[attr-defined]
    app.dependency_overrides[venues_api.get_listing_providers] = lambda: fm.factory()  # type: ignore[attr-defined]
    return owner_client


def test_research_api_flow(owner_client: TestClient) -> None:
    pairs = [f"{c.symbol}/USD" for c in default_coins()]
    c = _api(owner_client, FakeMarket(default_coins(), revolut_x=pairs))
    assert c.get("/api/research/cycles/latest").json() is None
    assert c.get("/api/market/overview").json() == {"cycle": None, "assets": []}
    r = c.post("/api/research/run")
    assert r.status_code == 200, r.text
    cid = r.json()["cycle_id"]
    latest = c.get("/api/research/cycles/latest").json()
    assert latest["id"] == cid and latest["status"] == "completed"
    assert [x["symbol"] for x in latest["candidates_list"]] in (["SOL", "ADA"], ["ADA", "SOL"])
    reasons = {x["reason"]: x["count"] for x in latest["rejections"]}
    assert reasons["stablecoin"] == 1
    assert any("Stablecoin" in x["label"] for x in latest["rejections"])
    assert len(c.get("/api/research/cycles").json()) == 1
    assert c.get(f"/api/research/cycles/{cid}").json()["id"] == cid
    assert c.get("/api/research/cycles/999").status_code == 404
    assert len(c.get("/api/research/ledger").json()) == 2
    overview = c.get("/api/market/overview").json()
    assert overview["cycle"]["id"] == cid and overview["assets"][0]["symbol"] == "BTC"
    status = {p["key"]: p for p in c.get("/api/providers/status").json()}
    assert status["coingecko_demo"]["in_use"] and status["coingecko_demo"]["total_calls"] >= 2
    assert status["binance_public"]["last_success_at"] is not None
    assert status["anthropic"]["paid"] is True and not status["anthropic"]["in_use"]
    sched = c.get("/api/research/schedule").json()
    assert sched["interval_hours"] == 3 and sched["running_cycle_id"] is None and sched["progress"] is None
    assert c.get("/api/health").json()["research_engine"] == research.ENGINE_VERSION


def test_a_running_scan_tells_how_far_it_is(seeded: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []
    fm = FakeMarket(default_coins())
    real = research.analyse

    def watched(*a):  # type: ignore[no-untyped-def]
        seen.append(next(iter(research._progress.values())))
        return real(*a)

    monkeypatch.setattr(research, "analyse", watched)
    c = _run(seeded, fm)
    assert [p["stage"] for p in seen] == ["candles"] * len(seen) and len(seen) > 1
    pcts = [p["pct"] for p in seen]
    assert pcts == sorted(pcts) and 20 <= pcts[0] < pcts[-1] < 80
    assert "BTC · 1 από" in seen[0]["detail"]
    # over, or failed: nothing is left
    assert research.progress(c.id) is None and research.progress(None) is None
    with pytest.raises(RuntimeError):
        monkeypatch.setattr(research, "analyse", lambda *a: (_ for _ in ()).throw(RuntimeError()))
        _run(seeded, fm)
    assert not research._progress


def test_run_conflict_when_already_running(owner_client: TestClient, db: Session) -> None:
    c = _api(owner_client, FakeMarket(default_coins()))
    research.start_cycle(db, "scheduled")
    r = c.post("/api/research/run")
    assert r.status_code == 409


def test_research_requires_login(client: TestClient) -> None:
    assert client.get("/api/research/cycles").status_code == 401
    assert client.post("/api/research/run").status_code == 401


def test_listing_api(owner_client: TestClient) -> None:
    c = _api(owner_client, FakeMarket(default_coins()))
    r = c.put("/api/venues/revolut_app/listings", json={"symbols": "btc eth, sol;ada"})
    assert r.status_code == 200 and r.json()["count"] == 4
    assert c.get("/api/venues/revolut_app/listings").json() == {
        "venue_key": "revolut_app",
        "known": True,
        "symbols": ["ADA", "BTC", "ETH", "SOL"],
    }
    assert c.put("/api/venues/revolut_app/listings", json={"symbols": "BTC, <script>"}).status_code == 400
    assert c.put("/api/venues/kraken/listings", json={"symbols": "BTC"}).status_code == 400  # API-synced
    assert c.put("/api/venues/nope/listings", json={"symbols": "BTC"}).status_code == 400
    r = c.post("/api/venues/kraken/listings/sync")
    assert r.status_code == 200 and r.json()["count"] == 3
    assert c.post("/api/venues/revolut_app/listings/sync").status_code == 400
    summary = c.get("/api/venues/listings/summary").json()
    assert summary["venues"]["kraken"]["count"] == 3 and summary["venues"]["revolut_app"]["source"] == "owner"
    actions = [a["action"] for a in c.get("/api/audit").json()]
    assert "venue.listings_set" in actions and "venue.listings_synced" in actions


def test_the_coins_of_revolut_x_come_by_themselves(db: Session) -> None:
    seed_venues(db)  # Revolut X is the active platform
    fm = FakeMarket(default_coins(), revolut_x=["BTC/USD", "ETH/EUR", "ADA/USD", "SOL/GBP"])
    c = _run(db, fm)
    assert c.status == "completed" and c.data_warnings == []
    assert listings.get_listed(db, "revolut_x") == {"BTC", "ETH", "ADA"}  # nobody here pays with pounds
    a = _assets(db, c)
    assert a["ADA"].venue_available is True and "not_on_venue" in a["SOL"].reasons
    down = _run(db, FakeMarket(default_coins()))  # the list is fresh: the exchange is not asked again
    assert down.data_warnings == [] and listings.get_listed(db, "revolut_x") == {"BTC", "ETH", "ADA"}


def test_listing_sync_provider_outage(owner_client: TestClient) -> None:
    c = _api(owner_client, FakeMarket(default_coins(), fail={"binance"}))
    assert c.post("/api/venues/binance/listings/sync").status_code == 502


def test_pegged_price_is_treated_as_stablecoin_whatever_its_name(seeded: Session) -> None:
    coins = [Coin("BTC", "uptrend", 1.5e12, 3e10), Coin("PEG", "pegged", 2e9, 2e8, name="Peg Token")]
    c = _run(seeded, FakeMarket(coins))
    a = _assets(seeded, c)
    assert a["PEG"].stage == "filtered" and a["PEG"].reasons == ["pegged_price"]
    assert c.candidates == 0


def test_name_based_stablecoin_detection() -> None:
    from dataclasses import replace

    from app.services.filters import reject_reasons
    from tests.test_filters_technical import CFG, NOW, ROW

    row = replace(ROW, symbol="U", name="United Stables", change_30d_pct=0.1)
    assert "stablecoin" in reject_reasons(row, NOW, CFG)


def test_no_candidates_while_bitcoin_is_below_its_ema200(seeded: Session) -> None:
    coins = [Coin("BTC", "downtrend", 1.5e12, 3e10), Coin("ETH", "downtrend", 4e11, 1.5e10)]
    coins += [Coin(f"D{i}", "downtrend", 2e9, 1e8) for i in range(9)]
    coins += [Coin(f"P{i}", "pullback", 1e9, 1e8 + i * 1e6) for i in range(7)]
    c = _run(seeded, FakeMarket(coins), max_deep=40)
    assert c.market["regime"] == "risk_off"
    assert c.market["btc_trend"]["state"] == "below"
    assert c.market["candidate_rules"] == {"min_score": 65, "max_candidates": 0}
    assert c.candidates == 0  # seven healthy pullbacks, and still nothing is published
    held = [a for a in _assets(seeded, c).values() if "btc_below_ema200" in a.reasons]
    assert held and all(a.status == "WAIT FOR CONFIRMATION" for a in held)
    # behind the closed door they still get every other check, and nothing of it is published
    assert all(a.evaluation and a.composite_score is not None and a.stage == "analysed" for a in held)
    assert all("spread_pct" in a.technical for a in held)
    assert seeded.scalars(select(SignalLedgerEntry)).all() == []
    assert "κάτω από τον μέσο όρο των 200 ημερών" in (c.summary_text or "")
    assert "δεν πέρασε όλους" not in (c.summary_text or "")  # not the reason this time


def test_unknown_bitcoin_trend_publishes_nothing(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), fail={"klines:BTCUSDT"}))
    assert c.market["btc_trend"]["state"] == "unknown" and c.candidates == 0
    assert any("btc_trend_unknown" in a.reasons for a in _assets(seeded, c).values())
    assert "άγνωστη" in (c.summary_text or "")


def test_normal_market_keeps_default_rules(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins()))
    assert c.market["candidate_rules"] == {"min_score": 65, "max_candidates": 10}
    assert c.market["btc_trend"]["state"] == "above" and "200 ημερών" not in (c.summary_text or "")


def test_api_listings_refresh_automatically_when_stale(seeded: Session) -> None:
    from app.services.venues import set_mode

    kraken = seeded.scalar(select(Venue).where(Venue.key == "kraken"))
    assert kraken is not None
    kraken.enabled = True
    seeded.commit()
    set_mode(seeded, "cheapest_enabled", user_id=None)  # type: ignore[arg-type]
    fm = FakeMarket(default_coins())
    c = _run(seeded, fm)
    assert listings.get_listed(seeded, "kraken") == {"BTC", "ETH", "SOL"}
    assert "api.kraken.com/0/public/AssetPairs" in fm.calls
    a = _assets(seeded, c)
    assert a["SOL"].venue_available is True  # buyable on Kraken
    # Not on Kraken, but the Revolut app's list is unknown: "unknown", never assumed unavailable.
    assert a["ADA"].venue_available is None
    fm.calls.clear()
    listings.set_owner_listings(seeded, "revolut_app", "BTC ETH", user_id=None)  # type: ignore[arg-type]
    c2 = _run(seeded, fm)
    assert "api.kraken.com/0/public/AssetPairs" not in fm.calls  # fresh: not re-fetched
    a2 = _assets(seeded, c2)
    assert a2["ADA"].venue_available is False  # every enabled venue's list is known now
    assert a2["SOL"].venue_available is True


def test_levels_are_converted_from_usdt_to_eur(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), eur_per_usdt=0.9))
    a = _assets(seeded, c)["ADA"]
    t = a.technical or {}
    assert t["quote"] == "USDT" and t["eur_per_quote"] == pytest.approx(0.9)
    assert t["support_eur"] == pytest.approx(t["support"] * 0.9, rel=1e-6)
    assert t["invalidation_eur"] == pytest.approx(t["invalidation"] * 0.9, rel=1e-6)
    assert a.price_eur == pytest.approx(t["price"] * 0.9, rel=1e-6)
    entry = seeded.scalar(select(SignalLedgerEntry).where(SignalLedgerEntry.symbol == "ADA"))
    assert entry is not None
    assert entry.support == t["support_eur"] and entry.invalidation == t["invalidation_eur"]
    assert entry.support < entry.price_eur_at_publication  # same currency, comparable


def test_ticker_collision_is_rejected(seeded: Session) -> None:
    coins = default_coins() + [Coin("TWIN", "pullback", 3e9, 2e8, cg_price_factor=3.0)]
    c = _run(seeded, FakeMarket(coins, eur_per_usdt=0.9))
    a = _assets(seeded, c)
    assert a["TWIN"].stage == "filtered" and a["TWIN"].reasons == ["price_mismatch"]
    assert a["ADA"].stage == "candidate"


def test_without_fx_reference_no_candidate_is_published(seeded: Session) -> None:
    coins = [Coin("BTC", "uptrend", 1.5e12, 3e10), Coin("ADA", "pullback", 2e10, 8e8)]
    c = _run(seeded, FakeMarket(coins))
    a = _assets(seeded, c)
    assert "fx_reference_unavailable" in c.data_warnings
    assert a["ADA"].status == "WAIT FOR CONFIRMATION" and a["ADA"].stage == "analysed"
    assert (a["ADA"].technical or {})["support_eur"] is None  # unknown, not guessed
    assert c.candidates == 0


def test_broken_status_callback_does_not_break_a_cycle(seeded: Session) -> None:
    def broken(*_args: object) -> None:
        raise RuntimeError("status store down")

    p = FakeMarket(default_coins()).providers(on_status=broken)
    c = research.run_cycle(seeded, p)
    assert c.status == "completed" and c.candidates == 2


def test_cycle_never_stays_running_when_setup_fails(seeded: Session) -> None:
    cid = research.start_cycle(seeded, "manual").id

    def boom() -> object:
        raise RuntimeError("cannot build providers")

    scheduler.run_started_cycle(cid, boom, lambda: None)  # type: ignore[arg-type]
    seeded.expire_all()
    c = seeded.get(ResearchCycle, cid)
    assert c is not None and c.status == "failed" and "RuntimeError" in (c.error or "")
    assert c.finished_at is not None


def test_scheduler_retries_sooner_after_a_failure(seeded: Session) -> None:
    fm = FakeMarket(default_coins(), fail={"coingecko"})
    cid = scheduler.run_if_due(fm.factory(), lambda: None)
    c = seeded.get(ResearchCycle, cid)
    assert c is not None and c.status == "failed"
    gap = scheduler.next_run_at(seeded) - (c.finished_at or c.started_at)
    assert gap == timedelta(minutes=30)


def test_unverifiable_or_empty_order_book_is_never_published(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), fail={"book:SOLUSDT", "emptybook:ADAUSDT"}))
    a = _assets(seeded, c)
    assert "spread_unknown" in a["SOL"].reasons and a["SOL"].stage == "analysed"
    assert a["ADA"].status == "HIGH RISK" and "empty_order_book" in a["ADA"].reasons
    assert c.candidates == 0
    assert seeded.scalars(select(SignalLedgerEntry)).all() == []


def test_every_unpublished_wait_asset_says_why(seeded: Session) -> None:
    listings.set_owner_listings(seeded, "revolut_app", "ETH ADA SOL", user_id=None)  # type: ignore[arg-type]
    coins = [Coin("BTC", "pullback", 1.5e12, 3e10)] + default_coins()[1:]
    c = _run(seeded, FakeMarket(coins), max_candidates=1)
    a = _assets(seeded, c)
    assert a["BTC"].status == "WAIT FOR CONFIRMATION" and "not_on_venue" in a["BTC"].reasons
    published = [x for x in a.values() if x.stage == "candidate"]
    assert len(published) == 1
    other = a["SOL"] if published[0].symbol == "ADA" else a["ADA"]
    assert "below_candidate_cap" in other.reasons


def test_data_outage_is_not_presented_as_a_result(seeded: Session) -> None:
    c = _run(seeded, FakeMarket(default_coins(), fail={"binance"}))
    assert c.analysed == 0
    assert "δεν μπόρεσε να γίνει" in (c.summary_text or "")
    assert "κράτα μετρητά" not in (c.summary_text or "")


def test_cycle_released_by_another_process_stops_without_overwriting(seeded: Session) -> None:
    from sqlalchemy import update

    cycle = research.start_cycle(seeded, "manual")
    fm = FakeMarket(default_coins())
    real = fm.handler

    def handler(req):  # type: ignore[no-untyped-def]
        if req.url.path == "/api/v3/klines":
            # Meanwhile another process declares the cycle stale.
            with scheduler.session_factory()() as other:
                other.execute(
                    update(ResearchCycle)
                    .where(ResearchCycle.id == cycle.id)
                    .values(status="failed", error="Interrupted (no heartbeat for 30 minutes)")
                )
                other.commit()
        return real(req)

    fm.handler = handler  # type: ignore[method-assign]
    p = fm.providers()
    out = research.run_cycle(seeded, p, cycle=cycle)
    assert out.status == "failed" and "heartbeat" in (out.error or "")
    assert seeded.scalars(select(SignalLedgerEntry)).all() == []


def test_database_allows_only_one_running_cycle(seeded: Session) -> None:
    seeded.add(ResearchCycle(trigger="manual", engine_version="x"))
    seeded.commit()
    seeded.add(ResearchCycle(trigger="manual", engine_version="x"))
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        seeded.commit()
    seeded.rollback()
    with pytest.raises(research.CycleAlreadyRunning):
        research.start_cycle(seeded, "scheduled")


def test_malformed_global_payload_is_a_warning_not_a_crash(seeded: Session) -> None:
    import httpx

    fm = FakeMarket(default_coins())
    real = fm.handler

    def handler(req):  # type: ignore[no-untyped-def]
        if req.url.path.endswith("/global"):
            return httpx.Response(
                200, json={"data": {"total_market_cap": [1, 2], "market_cap_percentage": "x"}}
            )
        return real(req)

    fm.handler = handler  # type: ignore[method-assign]
    c = research.run_cycle(seeded, fm.providers())
    assert c.status in ("partial", "completed") and c.market.get("btc_dominance_pct") is None
