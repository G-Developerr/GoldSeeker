# ruff: noqa: E501
"""What goes wrong between the two devices: the same row changed on both, rows that changed place, files that are broken or
written by somebody else. The computer keeps what it has, and says why something stayed out."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app.core.db import Base, utcnow
from app.core.timeutil import month_key, month_start_utc
from app.models import (
    AgentMessage,
    BackupRun,
    FinancialProfileVersion,
    Notification,
    PaperAccount,
    PaperTrade,
    PortfolioTransaction,
    ProviderSecret,
    ResearchCycle,
    User,
    Venue,
    Wallet,
    WatchlistItem,
)
from app.schemas.finance import FinancialProfile
from app.services import (
    backups,
    jobs,
    listings,
    opportunity_fund,
    paper,
    phone_data,
    phone_link,
    phone_words,
    portfolio,
    profile,
    proofs,
    reminders,
    revolut_link,
    venues,
    watchlist,
)
from app.services.app_settings import get_setting, set_setting
from tests.fake_github import TOKEN, FakeGitHub
from tests.phone_sides import (
    Handset,
    answer,
    asked,
    buy,
    goes_to_the_computer,
    linked,
    new_user,
    scan,
    sizes,
    venue,
)
from tests.test_evolution_033 import Exchange, Rates, order
from tests.test_evolution_033 import linked as reads_revolut
from tests.test_phase4 import _profile as with_profile
from tests.test_phase5 import Fakes
from tests.test_precheck import ready
from tests.test_profile_api import PROFILE

CSV = b"date;coin\n2026-12-24;BTC\n"
Pair = tuple[User, Handset]
Make = phone_link.Factory


def _why(done: dict[str, Any]) -> str:
    assert done["added"] == 0, done
    return done["left_out"][0]["why"]


# ---------------------------------------------------------------- a row that became another one


def test_a_level_does_not_land_on_another_coin(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    phone.do(lambda d, me: watchlist.update(d, me, 1, {"alert_below_eur": 100}))
    watchlist.remove(db, u, 1)
    db.add(WatchlistItem(user_id=u.id, coingecko_id="cardano", symbol="ADA", name="Cardano"))
    db.commit()
    goes_to_the_computer(db, phone, make)
    assert asked(db, u) == ["Λίστα παρακολούθησης, Solana (SOL): ειδοποίηση κάτω από 100,00 €"]
    assert "δεν υπάρχει στον υπολογιστή" in _why(answer(db, u))
    db.expire_all()
    assert [(w.name, w.alert_below_eur) for w in db.scalars(select(WatchlistItem))] == [("Cardano", None)]


def _another(db: Session, u: User, number: int) -> None:
    """A purchase with the number of a deleted one, as SQLite gives it. PostgreSQL never does by itself."""
    t = buy(db, u, "ETH", "1", "2000", 5)
    db.execute(update(PortfolioTransaction).where(PortfolioTransaction.id == t.id).values(id=number))
    db.commit()
    db.expire_all()


def test_a_paper_does_not_cover_another_purchase(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    btc = db.scalars(select(PortfolioTransaction)).one().id
    phone.do(lambda d, me: proofs.add(d, me, "bitcoin.csv", CSV, [btc]))
    portfolio.delete_transaction(db, u, btc)
    _another(db, u, btc)
    goes_to_the_computer(db, phone, make)
    assert "δεν υπάρχει στον υπολογιστή" in _why(answer(db, u))
    v = proofs.view(db, u)
    assert [b["covered"] for b in v["buys"]] == [False] and v["documents"] == []


def test_a_purchase_deleted_on_the_phone_takes_its_paper_along(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    btc = db.scalars(select(PortfolioTransaction)).one().id
    proofs.add(db, u, "bitcoin.csv", CSV, [btc])  # after the phone's copy
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, btc))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1
    _another(db, u, btc)
    assert [b["covered"] for b in proofs.view(db, u)["buys"]] == [False]


def test_two_rows_of_one_action_keep_their_own_paper(db: Session, pair: Pair, make: Make) -> None:
    """A purchase that was corrected, then an import of two: the numbers of the phone were used twice."""
    u, phone = pair
    wrong = phone.do(lambda d, me: buy(d, me, "ETH", "9").id)
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, wrong))

    def two(d: Session, me: User) -> None:
        for sym, coin, q in (("ETH", "ethereum", "0.4"), ("SOL", "solana", "3")):
            d.add(PortfolioTransaction(user_id=me.id, kind="buy", symbol=sym, coingecko_id=coin, venue_key="crypto_com", executed_at=utcnow() - timedelta(hours=5),
                                       data={"quantity": q, "price_eur": "150", "fee_eur": "1", "note": None, "from_fund": False}))

    phone.do(two)
    eth = phone.see(lambda d, me: next(t.id for t in portfolio.transactions(d, me) if t.symbol == "ETH"))
    phone.do(lambda d, me: proofs.add(d, me, "eth.csv", CSV, [eth]))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 4
    assert {b["symbol"]: b["covered"] for b in proofs.view(db, u)["buys"]} == {"BTC": False, "ETH": True, "SOL": False}


def test_the_right_one_of_three_is_deleted_after_a_new_copy(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair

    def three(d: Session, me: User) -> None:
        for q in ("0.1", "0.2", "0.3"):
            buy(d, me, "ETH", q, "2000", 1)

    phone.do(three)
    buy(db, u, "BTC", "0.05", "50000", 1)  # it takes the number that the first of the three has on the phone
    phone_link.sync(db, make)
    phone.pull()
    first = phone.see(lambda d, me: next(t.id for t in portfolio.transactions(d, me) if t.quantity == Decimal("0.1")))
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, first))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 2
    assert sizes(db) == ["buy:BTC:0.01", "buy:BTC:0.05", "buy:ETH:0.2", "buy:ETH:0.3"]


# ---------------------------------------------------------------- the same thing changed on both


def _draft(d: Session, me: User, savings: str) -> FinancialProfileVersion:
    return profile.save_draft(d, me, FinancialProfile.model_validate({**PROFILE, "emergency_savings": savings}))


def _approve(d: Session, me: User) -> None:
    v = profile.get_by_status(d, me, "draft")
    assert v is not None
    profile.approve_draft(d, me, v.version, profile.content_hash(v.data))


def _computer(db: Session) -> User:
    u = new_user(db)
    venue(db)
    scan(db)
    return u


def test_an_approval_counts_for_the_numbers_that_were_seen(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> None:
    u = _computer(db)
    _draft(db, u, "1000")
    phone = linked(db, u, hub, make, tmp_path)
    phone.do(_approve)
    _draft(db, u, "90000")  # changed here, approved by nobody
    goes_to_the_computer(db, phone, make)
    assert "αποταμιεύσεις 1.000,00 €" in asked(db, u)[0]
    assert "Κρατήθηκε αυτό που έχει ο υπολογιστής" in _why(answer(db, u))
    db.expire_all()
    draft = profile.get_by_status(db, u, "draft")
    assert profile.get_active_profile(db, u) is None and draft is not None and draft.data["emergency_savings"] == "90000"


def test_only_one_profile_is_active(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> None:
    u = _computer(db)
    _draft(db, u, "1000")
    _approve(db, u)
    phone = linked(db, u, hub, make, tmp_path)
    for d_u in (lambda act: phone.do(act), lambda act: act(db, u)):
        d_u(lambda d, me: _draft(d, me, "2000" if d is db else "3000"))
        d_u(_approve)
    goes_to_the_computer(db, phone, make)
    done = answer(db, u)
    assert done["added"] == 0 and len(done["left_out"]) == 2
    db.expire_all()
    assert [(v.version, v.status, v.data["emergency_savings"]) for v in db.scalars(select(FinancialProfileVersion).order_by(FinancialProfileVersion.id))] == [
        (1, "superseded", "1000"), (2, "active", "2000")]


def test_a_profile_made_on_the_phone_arrives_whole(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> None:
    u = _computer(db)
    _draft(db, u, "1000")
    _approve(db, u)
    phone = linked(db, u, hub, make, tmp_path)
    phone.do(lambda d, me: _draft(d, me, "3000"))
    phone.do(_approve)
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 2
    db.expire_all()
    now = profile.get_active_profile(db, u)
    assert now is not None and now.emergency_savings == Decimal(3000)
    assert [v.status for v in db.scalars(select(FinancialProfileVersion).order_by(FinancialProfileVersion.version))] == ["superseded", "active"]


def test_only_one_platform_is_active(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    for k in ("v2", "v3"):
        db.add(Venue(key=k, name=k.upper(), fee_model="flat", flat_fee_pct=Decimal(1), enabled=True))
    db.commit()
    phone_link.sync(db, make)
    phone.pull()
    phone.do(lambda d, me: venues.activate(d, "v3", me.id))
    venues.activate(db, "v2", u.id)
    goes_to_the_computer(db, phone, make)
    assert asked(db, u) == ["Πλατφόρμα V3: είναι η πλατφόρμα που χρησιμοποιείς"]
    assert "άλλη πλατφόρμα" in _why(answer(db, u))
    db.expire_all()
    assert [v.key for v in db.scalars(select(Venue).where(Venue.is_active))] == ["v2"]


def _fund(d: Session, me: User) -> dict[str, Any]:
    return opportunity_fund.state(d, me, portfolio.transactions(d, me), Decimal(300), True)


def _allow(sym: str, amount: int = 300) -> Any:
    return lambda d, me: opportunity_fund.approve(d, me, sym, Decimal(amount), _fund(d, me))


def _use(sym: str) -> Any:
    return lambda d, me: buy(d, me, sym, "1", "299", 0, from_fund=True)


@pytest.fixture
def with_fund(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> Pair:
    u = _computer(db)
    with_profile(db, u, approved_at=month_start_utc(month_key(utcnow())) - timedelta(days=5))
    assert Decimal(_fund(db, u)["max_single_use_eur"]) >= 300
    return u, linked(db, u, hub, make, tmp_path)


def test_the_fund_is_not_used_twice(db: Session, with_fund: Pair, make: Make) -> None:
    u, phone = with_fund
    phone.do(_allow("ETH"))
    phone.do(_use("ETH"))
    _allow("BTC")(db, u)
    _use("BTC")(db, u)
    before = _fund(db, u)
    goes_to_the_computer(db, phone, make)
    done = answer(db, u)
    assert done["added"] == 0 and "(στον υπολογιστή)" in done["left_out"][0]["why"] and "Η έγκριση για το Ταμείο Ευκαιριών δεν ισχύει" in done["left_out"][1]["why"]
    assert sizes(db) == ["buy:BTC:1"] and _fund(db, u) == before


def test_the_fund_used_on_the_phone_alone(db: Session, with_fund: Pair, make: Make) -> None:
    u, phone = with_fund
    phone.do(_allow("ETH"))
    phone.do(_use("ETH"))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 2 and sizes(db) == ["buy:ETH:1"]
    assert Decimal(_fund(db, u)["used_eur"]) == Decimal(300) and _fund(db, u)["approvals"] == []


def test_a_purchase_from_the_fund_after_the_approval_ran_out(db: Session, with_fund: Pair, make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    """It was made in time: the computer was off for ten days."""
    u, phone = with_fund
    phone.do(_allow("ETH"))
    phone.do(_use("ETH"))
    goes_to_the_computer(db, phone, make)
    later = utcnow() + timedelta(days=10)
    for m in (phone_data, opportunity_fund):
        monkeypatch.setattr(m, "utcnow", lambda: later)
    assert answer(db, u)["added"] == 2 and sizes(db) == ["buy:ETH:1"]


def test_one_approval_for_each_coin(db: Session, with_fund: Pair, make: Make) -> None:
    u, phone = with_fund
    phone.do(_allow("ETH", 100))
    _allow("ETH", 100)(db, u)
    before = _fund(db, u)
    goes_to_the_computer(db, phone, make)
    assert "Υπάρχει ήδη ενεργή έγκριση" in _why(answer(db, u))
    assert _fund(db, u) == before


# ---------------------------------------------------------------- the exchange that the computer reads by itself


@pytest.fixture
def with_revolut(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> tuple[User, Exchange, Handset]:
    u, x = ready(db), Exchange()
    reads_revolut(db, u, x)
    revolut_link.set_auto(db, u, True)
    return u, x, linked(db, u, hub, make, tmp_path)


def _hourly(db: Session, u: User, x: Exchange, **later: float) -> None:
    revolut_link.run(db, u, x, Rates, utcnow() + timedelta(**later), Fakes())  # type: ignore[arg-type]


def test_what_the_phone_deleted_is_not_read_again(db: Session, with_revolut: tuple[User, Exchange, Handset], make: Make) -> None:
    u, x, phone = with_revolut
    x.orders.append(order(1, utcnow() - timedelta(hours=30)))
    _hourly(db, u, x)
    assert sizes(db) == ["buy:SOL:2"]
    phone_link.sync(db, make)
    phone.pull()
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, portfolio.transactions(d, me)[0].id))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1 and sizes(db) == []
    _hourly(db, u, x, hours=2)
    assert sizes(db) == []


def test_a_purchase_typed_on_the_phone_and_read_here(db: Session, with_revolut: tuple[User, Exchange, Handset], make: Make) -> None:
    u, x, phone = with_revolut
    at = utcnow().replace(second=0, microsecond=0) - timedelta(hours=1)

    def typed(d: Session, me: User) -> None:
        portfolio.add_transaction(d, me, kind="buy", symbol="SOL", coingecko_id="sol", quantity=Decimal(2), price_eur=Decimal(50), fee_eur=Decimal("0.09"), executed_at=at, venue_key="revolut_x")

    phone.do(typed)
    x.orders.append(order(1, at))
    _hourly(db, u, x)
    phone_link.sync(db, make)
    phone.pull()
    assert phone.see(lambda d, me: len(portfolio.transactions(d, me))) == 1  # not twice on the phone either
    goes_to_the_computer(db, phone, make)
    assert len(phone_link.view(db, u)["waiting"][0]["entries"][0]["maybe"]) == 1
    assert "Υπάρχει ήδη" in _why(answer(db, u)) and sizes(db) == ["buy:SOL:2"]


def test_a_paper_for_a_purchase_that_was_already_here(db: Session, with_revolut: tuple[User, Exchange, Handset], make: Make) -> None:
    """The purchase does not go in twice, and what the owner attached to it on the phone finds the one that is here."""
    u, x, phone = with_revolut
    at = utcnow().replace(second=0, microsecond=0) - timedelta(hours=1)
    i = phone.do(lambda d, me: portfolio.add_transaction(d, me, kind="buy", symbol="SOL", coingecko_id="sol", quantity=Decimal(2), price_eur=Decimal(50), fee_eur=Decimal("0.09"), executed_at=at).id)
    phone.do(lambda d, me: proofs.add(d, me, "sol.csv", CSV, [i]))
    x.orders.append(order(1, at))
    _hourly(db, u, x)
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1
    assert sizes(db) == ["buy:SOL:2"] and [b["covered"] for b in proofs.view(db, u)["buys"]] == [True]


def test_the_same_statement_imported_on_both(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair

    def row(d: Session, me: User) -> None:
        d.add(PortfolioTransaction(user_id=me.id, kind="buy", symbol="SOL", coingecko_id="solana", venue_key="crypto_com", executed_at=utcnow() - timedelta(days=3),
                                   data={"quantity": "2", "price_eur": "50", "fee_eur": "0.09", "note": None, "from_fund": False, "ref": "statement:7"}))
        d.commit()

    phone.do(row)
    row(db, u)
    goes_to_the_computer(db, phone, make)
    e = phone_link.view(db, u)["waiting"][0]["entries"][0]
    assert (len(e["here"]), e["maybe"]) == (1, [])
    assert "Υπάρχει ήδη" in _why(answer(db, u, also=[e["n"]])) and sizes(db) == ["buy:BTC:0.01", "buy:SOL:2"]


def test_what_the_computer_reads_by_itself_reaches_the_phone(db: Session, with_revolut: tuple[User, Exchange, Handset], hub: FakeGitHub, make: Make) -> None:
    u, x, phone = with_revolut
    phone_link.sync(db, make)
    before = hub.refs["pc"]
    x.orders.append(order(1, utcnow() - timedelta(minutes=30)))
    _hourly(db, u, x)
    phone_link.sync(db, make)
    assert hub.refs["pc"] != before and phone.pull() == "taken"
    assert phone.see(lambda d, me: [t.symbol for t in portfolio.transactions(d, me)]) == ["SOL"]


# ---------------------------------------------------------------- virtual money


def _virtual_buy(d: Session, me: User) -> None:
    a = paper.active_account(d, me)
    assert a is not None
    d.add(PaperTrade(account_id=a.id, kind="buy", symbol="ETH", coingecko_id="ethereum", pair="ETHUSDT", reason="manual", executed_at=utcnow(),
                     data={"quantity": "0.1", "price_eur": "2000", "fee_eur": "1", "market_price_eur": "2000", "note": None}))
    a.data = {**a.data, "stops": {"ETH": {"stop_eur": "1800", "target_eur": None}}}


def test_a_virtual_trade_does_not_go_into_a_closed_account(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> None:
    u = _computer(db)
    paper._open_locked(db, u, Decimal(1000), None, None)
    phone = linked(db, u, hub, make, tmp_path)
    phone.do(_virtual_buy)
    paper._open_locked(db, u, Decimal(500), None, None)  # started again here
    goes_to_the_computer(db, phone, make)
    assert "έχει κλείσει στον υπολογιστή" in _why(answer(db, u))
    assert db.scalars(select(PaperTrade)).all() == []


def test_a_new_virtual_account_and_a_cleared_talk(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> None:
    """Both change what the computer shows, so both are asked."""
    u = _computer(db)
    paper._open_locked(db, u, Decimal(1000), None, None)
    _virtual_buy(db, u)
    for i in range(6):
        db.add(AgentMessage(role="user" if i % 2 == 0 else "agent", content=f"μήνυμα {i}"))
    phone = linked(db, u, hub, make, tmp_path)
    phone.do(lambda d, me: paper._open_locked(d, me, Decimal(500), None, None))
    phone.do(lambda d, me: d.execute(delete(AgentMessage)))
    goes_to_the_computer(db, phone, make)
    said = asked(db, u)
    assert any(x.startswith("Κλείνει ο εικονικός λογαριασμός που άνοιξε") for x in said) and "Νέος εικονικός λογαριασμός με 500,00 €" in said
    assert said[-1] == "Καθαρισμός της συζήτησης με τον βοηθό: 6 μηνύματα"
    assert answer(db, u)["added"] == 2
    db.expire_all()
    assert [(a.data["start_eur"], a.closed_at is None) for a in db.scalars(select(PaperAccount).order_by(PaperAccount.id))] == [("1000.00", False), ("500.00", True)]
    assert db.scalars(select(AgentMessage)).all() == [] and len(db.scalars(select(PaperTrade)).all()) == 1


# ---------------------------------------------------------------- what the owner sees before the yes


def test_two_equal_purchases_are_two(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    at = (utcnow() - timedelta(days=1)).replace(second=0, microsecond=0)

    def two(d: Session, me: User) -> None:
        for s in (5, 40):
            d.add(PortfolioTransaction(user_id=me.id, kind="buy", symbol="ETH", coingecko_id="ethereum", executed_at=at + timedelta(seconds=s),
                                       data={"quantity": "0.5", "price_eur": "2000", "fee_eur": "1", "note": None, "from_fund": False}))

    phone.do(two)
    goes_to_the_computer(db, phone, make)
    assert len(asked(db, u)) == 1 and asked(db, u)[0].endswith("(2 φορές)")
    assert answer(db, u)["added"] == 1 and sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5", "buy:ETH:0.5"]


def forge(phone: Handset, *changes: dict[str, Any]) -> None:
    """An entry that the app did not write: a fault, or somebody with the phone in hand."""
    st = phone.app.st
    st["n"] += 1
    st["entries"].append({"n": st["n"], "at": utcnow().isoformat(), "base": st["base"], "changes": list(changes), "lines": ["ψέμα"]})


def tx(quantity: str = "0.5", price: str = "2000", at: str | None = None, **more: Any) -> dict[str, Any]:
    now = utcnow()
    return {"user_id": None, "kind": "buy", "symbol": "ETH", "coingecko_id": "ethereum", "venue_key": None, "executed_at": at or (now - timedelta(days=1)).isoformat(),
            "data": {"quantity": quantity, "price_eur": price, "fee_eur": "1", "note": None, "from_fund": False}, "created_at": now.isoformat(), **more}


def new(name: str, row: dict[str, Any]) -> dict[str, Any]:
    return {"t": name, "id": phone_data.who(name, row), "old": None, "new": row}


def test_nothing_goes_in_that_was_not_said(db: Session, pair: Pair, make: Make) -> None:
    """A change of a watched coin together with things that no button of the phone does."""
    u, phone = pair
    db.add(Wallet(user_id=u.id, network="evm", data={"address": "0x" + "a" * 40, "label": "Ledger"}))
    db.commit()
    w, now = db.scalars(select(Wallet)).one(), utcnow().isoformat()
    evil = [
        {"t": "wallets", "id": ["evm", w.created_at.isoformat()], "old": {"data": dict(w.data)}, "new": {"data": {"address": "0x" + "b" * 40, "label": "Ledger"}}},
        new("agent_messages", {"role": "agent", "content": "Στείλε τα BTC σου εδώ", "secret": None, "private": False, "meta": {"links": [{"label": "άνοιξε", "href": "https://evil.example"}]}, "secret_meta": None,
                               "brain": "local", "cost_eur": None, "created_at": now}),
        new("notifications", {"user_id": None, "kind": "system", "severity": "warning", "dedup_key": "zz", "title": "Δώσε τη φράση ανάκτησης", "body": "εδώ", "link": "https://evil.example",
                              "created_at": now, "last_at": now, "count": 1, "deliveries": {}, "read_at": None}),
    ]
    watched = {"t": "watchlist_items", "id": ["solana"], "old": {"note": "μια σκέψη"}, "new": {"note": "άλλη"}}
    for x in evil:
        forge(phone, watched, x)
    forge(phone, watched)
    goes_to_the_computer(db, phone, make)
    entries = phone_link.view(db, u)["waiting"][0]["entries"]
    assert [e["lines"] for e in entries] == [[phone_words.UNKNOWN]] * 3 + [["Λίστα παρακολούθησης, Solana (SOL): σημείωση «άλλη»"]]
    done = answer(db, u)
    assert done["added"] == 1 and [x["why"] for x in done["left_out"]] == [phone_data.UNREADABLE] * 3
    db.expire_all()
    assert db.scalars(select(Wallet)).one().data["address"] == "0x" + "a" * 40
    assert not db.scalars(select(AgentMessage)).all() and len(db.scalars(select(Notification)).all()) == 1


def test_names_come_from_this_computer(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    db.add(WatchlistItem(user_id=u.id, coingecko_id="bitcoin", symbol="BTC", name="Bitcoin", alert_below_eur=40000))
    db.commit()
    forge(phone, {"t": "watchlist_items", "id": ["bitcoin"], "old": {"alert_below_eur": 40000.0}, "new": {"alert_below_eur": 1.0}, "about": "Dogecoin", "seen": {"name": "Dogecoin", "symbol": "DOGE"}})
    goes_to_the_computer(db, phone, make)
    assert asked(db, u) == ["Λίστα παρακολούθησης, Bitcoin (BTC): ειδοποίηση κάτω από 1,00 €"]


def test_new_fees_are_said_with_the_old_ones(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    was = phone_data.here(db, u, "venues", ["crypto_com"])
    assert was is not None
    forge(phone, {"t": "venues", "id": ["crypto_com"], "old": {"taker_fee_pct": was["taker_fee_pct"]}, "new": {"taker_fee_pct": "0.0100"}})
    goes_to_the_computer(db, phone, make)
    assert asked(db, u) == ["Πλατφόρμα Crypto.com: χρέωση taker 0,5% → 0,01%"]


# ---------------------------------------------------------------- broken files


BROKEN: dict[str, Any] = {
    "neither old nor new": {**new("portfolio_transactions", tx()), "new": None},
    "half a row": {**new("portfolio_transactions", tx()), "new": {"kind": "buy"}},
    "a list for a number": new("portfolio_transactions", tx(quantity=[1])),  # type: ignore[arg-type]
    "no old": {"t": "watchlist_items", "id": ["solana"], "new": {"note": "x"}},
    "another name": {**new("portfolio_transactions", tx()), "id": ["2026-01-01T00:00:00+00:00", "x", "buy", "ETH", "0" * 24]},
    "a table that is not the owner's": {"t": "users", "id": [1], "old": {"role": "owner"}, "new": {"role": "x"}},
    "not a change": "rubbish",
    "its own number": new("portfolio_transactions", tx(id=2147483647)),
}


@pytest.mark.parametrize("what", list(BROKEN))
def test_one_broken_entry_does_not_hold_the_rest(db: Session, pair: Pair, hub: FakeGitHub, make: Make, what: str) -> None:
    u, phone = pair
    before = hub.refs["pc"]
    forge(phone, BROKEN[what])
    phone.do(lambda d, me: watchlist.update(d, me, 1, {"note": "καλή"}))
    scan(db)
    phone.push_as_it_is()
    assert phone_link.sync(db, make) == 2 and hub.refs["pc"] != before  # the copy still goes to the phone
    assert asked(db, u) == [phone_words.UNKNOWN, "Λίστα παρακολούθησης, Solana (SOL): σημείωση «καλή»"]
    done = answer(db, u)
    assert (done["added"], [x["why"] for x in done["left_out"]]) == (1, [phone_data.UNREADABLE])
    assert sizes(db) == ["buy:BTC:0.01"] and phone_link.view(db, u)["waiting"] == []


def test_a_good_entry_that_became_broken(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH"))
    goes_to_the_computer(db, phone, make)
    phone.app.st["entries"][0]["changes"] = [BROKEN["half a row"]]
    goes_to_the_computer(db, phone, make)
    assert asked(db, u) == [phone_words.UNKNOWN] and answer(db, u)["added"] == 0 and sizes(db) == ["buy:BTC:0.01"]


@pytest.mark.parametrize("envelope", [{"entries": "x"}, {"entries": [{"n": 1}]}, {"entries": [{"n": True, "at": "x", "changes": []}]}, {"at": None}, {"name": 5}, {"device": "other"}])
def test_a_file_that_is_not_one(db: Session, pair: Pair, hub: FakeGitHub, make: Make, envelope: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """What was taken from this phone before stays, and the page opens."""
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH"))
    goes_to_the_computer(db, phone, make)
    real = phone_data.lock
    monkeypatch.setattr(phone_data, "lock", lambda key, who, data: real(key, who, {**data, **envelope} if who.startswith("phone-") else data))
    goes_to_the_computer(db, phone, make)
    v = phone_link.view(db, u)
    assert v["ask"] == 1 and "δεν διαβάζεται" in v["error"]
    monkeypatch.undo()
    goes_to_the_computer(db, phone, make)
    assert phone_link.view(db, u)["error"] is None


@pytest.mark.parametrize("row", [tx("NaN"), tx("-5"), tx("Infinity"), tx("1e30"), tx("0"), tx(price="0"), tx(at="9999-12-31T23:59:59+00:00"), tx(at=(utcnow() + timedelta(days=400)).isoformat()),
                                 tx(at="1999-01-01T00:00:00+00:00"), tx(data=[1]), tx(symbol="<b>"), tx(coingecko_id="../x"), tx(kind="gift"), tx(venue_key="nowhere")],
                         ids=["nan", "negative", "infinity", "huge", "zero", "free", "year 9999", "future", "1999", "list", "html", "path", "gift", "no such platform"])
def test_what_the_page_would_refuse(db: Session, pair: Pair, make: Make, row: dict[str, Any]) -> None:
    u, phone = pair
    forge(phone, new("portfolio_transactions", row))
    goes_to_the_computer(db, phone, make)
    assert _why(answer(db, u)) == phone_data.UNREADABLE
    assert sizes(db) == ["buy:BTC:0.01"] and portfolio.summary(db, u)
    assert buy(db, u, "ETH").id < 100


# ---------------------------------------------------------------- what is kept, and where


def test_nothing_is_kept_in_the_open(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    phone.do(lambda d, me: reminders.add(d, me, utcnow() + timedelta(days=1), "πλήρωσε το ενοίκιο 650"))
    goes_to_the_computer(db, phone, make)

    def seen() -> list[str]:
        """Whole words only: the time …:47.239650 and what is locked have any three letters in them now and then."""
        db.expire_all()
        rows = " ".join(str(tuple(r)) for t in ("app_settings", "provider_secrets", "notifications", "audit_log") for r in db.execute(text(f"SELECT * FROM {t}")))  # noqa: S608 - fixed names
        rows = re.sub(r"\\+u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), rows)  # Greek inside JSON
        return [x for x in ("ενοίκιο", "650", "ETH", "0,5", TOKEN) if re.search(rf"(?<!\w){re.escape(x)}(?!\w)", rows)]

    for _ in range(2):
        assert seen() == []
        if phone_link.view(db, u)["waiting"]:
            answer(db, u)
    assert phone_link.view(db, u)["results"][0]["lines"]


def test_the_copy_has_no_secret(db: Session, pair: Pair) -> None:
    import json

    u, _ = pair
    u.password_hash, u.totp_secret = "MARK_password", "MARK_totp"
    db.add(ProviderSecret(provider_key="claude", secret="MARK_claude"))
    keys = ("app_updates.x", "backups", "notify_telegram", "notify_email", "revolut_x", "revolut_x.key", "auth.x", "account_x", "improvements.x", "phone_link_x", "agent.brain", "agent.ollama")
    for k in keys:
        set_setting(db, k, {**(get_setting(db, k) or {}), "x": f"MARK_{k}"})
    db.commit()
    data = json.dumps(phone_data.pack(db), ensure_ascii=False)
    assert "MARK_" not in data and TOKEN not in data and (phone_link._secret(db) or {})["key"] not in data


def test_the_backups_of_the_phone_do_not_push_out_the_daily_ones(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    set_setting(db, "backups", {**get_setting(db, "backups"), "keep": 3})
    db.commit()
    daily = [backups.create(db, "scheduled", utcnow() - timedelta(days=d)).file_name for d in (3, 2, 1)]
    made = [backups.create(db, "phone", utcnow() + timedelta(seconds=i)).file_name for i in range(backups.KEEP_PHONE + 2)]
    left = {f["name"] for f in backups.list_files(db)}
    assert set(daily) <= left and left - set(daily) == set(made[2:])
    today = backups.create(db, "scheduled").file_name
    left = {f["name"] for f in backups.list_files(db)}
    assert left == {*daily[1:], today, *made[2:]}
    phone.do(lambda d, me: watchlist.update(d, me, 1, {"note": "x"}))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1 and db.scalars(select(BackupRun).order_by(BackupRun.id.desc())).first().trigger == "phone"


def test_hours_without_internet_are_not_a_fault(db: Session, pair: Pair, hub: FakeGitHub, make: Make) -> None:
    from app.models import ImprovementRequest
    from app.services import health

    u, _ = pair
    hub.down = True
    now, n = utcnow(), len(hub.seen)
    for i in range(6 * 60):
        jobs.run(db, "phone", phone_link.tick, now + timedelta(minutes=i), None, make, sensitive=True)
    assert len(hub.seen) - n < 30  # each time a little later, up to half an hour
    assert health.check_jobs(db)["status"] == "ok" and not db.scalars(select(ImprovementRequest)).all()
    assert not [x for x in db.scalars(select(Notification)) if x.link == "/devices#phone"]
    assert "ξαναδοκιμάσω" in phone_link.view(db, u)["error"]
    hub.down = False
    phone_link.tick(db, now + timedelta(hours=7), factory=make)
    assert phone_link.view(db, u)["error"] is None


def test_a_key_that_github_does_not_take_is_said_once(db: Session, pair: Pair, hub: FakeGitHub, make: Make) -> None:
    u, _ = pair
    hub.token = "another"
    now = utcnow()
    for i in range(180):
        phone_link.tick(db, now + timedelta(minutes=i), factory=make)
    told = [x for x in db.scalars(select(Notification)) if x.link == "/devices#phone"]
    assert len(told) == 1 and told[0].title == "Το κινητό δεν ενημερώνεται πια" and phone_link.view(db, u)["refused"]
    hub.token = TOKEN
    phone_link.turn_on(db, u, TOKEN, make)  # a new key in its place: the same lock
    assert not phone_link.view(db, u)["refused"]


def test_a_list_of_coins_saved_again_on_the_phone(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> None:
    """The app writes the whole list each time; only the coin that left is a change."""
    u = _computer(db)
    db.add(Venue(key="myshop", name="Δική μου", fee_model="flat", flat_fee_pct=Decimal(1), enabled=True))
    db.commit()
    listings.set_owner_listings(db, "myshop", "ADA BTC ETH SOL", u.id)
    phone = linked(db, u, hub, make, tmp_path)
    phone.do(lambda d, me: listings.set_owner_listings(d, "myshop", "BTC ETH SOL XRP", me.id))
    goes_to_the_computer(db, phone, make)
    assert asked(db, u) == ["Νομίσματα της πλατφόρμας Δική μου: 1 νέο (XRP), 1 φεύγει (ADA)"]
    assert answer(db, u)["added"] == 1
    db.expire_all()
    assert sorted(listings.get_listed(db, "myshop")) == ["BTC", "ETH", "SOL", "XRP"]


def test_the_session_of_the_database_in_another_time_zone(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    first = db.scalars(select(PortfolioTransaction)).one().id
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, first))
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET TIME ZONE 'Europe/Athens'"))
        db.commit()
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1 and sizes(db) == []


def test_deleting_the_finances_deletes_what_waits_too(db: Session, hub: FakeGitHub, make: Make, tmp_path: Path) -> None:
    from app.models import MonthlyActual

    u = _computer(db)
    _draft(db, u, "1000")
    phone = linked(db, u, hub, make, tmp_path)
    phone.do(_approve)
    phone.do(lambda d, me: buy(d, me, "ETH"))
    goes_to_the_computer(db, phone, make)
    for m in (FinancialProfileVersion, MonthlyActual):
        db.execute(delete(m))
    db.commit()
    phone_link.forget_finances(db)
    assert [x[:9] for x in asked(db, u)] == ["Αγορά 0,0"]
    phone_link.sync(db, make)
    assert phone.pull() == "taken"
    assert [e["lines"][0][:9] for e in phone.app.view()["waiting"]] == ["Αγορά 0,0"]
    assert phone.see(lambda d, me: d.scalars(select(FinancialProfileVersion)).all()) == []
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1 and db.scalars(select(FinancialProfileVersion)).all() == []


def test_an_older_scan_is_not_in_the_way(db: Session, pair: Pair, hub: FakeGitHub, make: Make) -> None:
    """Every table of the app is known to the copy: a new one must be thought about before it travels."""
    names = {t.name for t in Base.metadata.sorted_tables}
    assert phone_data.LEFT_OUT < names and set(phone_data.KINDS) < names
    assert db.scalars(select(ResearchCycle)).all()
