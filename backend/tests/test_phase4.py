# ruff: noqa: E501
"""Phase 4: multi-factor scoring, vetoes, sizing (G), validator (H), scenarios, portfolio, fund."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import month_key, month_start_utc, next_month
from app.models import (
    AssetAssessment,
    AssetFundamentals,
    AssetPriceHistory,
    AuditLog,
    FinancialProfileVersion,
    NewsItem,
    ResearchCycle,
    SignalLedgerEntry,
    User,
    Venue,
)
from app.schemas.finance import ExpenseItem, FinancialProfile, IncomeItem, Objectives
from app.services import correlation, portfolio, profile, research, scenarios, scoring, sizing, validator
from app.services import opportunity_fund as fund
from app.services.venues import seed_venues
from tests.market_fakes import FakeMarket, default_coins

GOOD = dict(
    technical_status="WAIT FOR CONFIRMATION",
    technical_score=80,
    technical_flags=[],
    volume_24h_eur=2e8,
    spread_pct=0.02,
    data_quality=100,
    venue_available=True,
    regime="risk_on",
    fundamentals_flags=[],
    news_flags=[],
    weights=dict(scoring.DEFAULT_WEIGHTS),
)


# ---------------------------------------------------------------- scoring


def test_all_factors_strong_is_a_strong_research_candidate() -> None:
    ev = scoring.evaluate(**GOOD)
    assert ev.coverage == 1.0 and not ev.vetoes
    assert ev.composite is not None and ev.composite >= scoring.STRONG_MIN
    assert ev.status == "STRONG RESEARCH CANDIDATE"


def test_unknown_fundamentals_or_news_never_upgrade() -> None:
    for missing in ("fundamentals_flags", "news_flags"):
        ev = scoring.evaluate(**{**GOOD, missing: None})
        assert ev.status == "WAIT FOR CONFIRMATION" and ev.status_reason == "needs_fundamentals_and_news"
        assert ev.coverage < 1.0  # composite uses known factors only, never a guessed value


def test_vetoes_override_any_score() -> None:
    hack = scoring.evaluate(**{**GOOD, "news_flags": [("hack", "critical")]})
    assert hack.status == "HIGH RISK" and hack.vetoes == ["critical_news:hack"]
    tvl = scoring.evaluate(**{**GOOD, "fundamentals_flags": [{"code": "tvl_collapse", "label": "", "severity": "critical"}]})
    assert tvl.status == "HIGH RISK" and "tvl_collapse" in tvl.vetoes
    off_venue = scoring.evaluate(**{**GOOD, "venue_available": False})
    assert "not_on_venue" in off_venue.vetoes
    assert "Hack" in scoring.veto_label("critical_news:hack")


def test_warnings_lower_the_score_and_risk_off_blocks_strong() -> None:
    warned = scoring.evaluate(**{**GOOD, "fundamentals_flags": [{"code": "dilution"}, {"code": "inflation"}]})
    assert warned.factors["fundamentals"] == 55 and warned.status != "STRONG RESEARCH CANDIDATE"
    off = scoring.evaluate(**{**GOOD, "regime": "risk_off"})
    assert off.status == "POTENTIAL OPPORTUNITY"
    weak = scoring.evaluate(**{**GOOD, "technical_score": 30, "volume_24h_eur": 6e6, "spread_pct": 0.4})
    assert weak.status == "WAIT FOR CONFIRMATION" and weak.status_reason == "score_below_threshold"


def test_weights_validation(db: Session) -> None:
    assert scoring.get_weights(db) == scoring.DEFAULT_WEIGHTS
    for bad in (
        {"technical": 50, "liquidity": 50},
        {"technical": 5, "liquidity": 35, "fundamentals": 30, "news": 15, "regime": 15},
        {"technical": 61, "liquidity": 9, "fundamentals": 10, "news": 10, "regime": 10},
        {"technical": 40, "liquidity": 20, "fundamentals": 20, "news": 10, "regime": 5},
    ):
        with pytest.raises(scoring.WeightsError):
            scoring.validate_weights(bad)
    w = {"technical": 40, "liquidity": 20, "fundamentals": 20, "news": 10, "regime": 10}
    scoring.set_weights(db, w)
    db.commit()
    assert scoring.get_weights(db) == w


def test_liquidity_score_bounds() -> None:
    assert scoring.liquidity_score(None, 0.1) is None
    assert scoring.liquidity_score(1e9, 0.01) == 100
    assert scoring.liquidity_score(1e6, 1.0) == 0


# ---------------------------------------------------------------- cycle integration


def _seed_evidence(db: Session, symbols: list[str], hack: str | None = None) -> None:
    for s in symbols:
        db.add(AssetFundamentals(coingecko_id=s.lower(), data={"detail": {"description": "x"}}, errors=[]))
    db.add(NewsItem(source="test", url="https://example.org/1", title="Weekly market notes", symbols=[], flags=[]))
    if hack:
        db.add(
            NewsItem(source="test", url="https://example.org/2", title=f"{hack} protocol hacked",
                     symbols=[hack], flags=["hack"], published_at=utcnow())
        )
    db.commit()


def _cycle(db: Session) -> ResearchCycle:
    p = FakeMarket(default_coins()).providers()
    try:
        return research.run_cycle(db, p, cfg=research.CycleConfig())
    finally:
        p.close()


def _assets(db: Session, c: ResearchCycle) -> dict[str, AssetAssessment]:
    return {a.symbol: a for a in db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == c.id))}


def test_cycle_upgrades_only_with_evidence_and_records_it(db: Session) -> None:
    seed_venues(db)
    _seed_evidence(db, ["SOL"])
    c = _cycle(db)
    a = _assets(db, c)
    assert a["SOL"].stage == "candidate" and a["SOL"].status in ("POTENTIAL OPPORTUNITY", "STRONG RESEARCH CANDIDATE")
    assert a["ADA"].stage == "candidate" and a["ADA"].status == "WAIT FOR CONFIRMATION"  # no fundamentals
    assert a["ADA"].evaluation["status_reason"] == "needs_fundamentals_and_news"
    ledger = {e.symbol: e for e in db.scalars(select(SignalLedgerEntry))}
    assert ledger["SOL"].status == a["SOL"].status
    assert ledger["SOL"].thesis["composite_score"] == a["SOL"].composite_score
    assert c.market["scoring"]["weights"] == scoring.DEFAULT_WEIGHTS
    hist = db.get(AssetPriceHistory, "sol")
    assert hist is not None and len(hist.closes) == research.PRICE_HISTORY_DAYS


def test_critical_news_vetoes_a_candidate(db: Session) -> None:
    seed_venues(db)
    _seed_evidence(db, ["SOL", "ADA"], hack="ADA")
    c = _cycle(db)
    a = _assets(db, c)
    assert a["ADA"].stage == "analysed" and a["ADA"].status == "HIGH RISK"
    assert "risk_veto" in a["ADA"].reasons and "critical_news:hack" in a["ADA"].evaluation["vetoes"]
    assert "ADA" not in {e.symbol for e in db.scalars(select(SignalLedgerEntry))}


# ---------------------------------------------------------------- portfolio


def _user(db: Session) -> User:
    u = User(username="owner", password_hash="x", role="owner")
    db.add(u)
    db.commit()
    return u


def _profile(db: Session, u: User, savings: str = "5000", approved_at: datetime | None = None,
             crypto: str = "0") -> None:
    p = FinancialProfile(
        income=[IncomeItem(label="Work", monthly_amount=D("2000"))],
        expenses=[ExpenseItem(label="Living", monthly_amount=D("1000"), essential=True)],
        emergency_savings=D(savings),
        crypto_holdings_value=D(crypto),
        objectives=Objectives(),
    )
    d = profile.save_draft(db, u, p)
    db.commit()
    v = profile.approve_draft(db, u, d.version, profile.content_hash(d.data))
    if approved_at:
        v.decided_at = approved_at
        db.commit()


def _buy(db: Session, u: User, sym: str, qty: str, price: str, fee: str = "0", days_ago: int = 1, **kw):  # type: ignore[no-untyped-def]
    return portfolio.add_transaction(
        db, u, kind="buy", symbol=sym, quantity=D(qty), price_eur=D(price), fee_eur=D(fee),
        executed_at=utcnow() - timedelta(days=days_ago), coingecko_id=sym.lower(), **kw
    )


def test_average_cost_and_realized_pnl_include_fees(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _buy(db, u, "SOL", "2", "100", "1", days_ago=3)
    _buy(db, u, "SOL", "2", "200", "1", days_ago=2)
    portfolio.add_transaction(db, u, kind="sell", symbol="SOL", quantity=D("3"), price_eur=D("250"), fee_eur=D("1"),
                              executed_at=utcnow() - timedelta(days=1), coingecko_id="sol")
    rp = portfolio.replay(portfolio.transactions(db, u))
    pos = rp.positions["SOL"]
    assert pos.quantity == D("1") and pos.cost == D("150.5")  # 602 / 4 left
    assert rp.realized[0].pnl == D("297.5")  # (750 - 1) - 602 * 3/4
    with pytest.raises(portfolio.PortfolioError):
        portfolio.add_transaction(db, u, kind="sell", symbol="SOL", quantity=D("5"), price_eur=D("1"), fee_eur=D("0"),
                                  executed_at=utcnow())
    first_buy = portfolio.transactions(db, u)[0].id
    with pytest.raises(portfolio.PortfolioError):
        portfolio.delete_transaction(db, u, first_buy)  # the later sell would exceed holdings


def test_portfolio_amounts_are_encrypted_and_not_audited(db: Session) -> None:
    u = _user(db)
    _buy(db, u, "BTC", "0.123456", "54321.5", "0.77")
    raw = db.execute(text("SELECT data FROM portfolio_transactions")).scalar_one()
    assert "54321" not in raw and "0.123456" not in raw
    details = [a.detail for a in db.scalars(select(AuditLog))]
    assert details and all("54321" not in str(d) and "0.123456" not in str(d) for d in details)


def test_summary_values_and_unknown_prices(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _buy(db, u, "ZZZ", "10", "1", "0")
    s = portfolio.summary(db, u)
    assert s["holdings"][0]["value_eur"] is None and s["totals"]["value_eur"] is None  # no price: unknown, not 0
    assert s["drawdown"]["known"] is False
    seed_venues(db)
    _seed_evidence(db, [])
    c = _cycle(db)
    _buy(db, u, "SOL", "1", "100", "0")
    price = _assets(db, c)["SOL"].price_eur
    s = portfolio.summary(db, u)
    sol = next(h for h in s["holdings"] if h["symbol"] == "SOL")
    assert sol["price_eur"] == price and sol["value_eur"] is not None and sol["est_sell_fee_eur"] == "0.00"


def test_csv_export_neutralises_formulas(db: Session) -> None:
    u = _user(db)
    _buy(db, u, "BTC", "1", "10", note="=HYPERLINK(1)")
    out = portfolio.export_csv(db, u)
    assert out.splitlines()[0].startswith("date_utc,kind,symbol") and "'=HYPERLINK" in out


def test_drawdown_from_peak(db: Session) -> None:
    u = _user(db)
    rp = portfolio.Replay(invested=D("100"), put_in=D("100"))
    assert portfolio.drawdown(db, u, D("120"), rp, record=True)["pct"] == 0.0
    dd = portfolio.drawdown(db, u, D("96"), rp, record=False)
    assert dd["peak_index"] == 1.2 and dd["pct"] == 20.0


# ---------------------------------------------------------------- sizing (G) & validator (H)


def _ctx(db: Session, u: User) -> sizing.Context:
    return sizing.build_context(db, u)


def test_sizing_blockers(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    out = sizing.size(db, _ctx(db, u), symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=90)
    assert out["blockers"] == ["no_profile"] and out["amount_eur"] == "0.00"
    _profile(db, u, savings="100")  # reserve incomplete
    out = sizing.size(db, _ctx(db, u), symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=90)
    assert "paper_only" in out["blockers"] and out["amount_eur"] == "0.00"


def _calm(db: Session, *coins: str) -> None:
    """These coins move exactly as much as Bitcoin, so the volatility limit asks for nothing less."""
    closes = [100 * (1.02 if i % 2 else 1.0) for i in range(100)]
    for cid in ("bitcoin", *coins):
        db.merge(AssetPriceHistory(coingecko_id=cid, symbol=cid.upper(), last_day=utcnow().date(), closes=closes))
    db.commit()


def test_sizing_respects_risk_budget_and_fees(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)  # disposable 1000 -> cap 300, max monthly loss 30, risk 1.5%
    _calm(db, "sol")
    out = sizing.size(db, _ctx(db, u), symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=90)
    assert out["blockers"] == [] and out["capital_eur"] == "300.00"
    assert out["risk_budget_eur"] == "4.50" and out["binding"] == "risk"
    assert D(out["amount_eur"]) == D("44.59")  # 4.50 / (10% stop + 0% maker in + 0.09% taker out)
    assert D(out["loss_at_stop_eur"]) <= D("4.50")
    # Unknown fees -> no estimate at all
    rx = db.scalar(select(Venue).where(Venue.key == "revolut_x"))
    assert rx is not None
    rx.maker_fee_pct = None
    db.commit()
    out = sizing.size(db, _ctx(db, u), symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=90)
    assert "fees_unknown" in out["blockers"] and out["amount_eur"] == "0.00"


def test_sizing_freezes_after_monthly_loss_and_budget(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _buy(db, u, "ETH", "1", "300", "0", days_ago=0)  # whole monthly budget used
    out = sizing.size(db, _ctx(db, u), symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=90)
    assert "budget_used" in out["blockers"]
    portfolio.add_transaction(db, u, kind="sell", symbol="ETH", quantity=D("1"), price_eur=D("260"), fee_eur=D("0"),
                              executed_at=utcnow())
    out = sizing.size(db, _ctx(db, u), symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=90)
    assert "monthly_loss_reached" in out["blockers"]  # -40 realised > 30 limit


def test_correlated_holdings_shrink_the_size(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    day = utcnow().date()
    closes = [100 * (1.01 ** i) * (1 + (0.02 if i % 3 else -0.02)) for i in range(100)]
    for cid in ("aaa", "bbb"):
        db.add(AssetPriceHistory(coingecko_id=cid, symbol=cid.upper(), last_day=day, closes=closes))
    db.commit()
    assert correlation.correlation(*correlation.histories(db, ["aaa", "bbb"]).values()) == 1.0
    cyc = ResearchCycle(trigger="manual", status="completed", engine_version="t")
    db.add(cyc)
    db.flush()
    db.add(AssetAssessment(cycle_id=cyc.id, coingecko_id="aaa", symbol="AAA", name="Aaa", stage="analysed",
                           reasons=[], price_eur=150.0, price_retrieved_at=utcnow()))
    db.commit()
    _buy(db, u, "AAA", "1", "150", "0", days_ago=40)
    out = sizing.size(db, _ctx(db, u), symbol="BBB", coingecko_id="bbb", entry_eur=10, stop_eur=9)
    assert out["correlated_with"] == [{"symbol": "AAA", "correlation": 1.0}]
    corr_limit = next(x for x in out["limits"] if x["code"] == "correlation")
    assert D(corr_limit["max_eur"]) < D("300") * sizing.MAX_CORRELATED_SHARE


def test_validator(db: Session) -> None:
    a = AssetAssessment(
        cycle_id=1, coingecko_id="sol", symbol="SOL", name="Sol", stage="candidate", reasons=[],
        price_eur=100.0, price_retrieved_at=utcnow(), status="POTENTIAL OPPORTUNITY",
        technical={"invalidation_eur": 92.0, "resistance_eur": 120.0}, evaluation={"vetoes": []},
    )
    ok_size = {"blockers": [], "blockers_el": [], "amount_eur": "40.00", "round_trip_fee_pct": "0.18"}
    v = validator.validate(a, ok_size)
    assert v["verdict"] == "pass" and v["reward_risk"] is not None and v["reward_risk"] >= 1.5
    a.price_retrieved_at = utcnow() - timedelta(hours=8)
    assert validator.validate(a, ok_size)["verdict"] == "veto"
    a.price_retrieved_at = utcnow()
    a.technical = {"invalidation_eur": 92.0, "resistance_eur": 103.0}
    assert validator.validate(a, ok_size)["verdict"] == "veto"  # poor reward/risk
    a.technical = {"invalidation_eur": 92.0, "resistance_eur": 120.0}
    blocked = {"blockers": ["paper_only"], "blockers_el": ["x"], "amount_eur": "0.00", "round_trip_fee_pct": "0.18"}
    assert validator.validate(a, blocked)["verdict"] == "blocked"
    a.status = "WAIT FOR CONFIRMATION"
    assert validator.validate(a, ok_size)["verdict"] == "wait"


# ---------------------------------------------------------------- scenarios


def test_scenarios_with_flat_fees_and_unknown_fees(db: Session) -> None:
    seed_venues(db)
    app_v = db.scalar(select(Venue).where(Venue.key == "revolut_app"))
    assert app_v is not None
    r = scenarios.simulate(app_v, D("100"), entry=100, stop=90, target=120, max_loss_eur=D("5"))
    assert r["known"] and r["round_trip_cost_eur"] == "2.98"  # 1.49 buy, and 1.49 sell: the least for 50 to 150 €
    stop_row = r["rows"][0]
    assert stop_row["label"].startswith("Στο επίπεδο ακύρωσης") and stop_row["exceeds_limit"] is True
    assert r["breakeven_move_pct"] and r["breakeven_move_pct"] > 2.9
    unknown = Venue(key="other", name="X", fee_model="maker_taker", supports_limit_orders=True)
    assert scenarios.simulate(unknown, D("100"))["known"] is False
    with pytest.raises(ValueError):
        scenarios.simulate(app_v, D("0"))


# ---------------------------------------------------------------- Opportunity Fund


def test_fund_accrues_unused_budget_with_hard_cap_and_needs_approval(db: Session) -> None:
    seed_venues(db)
    u = _user(db)
    now = utcnow()
    two_months_ago = month_start_utc(month_key(now)) - timedelta(days=40)
    _profile(db, u, approved_at=two_months_ago)
    st = fund.state(db, u, portfolio.transactions(db, u), D("300"), True)
    assert len(st["months"]) == 2 and D(st["accrued_eur"]) == D("600")
    assert D(st["balance_eur"]) == D("600") and D(st["max_single_use_eur"]) == D("300")
    with pytest.raises(fund.FundError):
        fund.approve(db, u, "SOL", D("301"), st)
    with pytest.raises(portfolio.PortfolioError):
        _buy(db, u, "SOL", "1", "50", from_fund=True, days_ago=0)
    fund.approve(db, u, "SOL", D("100"), st)
    st = fund.state(db, u, portfolio.transactions(db, u), D("300"), True)
    assert D(st["reserved_eur"]) == D("100")
    out = sizing.size(db, _ctx(db, u), symbol="SOL", coingecko_id="sol", entry_eur=100, stop_eur=90)
    assert out["fund_extra_eur"] == "100.00" and "uses_fund" not in out["warnings"]  # this month's money is enough
    assert out["risk_budget_eur"] == "4.50"  # the fund never raises a risk limit
    _buy(db, u, "SOL", "1", "50", from_fund=True, days_ago=0)
    assert fund.active_approval(db, u, "SOL") is None  # one use
    frozen = fund.state(db, u, portfolio.transactions(db, u), D("0"), False)
    assert frozen["balance_eur"] == "0.00" and frozen["frozen"]


def test_fund_hard_cap(db: Session) -> None:
    u = _user(db)
    _profile(db, u, approved_at=utcnow() - timedelta(days=200))
    st = fund.state(db, u, [], D("300"), True)
    assert D(st["accrued_eur"]) >= D("1500") and st["balance_eur"] == "900.00"  # 3 x monthly cap
    v = db.scalar(select(FinancialProfileVersion))
    assert v is not None


# ---------------------------------------------------------------- time


def test_athens_months() -> None:
    assert month_key(datetime(2026, 12, 31, 22, 30, tzinfo=UTC)) == "2027-01"
    assert month_key(datetime(2026, 7, 31, 20, 30, tzinfo=UTC)) == "2026-07"
    assert month_start_utc("2026-08") == datetime(2026, 7, 31, 21, 0, tzinfo=UTC)
    assert next_month("2026-12") == "2027-01"


# ---------------------------------------------------------------- API


def test_phase4_api_flow(owner_client: TestClient, db: Session) -> None:
    c = owner_client
    for path in ("/api/opportunities", "/api/watchlist", "/api/portfolio", "/api/risk"):
        assert c.get(path).status_code == 200
    seed_venues(db)
    _seed_evidence(db, ["SOL"])
    _cycle(db)
    ops = c.get("/api/opportunities").json()
    assert {i["asset"]["symbol"] for i in ops["items"]} == {"SOL", "ADA"}
    sol = next(i for i in ops["items"] if i["asset"]["symbol"] == "SOL")
    assert sol["evaluation"]["factor_labels"]["technical"] == "Τεχνική εικόνα"
    assert sol["sizing"]["blockers"] == ["no_profile"] and sol["validation"]["verdict"] in ("veto", "blocked")

    sc = c.post("/api/opportunities/scenarios", json={"amounts": [50, 100], "coingecko_id": "sol"}).json()
    assert len(sc["results"]) == 2 and sc["results"][0]["known"]
    assert c.post("/api/opportunities/scenarios", json={"amounts": [0]}).status_code == 422

    r = c.post("/api/watchlist", json={"coingecko_id": "sol"})
    assert r.status_code == 200
    item_id = r.json()["id"]
    assert c.post("/api/watchlist", json={"coingecko_id": "sol"}).status_code == 409
    assert c.post("/api/watchlist", json={"coingecko_id": "nope"}).status_code == 404
    assert c.patch(f"/api/watchlist/{item_id}", json={"note": "δική μου σημείωση", "alert_above_eur": 1}).status_code == 200
    w = c.get("/api/watchlist").json()[0]
    assert w["note"] == "δική μου σημείωση" and w["alerts"][0]["code"] == "above" and w["history"]
    assert c.patch(f"/api/watchlist/{item_id}", json={"alert_below_eur": 5, "alert_above_eur": 2}).status_code == 422
    assert c.delete(f"/api/watchlist/{item_id}").status_code == 200

    tx = {"kind": "buy", "symbol": "sol", "coingecko_id": "sol", "venue_key": "revolut_x", "quantity": "1.5",
          "price_eur": "100", "fee_eur": "0.2", "executed_at": (utcnow() - timedelta(hours=1)).isoformat()}
    assert c.post("/api/portfolio/transactions", json=tx).status_code == 200
    assert c.post("/api/portfolio/transactions", json={**tx, "kind": "sell", "quantity": "9"}).status_code == 422
    assert c.post("/api/portfolio/transactions", json={**tx, "executed_at": "2099-01-01T00:00:00Z"}).status_code == 422
    p = c.get("/api/portfolio").json()
    assert p["holdings"][0]["symbol"] == "SOL" and p["totals"]["invested_eur"] == "150.20" and "_raw" not in p
    assert c.get("/api/portfolio/export.csv").text.count("\n") == 2
    tid = c.get("/api/portfolio/transactions").json()[0]["id"]
    assert c.delete(f"/api/portfolio/transactions/{tid}").status_code == 200
    assert c.get("/api/portfolio/fund").json() is None

    bad = {"technical": 5, "liquidity": 35, "fundamentals": 30, "news": 15, "regime": 15}
    assert c.put("/api/risk/weights", json=bad).status_code == 422
    good = {"technical": 40, "liquidity": 20, "fundamentals": 20, "news": 10, "regime": 10}
    assert c.put("/api/risk/weights", json=good).json()["weights"] == good
    assert c.get("/api/risk").json()["weights"] == good


def test_phase4_requires_login(client: TestClient) -> None:
    for path in ("/api/opportunities", "/api/watchlist", "/api/portfolio", "/api/risk", "/api/portfolio/fund"):
        assert client.get(path).status_code == 401


def test_risk_shares_are_of_crypto_capital(db: Session) -> None:
    from app.services import risk

    seed_venues(db)
    u = _user(db)
    _profile(db, u)
    _buy(db, u, "ZZZ", "1", "40", "0", days_ago=0)
    checks = {c["code"]: c for c in risk.overview(db, u)["checks"]}
    assert checks["concentration"]["used"] == round(40 / 300 * 100, 2) and checks["concentration"]["state"] == "ok"
    assert checks["monthly_budget"]["used"] == 40.0
