# ruff: noqa: E501
"""0.24.0: what the two audits proved (money, then scans and automation), and prices every 5 minutes."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import (
    AssetAssessment,
    AssetFundamentals,
    DecisionEntry,
    NewsItem,
    PortfolioSnapshot,
    ResearchCycle,
    SignalLedgerEntry,
    User,
    WatchlistItem,
)
from app.providers.base import ProviderRefused
from app.providers.binance import Candle
from app.providers.coingecko import CoinGecko
from app.providers.defillama import DefiLlama
from app.providers.github import GitHub
from app.providers.rss import Feed, Headline
from app.schemas.finance import ExpenseItem, FinancialProfile, IncomeItem, Objectives
from app.services import (
    automation,
    backups,
    fundamentals,
    history,
    journal,
    live_prices,
    news,
    notifications,
    paper,
    portfolio,
    profile,
    research,
    scheduler,
    sizing,
    statement,
    watchlist,
    weekly,
)
from app.services import opportunity_fund as fund
from app.services.venues import seed_venues
from tests.market_fakes import Coin, FakeMarket, supply_chart

# ---------------------------------------------------------------- helpers


@pytest.fixture
def me(db: Session) -> User:
    seed_venues(db)
    u = User(username="owner", password_hash="x", role="owner")
    db.add(u)
    db.commit()
    return u


def _cycle(db: Session, at: datetime | None = None, status: str = "completed") -> ResearchCycle:
    at = at or utcnow()
    c = ResearchCycle(trigger="scheduled", status=status, started_at=at, finished_at=at, heartbeat_at=at, engine_version="t", market={})
    db.add(c)
    db.flush()
    return c


def _asset(db: Session, c: ResearchCycle, cid: str, price: float, sym: str | None = None, **kw: Any) -> AssetAssessment:
    if kw.get("candle_pair"):  # the research writes the rate with which it compared the pair's price
        kw["technical"] = {"eur_per_quote": 1.0, **kw.get("technical", {})}
    a = AssetAssessment(cycle_id=c.id, coingecko_id=cid, symbol=sym or cid.upper(), name=kw.pop("name", cid), price_eur=price,
                        **{"stage": "analysed", "reasons": [], "price_retrieved_at": c.started_at, **kw})
    db.add(a)
    db.commit()
    return a


def _quote(db: Session, cid: str, price: float, age_h: float = 0, **kw: Any) -> AssetAssessment:
    return _asset(db, _cycle(db), cid, price, price_retrieved_at=utcnow() - timedelta(hours=age_h), **kw)


def _tx(db: Session, u: User, kind: str, sym: str, q: str, p: str, days: float = 0, cg: str | None = None, **kw: Any) -> portfolio.Tx:
    return portfolio.add_transaction(db, u, kind=kind, symbol=sym, quantity=D(q), price_eur=D(p), fee_eur=D(kw.pop("fee", "0")),
                                     executed_at=utcnow() - timedelta(days=days), coingecko_id=cg or sym.lower(), **kw)


def _profile(db: Session, u: User, desired: str | None = None, days_ago: int = 0, crypto: str = "0") -> None:
    p = FinancialProfile(income=[IncomeItem(label="W", monthly_amount=D("2000"))], expenses=[ExpenseItem(label="L", monthly_amount=D("1000"))],
                         emergency_savings=D("9000"), available_cash=D("0"), crypto_holdings_value=D(crypto),
                         objectives=Objectives(desired_monthly_investment=D(desired) if desired else None))
    d = profile.save_draft(db, u, p)
    v = profile.approve_draft(db, u, d.version, profile.content_hash(d.data))
    if days_ago:
        v.decided_at = utcnow() - timedelta(days=days_ago)
        db.commit()


def _snap(db: Session, u: User, days: int, **data: str) -> None:
    day = portfolio.athens_local(utcnow()).date() - timedelta(days=days)
    db.add(PortfolioSnapshot(user_id=u.id, day=day, data=data))
    db.commit()


class Px:
    """Prices and hourly candles of the pairs given; nothing else exists."""

    def __init__(self, prices: dict[str, float], bars: dict[str, list[Candle]] | None = None) -> None:
        self.p, self.bars = prices, bars or {}

    def price(self, pair: str) -> float | None:
        return self.p.get(pair)

    def candles(self, pair: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        return [c for c in self.bars.get(pair, []) if start <= c.open_time < end] if interval == "1h" else []


# ---------------------------------------------------------------- the protection limits


def test_a_fall_seen_only_after_a_new_buy_still_freezes(db: Session, me: User) -> None:
    """The price was old when the buy was recorded, so nothing could be read; the fall must not vanish."""
    _profile(db, me)
    _quote(db, "aaa", 100.0, age_h=30)
    _tx(db, me, "buy", "AAA", "1", "100", days=5)
    _snap(db, me, 3, unit="1", high="1", value="100", invested="100", received="0")
    _tx(db, me, "buy", "AAA", "10", "80")
    _tx(db, me, "buy", "AAA", "10", "80")  # a second one before any price is known changes nothing
    _quote(db, "aaa", 80.0)
    dd = portfolio.summary(db, me)["drawdown"]
    assert dd["pct"] == 20.0
    assert portfolio.summary(db, me)["drawdown"] == dd  # and it is counted once
    ctx = sizing.build_context(db, me)
    assert "drawdown_freeze" in sizing.size(db, ctx, symbol="CCC", coingecko_id="ccc", entry_eur=100, stop_eur=90)["blockers"]


def test_correcting_an_old_record_before_the_next_price_keeps_the_fall(db: Session, me: User) -> None:
    _quote(db, "aaa", 100.0, age_h=30)
    first = _tx(db, me, "buy", "AAA", "1", "100", days=5)
    _snap(db, me, 3, unit="1", high="1", value="100", invested="100", received="0")
    new = _tx(db, me, "buy", "AAA", "10", "80")
    portfolio.delete_transaction(db, me, new.id)
    _quote(db, "aaa", 80.0)
    assert first.id and portfolio.summary(db, me)["drawdown"]["pct"] == 20.0


def test_an_opportunity_fund_buy_cannot_be_older_than_its_approval(db: Session, me: User) -> None:
    _profile(db, me, days_ago=200)

    def state() -> dict[str, Any]:
        return sizing.build_context(db, me).fund

    before = D(state()["balance_eur"])
    fund.approve(db, me, "SOL", D("100"), state())
    with pytest.raises(portfolio.PortfolioError, match="πριν από την έγκριση"):
        _tx(db, me, "buy", "SOL", "1", "100", days=400, from_fund=True)
    _tx(db, me, "buy", "SOL", "1", "100", from_fund=True)
    assert D(state()["balance_eur"]) == before - 100


def test_an_old_approval_never_outlives_a_lower_limit(db: Session, me: User) -> None:
    _profile(db, me, days_ago=200, crypto="2000")
    fund.approve(db, me, "AAA", D("300"), sizing.build_context(db, me).fund)
    _profile(db, me, desired="20")
    ctx = sizing.build_context(db, me)
    cap = ctx.summary.crypto_monthly_cap
    r = sizing.size(db, ctx, symbol="AAA", coingecko_id="aaa", entry_eur=100, stop_eur=95)
    assert D(r["fund_extra_eur"]) <= cap
    with pytest.raises(portfolio.PortfolioError, match="Τα όρια άλλαξαν"):
        _tx(db, me, "buy", "AAA", "3", "100", from_fund=True)


def test_selling_everything_does_not_raise_the_risk_capital(db: Session, me: User) -> None:
    _profile(db, me, days_ago=200, crypto="2000")

    def capital() -> D:
        ctx = sizing.build_context(db, me)
        return D(sizing.size(db, ctx, symbol="BBB", coingecko_id="bbb", entry_eur=100, stop_eur=90)["capital_eur"])

    _quote(db, "aaa", 100.0)
    _tx(db, me, "buy", "AAA", "5", "100", days=60)
    held = capital()
    _tx(db, me, "sell", "AAA", "5", "100", days=40)
    assert capital() <= held


def test_a_forgotten_sale_of_everything_is_not_a_fall(db: Session, me: User) -> None:
    """Sold at the top, recorded a month later: the later fall was never the owner's."""
    _quote(db, "aaa", 200.0)
    _tx(db, me, "buy", "AAA", "5", "100", days=60)
    _snap(db, me, 30, unit="2", high="2", value="1000", invested="500", received="0")
    _quote(db, "aaa", 150.0)
    assert portfolio.summary(db, me)["drawdown"]["pct"] == 25.0
    _tx(db, me, "sell", "AAA", "5", "200", days=31)
    assert portfolio.summary(db, me)["drawdown"]["pct"] == 0.0


def test_a_forgotten_sale_with_a_loss_stays_a_fall(db: Session, me: User) -> None:
    _quote(db, "aaa", 200.0)
    _tx(db, me, "buy", "AAA", "5", "100", days=60)
    _snap(db, me, 30, unit="2", high="2", value="1000", invested="500", received="0")
    _quote(db, "aaa", 150.0)
    portfolio.summary(db, me)
    _tx(db, me, "sell", "AAA", "5", "160", days=10)  # 800 of the 1000 it was worth at the top
    assert portfolio.summary(db, me)["drawdown"]["pct"] == pytest.approx(20.0, abs=0.1)


def test_two_coins_with_one_ticker_never_share_a_position(db: Session, me: User) -> None:
    a = _tx(db, me, "buy", "AAA", "1", "100", days=30, cg="aaa")
    s = _tx(db, me, "sell", "AAA", "1", "100", days=10, cg="aaa")
    with pytest.raises(portfolio.PortfolioError, match="άλλο νόμισμα"):
        _tx(db, me, "buy", "AAA", "99", "1", days=20, cg="other")
    _tx(db, me, "buy", "AAA", "99", "1", days=5, cg="other")  # after the first one was sold: fine
    with pytest.raises(portfolio.PortfolioError):
        portfolio.delete_transaction(db, me, s.id)
    assert a.id and portfolio.replay(portfolio.transactions(db, me)).positions["AAA"].coingecko_id == "other"


# ---------------------------------------------------------------- paper money

T0 = datetime(2026, 11, 1, 10, 20, tzinfo=UTC)
H0 = datetime(2026, 11, 1, 10, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    at = [T0]
    monkeypatch.setattr(paper, "utcnow", lambda: at[0])
    return at


def _bars(n: int, usual: float, **low: float) -> list[Candle]:
    return [Candle(H0 + timedelta(hours=h), usual, usual, low.get(f"h{h}", usual), usual, 1.0, 1.0) for h in range(n)]


def test_paper_stop_uses_the_exchange_rate_of_its_own_hour(db: Session, me: User, clock: list[datetime]) -> None:
    """The lowest 104 $ was 94.5 € that day; at today's dearer euro it would look like 89.7 €."""
    _quote(db, "sol", 100.0, candle_pair="SOLUSDT")
    paper.open_account(db, me, D("1000"), Px({"SOLUSDT": 110.0, "EURUSDT": 1.10, "BTCUSDT": 5e4}))
    n, rates = 24 * 20, []
    for h in range(n):
        r = 1.10 if h < 24 * 10 else 1.16
        rates.append(Candle(H0 + timedelta(hours=h), r, r, r, r, 1.0, 1.0))
    src = Px({"SOLUSDT": 110.0, "EURUSDT": 1.10, "BTCUSDT": 5e4})
    paper.buy(db, me, src, coingecko_id="sol", amount_eur=D("100"), stop_eur=D("92"))
    later = Px({"SOLUSDT": 118.0, "EURUSDT": 1.16, "BTCUSDT": 5e4}, {"SOLUSDT": _bars(n, 110.0, h5=104.0), "EURUSDT": rates})
    acc = paper.active_account(db, me)
    assert paper.check_levels(db, acc, later, T0 + timedelta(days=9)) == []
    real = Px(later.p, {"SOLUSDT": _bars(n, 110.0, h5=104.0, h230=100.0), "EURUSDT": rates})
    db.refresh(acc)
    assert [t.reason for t in paper.check_levels(db, acc, real, T0 + timedelta(days=9, hours=23))] == ["stop"]


@pytest.mark.parametrize("action", ["buy", "levels", "sell"])
def test_paper_stop_that_was_hit_counts_before_any_change(db: Session, me: User, clock: list[datetime], action: str) -> None:
    _quote(db, "sol", 100.0, candle_pair="SOLEUR")
    src = Px({"SOLEUR": 100.0, "EURUSDT": 1.1, "BTCUSDT": 5e4}, {"SOLEUR": _bars(12, 100.0, h5=80.0)})
    paper.open_account(db, me, D("1000"), src)
    paper.buy(db, me, src, coingecko_id="sol", amount_eur=D("100"), stop_eur=D("90"))
    clock[0] = T0 + timedelta(hours=8)
    with pytest.raises(paper.PaperError, match="είχε ήδη κλείσει"):
        if action == "buy":
            paper.buy(db, me, src, coingecko_id="sol", amount_eur=D("10"))
        elif action == "sell":
            paper.sell(db, me, src, symbol="SOL")
        else:
            paper.set_levels(db, me, src, "SOL", D("70"), None)
    assert [(t.reason, t.executed_at.hour) for t in paper.trades(db, paper.active_account(db, me)) if t.kind == "sell"] == [("stop", 15)]


def test_paper_levels_follow_the_coin_held_now(db: Session, me: User) -> None:
    src = Px({"AAAEUR": 1.0, "AAA2EUR": 100.0, "BTCUSDT": 5e4, "EURUSDT": 1.0})
    _quote(db, "aaa", 1.0, candle_pair="AAAEUR")
    _quote(db, "aaa-two", 100.0, sym="AAA", candle_pair="AAA2EUR")
    paper.open_account(db, me, D("1000"), src)
    paper.buy(db, me, src, coingecko_id="aaa", amount_eur=D("100"))
    paper.sell(db, me, src, symbol="AAA")
    paper.buy(db, me, src, coingecko_id="aaa-two", amount_eur=D("100"))
    paper.set_levels(db, me, src, "AAA", D("90"), None)
    with pytest.raises(paper.PaperError, match="στόχος"):
        paper.set_levels(db, me, src, "AAA", None, D("50"))


# ---------------------------------------------------------------- journal and statement


def test_a_corrected_buy_moves_its_decision_with_it(db: Session, me: User) -> None:
    _quote(db, "aaa", 1.0, candle_pair="AAAUSDT")
    _quote(db, "aaa-two", 1.0, sym="AAA", candle_pair="AAA2USDT")
    wrong = _tx(db, me, "buy", "AAA", "1", "1", days=1, cg="aaa")
    eid = journal.create(db, me, source="real", reasons=["trend"], confidence=2, horizon_days=7, trade_id=wrong.id).id
    portfolio.delete_transaction(db, me, wrong.id)
    db.expire_all()
    right = _tx(db, me, "buy", "AAA", "1", "1", days=2.5, cg="aaa-two")
    db.expire_all()
    e = db.get(DecisionEntry, eid)
    assert e is not None and e.tx_id == right.id
    assert (e.decided_at, e.coingecko_id, e.pair) == (right.executed_at, "aaa-two", "AAA2USDT")
    assert e.data.get("results") == {} and e.next_check_at > right.executed_at


def test_small_amounts_are_written_plainly_and_the_same_everywhere(db: Session, me: User) -> None:
    with pytest.raises(portfolio.PortfolioError):  # nothing was held: not even a billionth can be sold
        _tx(db, me, "sell", "BTC", "0.000000001", "50000")
    _tx(db, me, "buy", "PEPE", "1000000", "0.00000075", days=3, fee="0.01")
    _tx(db, me, "buy", "AAA", "1", "10.006", days=2)
    txs = portfolio.transactions(db, me)
    assert "E" not in portfolio.tx_out(txs[0])["price_eur"] and "7,5E" not in statement.to_csv(statement.build(db, me, utcnow().year))
    assert all("E-" not in line for line in portfolio.export_csv(db, me).splitlines())
    rows = {r["symbol"]: r["total_eur"] for y in statement.years(txs, utcnow()) for r in statement.build(db, me, y)["rows"]}
    assert {t.symbol: portfolio.tx_out(t)["total_eur"] for t in txs} == rows


def test_a_sale_never_costs_more_than_it_brings(db: Session, me: User) -> None:
    from app.models import Venue

    db.scalars(select(Venue).where(Venue.key == "revolut_x")).one().min_fee_eur = D("1")
    db.commit()
    _quote(db, "aaa", 0.05)
    _tx(db, me, "buy", "AAA", "10", "1")
    h = portfolio.summary(db, me)["holdings"][0]
    assert D(h["est_sell_fee_eur"]) <= D(h["value_eur"]) and h["unrealized_pct"] >= -100


# ---------------------------------------------------------------- news


class FakeFeed:
    feed = Feed("coindesk", "C", "https://x", "/")

    def __init__(self, *titles: str) -> None:
        self.titles = titles

    def headlines(self) -> list[Headline]:
        return [Headline("coindesk", t, f"https://x/{abs(hash(t))}", None, utcnow() - timedelta(hours=1)) for t in self.titles]

    def close(self) -> None:
        pass


def test_news_about_any_scanned_coin_is_noticed(db: Session) -> None:
    sol = "Solana (SOL) DEX hacked, $200M stolen"
    news.refresh(db, lambda: [FakeFeed(sol)])
    assert db.scalars(select(NewsItem)).one().symbols == []  # before the first scan no coin is known
    assert research._news_flags(db, "SOL", "Solana")  # but the first scan reads the headline itself
    c = _cycle(db)
    for i, (s, n) in enumerate([("SOL", "Solana"), ("ZETA", "ZetaChain"), ("S", "Sonic"), ("FLOW", "Flow"), ("AVAX", "Avalanche")]):
        _asset(db, c, n.lower(), 1.0, sym=s, name=n, rank=200 + i)
    news.refresh(db, lambda: [FakeFeed(sol, "ZetaChain (ZETA) hacked, $30M stolen", "Sonic (S) bridge hacked, $9M drained",
                                       "The flow of funds slows as a bridge is hacked")])
    for s, n in (("SOL", "Solana"), ("ZETA", "ZetaChain"), ("S", "Sonic")):
        assert research._news_flags(db, s, n), s
    assert research._news_flags(db, "FLOW", "Flow") is None  # could be missed: unknown, not clean
    assert research._news_flags(db, "AVAX", "Avalanche") == []


# ---------------------------------------------------------------- scans


def test_a_scan_the_computer_slept_through_gives_no_signal(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    fm = FakeMarket([Coin("BTC", "pullback", 1.5e12, 3e10), Coin("SOL", "pullback", 8e10, 3e9), Coin("ADA", "pullback", 2e10, 8e8)])
    late, plain = [timedelta(0)], fm.handler

    def handler(r: httpx.Request) -> httpx.Response:
        if "klines" in r.url.path:
            late[0] = timedelta(hours=8)
        return plain(r)

    monkeypatch.setattr(fm, "handler", handler)
    monkeypatch.setattr(research, "utcnow", lambda: utcnow() + late[0])
    c = research.run_cycle(db, fm.providers())
    assert c.status == "failed" and "αναστολή" in (c.error or "")
    assert db.scalars(select(SignalLedgerEntry)).all() == []


def test_a_clock_that_was_once_ahead_stops_nothing(db: Session, me: User) -> None:
    _cycle(db, utcnow() + timedelta(days=365))
    db.commit()
    nxt = scheduler.next_run_at(db)
    assert nxt is None or nxt <= utcnow() + timedelta(hours=4)
    n = notifications.notify(db, me, "system", "same", "Τίτλος", "Κείμενο", factory=lambda d, c: None)
    assert n is not None
    n.created_at = utcnow() + timedelta(days=365)
    db.commit()
    assert notifications.notify(db, me, "system", "same", "Τίτλος", "Κείμενο", factory=lambda d, c: None) is not None


def test_one_unusable_candle_does_not_cut_the_history() -> None:
    start = datetime(2020, 1, 1, tzinfo=UTC)

    class Fake:
        def klines(self, pair: str, interval: str, limit: int, start: datetime, end: datetime) -> list[Candle]:
            days = [start + timedelta(days=i) for i in range(limit)]
            return [Candle(d, 1, 1, 1, 1, 1.0, 1.0) for d in days if d < end and d.date() != date(2020, 3, 1)]

    got = history.binance_source(Fake())("AEUR", "1d", start, start + timedelta(days=1999))  # type: ignore[arg-type]
    assert len(got) == 1998 and got[-1].open_time == start + timedelta(days=1998)


def test_the_week_says_what_it_knows(db: Session) -> None:
    end = utcnow()
    start = end - timedelta(days=7)
    failed = [_cycle(db, start + timedelta(days=i), "failed") for i in range(3)]
    _, lines = weekly._research(db, start, end, failed)
    assert not any("τίποτα δεν πέρασε" in x for x in lines) and any("δεν ξέρω" in x for x in lines)


# ---------------------------------------------------------------- fundamentals


def _phase3(repos: list[str], github: Any) -> fundamentals.Phase3Factory:
    def h(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/market_chart"):
            return httpx.Response(200, json=supply_chart())
        if r.url.host == "api.coingecko.com":
            return httpx.Response(200, json={"id": "foo", "links": {"repos_url": {"github": repos}}, "market_data": {}})
        if r.url.host == "api.llama.fi":
            return httpx.Response(200, json=[] if "chains" in r.url.path else {"protocols": []})
        return github(r)

    kw: dict[str, Any] = {"transport": httpx.MockTransport(h), "sleep": lambda s: None, "requests_per_second": 0}
    return lambda: fundamentals.Phase3Providers(CoinGecko(**kw), DefiLlama(**kw), GitHub(**kw))


def test_a_renamed_repository_is_followed_only_within_github(db: Session) -> None:
    def github(where: str) -> Any:
        def h(r: httpx.Request) -> httpx.Response:
            if r.url.path.startswith("/repos/old/core"):
                return httpx.Response(301, headers={"Location": where})
            return httpx.Response(200, json={"full_name": "new/core", "archived": False, "pushed_at": utcnow().isoformat()})
        return h

    fundamentals.clear_cache()
    row = fundamentals.get_or_refresh(db, "foo", _phase3(["https://github.com/old/core"], github("https://api.github.com/repositories/42")))
    assert row.errors == [] and row.data["github"]["repo"] == "new/core"
    db.delete(row)
    db.commit()
    row = fundamentals.get_or_refresh(db, "foo", _phase3(["https://github.com/old/core"], github("https://evil.example/repositories/42")))
    assert row.errors == ["GitHub"]


def test_archived_means_every_repository_is(db: Session) -> None:
    def github(status: int = 200) -> Any:
        def h(r: httpx.Request) -> httpx.Response:
            name = r.url.path.removeprefix("/repos/")
            return httpx.Response(200 if "old" in name else status, json={"full_name": name, "archived": "old" in name, "pushed_at": utcnow().isoformat()})
        return h

    both = ["https://github.com/old/core", "https://github.com/new/core"]
    fundamentals.clear_cache()
    row = fundamentals.get_or_refresh(db, "foo", _phase3(both, github()))
    assert row.data["github_repo"] == "new/core" and row.data["github"]["archived"] is False
    db.delete(row)
    db.commit()
    row = fundamentals.get_or_refresh(db, "foo", _phase3(both, github(404)))
    assert row.errors == ["GitHub"] and not row.data.get("github")  # one did not answer: unknown
    db.delete(row)
    db.commit()
    row = fundamentals.get_or_refresh(db, "foo", _phase3(both[:1], github()))
    assert row.data["github"]["archived"] is True
    assert db.get(AssetFundamentals, "foo") is not None


# ---------------------------------------------------------------- backup


def test_backup_is_written_and_read_in_pieces(db: Session, me: User, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backups, "CHUNK", 3)
    c = _cycle(db)
    for i in range(10):
        _asset(db, c, f"c{i}", 1.0, name=f'Γραμμή\n],"}}{{ {i}')
    packed, head = backups.pack(db)
    db.rollback()
    data = backups._read(packed)
    whole = backups.dump(db)
    db.rollback()
    assert head["counts"] == data["counts"] == whole["counts"] and head["counts"]["asset_assessments"] == 10
    assert {n: list(t["rows"]) for n, t in data["tables"].items()} == {n: t["rows"] for n, t in whole["tables"].items()}
    old = backups.encrypt_blob(__import__("gzip").compress(json.dumps(whole).encode()))  # as earlier versions wrote it
    assert backups.verify(old)[1].rows == sum(head["counts"].values())
    with pytest.raises(backups.BackupError):
        backups._parse(backups.encrypt_blob(packed[: len(packed) // 2]))


# ---------------------------------------------------------------- prices between scans


class Quotes:
    """Binance's price list."""

    def __init__(self, prices: dict[str, float], refuse_list: bool = False) -> None:
        self.p, self.refuse, self.asked = prices, refuse_list, 0

    def prices(self, pairs: list[str]) -> dict[str, float]:
        self.asked += 1
        if self.refuse and len(pairs) > 1:
            raise ProviderRefused("binance: HTTP 400")
        return {p: self.p[p] for p in pairs if p in self.p}

    def price(self, pair: str) -> float | None:
        return self.p.get(pair)


def _watch(db: Session, u: User, cid: str, **kw: Any) -> WatchlistItem:
    w = WatchlistItem(user_id=u.id, coingecko_id=cid, symbol=cid.upper(), name=cid, **kw)
    db.add(w)
    db.commit()
    return w


def _told(db: Session, u: User) -> list[str]:
    return [n.title for n in notifications.items(db, u) if n.kind == "watchlist"]


def _prices(db: Session, src: Quotes, now: datetime) -> object:
    return automation.run_prices(db, now, lambda: (src, lambda: None), lambda d, c: None)


def test_a_price_level_is_noticed_between_two_scans(db: Session, me: User) -> None:
    _quote(db, "aaa", 100.0, candle_pair="AAAUSDT")
    _watch(db, me, "aaa", alert_below_eur=95)
    now = live_prices.mark(utcnow()) + timedelta(minutes=6)
    src = Quotes({"AAAUSDT": 99.0 * 1.1, "EURUSDT": 1.1})
    assert _prices(db, src, now) == 1 and _told(db, me) == []
    assert _prices(db, src, now + timedelta(minutes=2)) is automation.jobs.SKIPPED and src.asked == 1
    src.p["AAAUSDT"] = 94.0 * 1.1
    _prices(db, src, now + timedelta(minutes=5))
    told = _told(db, me)
    assert len(told) == 1 and "94" not in told[0] and "€" not in told[0]
    item = watchlist.items(db, me)[0]
    assert item["price_eur"] == pytest.approx(94.0) and item["price_stale"] is False
    # Around the level nothing more is said; only after it has really left it.
    for i, p in enumerate((95.2, 94.8, 94.0), start=2):
        src.p["AAAUSDT"] = p * 1.1
        _prices(db, src, now + timedelta(minutes=5 * i))
    assert len(_told(db, me)) == 1


def test_one_odd_price_is_not_believed(db: Session, me: User) -> None:
    _quote(db, "aaa", 100.0, candle_pair="AAAUSDT")
    _watch(db, me, "aaa", alert_below_eur=95)
    now, src = utcnow(), Quotes({"AAAUSDT": 50 * 1.1, "EURUSDT": 1.1})
    _prices(db, src, now)
    assert _told(db, me) == [] and live_prices.newest("aaa") is None
    src.p["AAAUSDT"] = 99 * 1.1  # it was one odd trade
    _prices(db, src, now + timedelta(minutes=5))
    assert _told(db, me) == []
    src.p["AAAUSDT"] = 50 * 1.1
    _prices(db, src, now + timedelta(minutes=10))
    _prices(db, src, now + timedelta(minutes=15))  # still there: it is real
    assert len(_told(db, me)) == 1


def test_a_removed_pair_does_not_stop_the_others(db: Session, me: User) -> None:
    c = _cycle(db)
    for cid in ("aaa", "gone"):
        _asset(db, c, cid, 100.0, candle_pair=f"{cid.upper()}USDT")
        _watch(db, me, cid)
    assert _prices(db, Quotes({"AAAUSDT": 110.0, "EURUSDT": 1.1}, refuse_list=True), utcnow()) == 1  # type: ignore[comparison-overlap]
    assert live_prices.newest("aaa") and live_prices.newest("gone") is None


def test_the_pair_of_another_coin_is_never_asked(db: Session, me: User) -> None:
    _quote(db, "fake", 1.0, sym="BTC", candle_pair="BTCUSDT", stage="filtered", reasons=["price_mismatch"])
    _watch(db, me, "fake")
    assert live_prices.pair_of(db, "fake") is None
    _prices(db, Quotes({"BTCUSDT": 1.2, "EURUSDT": 1.1}), utcnow())
    assert live_prices.newest("fake") is None


def test_the_portfolio_uses_the_newest_price(db: Session, me: User) -> None:
    _quote(db, "aaa", 100.0, age_h=2, candle_pair="AAAEUR")
    _tx(db, me, "buy", "AAA", "1", "100", days=1)
    _prices(db, Quotes({"AAAEUR": 110.0, "EURUSDT": 1.1}), utcnow())
    assert D(portfolio.summary(db, me)["holdings"][0]["value_eur"]) == 110


def test_an_old_price_raises_no_alert(db: Session, me: User) -> None:
    """The coin left the list 20 days ago: its last price says nothing about today."""
    old = utcnow() - timedelta(days=20)
    _asset(db, _cycle(db, old - timedelta(days=1)), "foo", 1.0, technical={"invalidation_eur": 0.95})
    _asset(db, _cycle(db, old), "foo", 0.9, technical={"invalidation_eur": 0.8})
    _asset(db, _cycle(db), "bitcoin", 60000)
    _watch(db, me, "foo", alert_below_eur=1)
    _tx(db, me, "buy", "FOO", "10", "1", days=22)
    automation.check_watchlist(db, me, lambda d, c: None)
    automation.check_holdings(db, me, lambda d, c: None)
    assert notifications.items(db, me) == []
    item = watchlist.items(db, me)[0]
    assert item["price_stale"] is True and item["alerts"] == []


@pytest.mark.parametrize(("question", "link"), [
    ("ειδοποίησέ με αν πέσει το btc στις 40000", "below=40000"),
    ("πες μου όταν το btc φτάσει τα 70.000 ευρώ", "above=70000"),
    ("βάλε ειδοποίηση για btc κάτω από 45.500€", "below=45500"),
    ("ειδοποίησέ με αν το btc ανέβει πάνω από 100000", "above=100000"),
    ("ειδοποίησέ με αν πέσει το btc 10%", "below=45000"),
    ("θέλω ειδοποίηση αν το btc πέσει στα 40000 δολάρια", None),
])
def test_genie_prepares_an_alert_and_changes_nothing(db: Session, me: User, question: str, link: str | None) -> None:
    from app.services import agent_nlu as nlu
    from app.services import agent_skills as skills

    _quote(db, "bitcoin", 50000.0, sym="BTC", name="Bitcoin", rank=1)
    plan = nlu.understand(question, [], skills.known_coins(db, skills.latest_cycle(db)))
    found = skills.run(skills.Ctx(db, me, plan, "Τζίνι", lambda: skills.Live(None, None), skills.latest_cycle(db)))  # type: ignore[arg-type]
    hrefs = [x["href"] for x in found.links]
    assert (f"/watchlist?coin=bitcoin&{link}" in hrefs) if link else not any("coin=" in h for h in hrefs), (found.text, hrefs)
    assert db.scalars(select(WatchlistItem)).all() == []


def test_common_words_are_not_coins() -> None:
    coins = [news.CoinAlias("OP", "Optimism"), news.CoinAlias("STABLE", "\u200bStable"), news.CoinAlias("CASH", "CASH"), news.CoinAlias("BTC", "Bitcoin")]
    assert news.tag_symbols("Exploit ends the optimism: stable cash flows out of bitcoin", coins) == ["BTC"]
    assert news.tag_symbols("Optimism bridge hacked; Stable (STABLE) paused", coins) == ["OP", "STABLE"]
    assert [news.recognisable(c) for c in coins] == [True, False, False, True]
