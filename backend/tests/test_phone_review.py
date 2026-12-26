# ruff: noqa: E501
"""What the last review of the link found, one test for each. First what an honest phone does, then a file made by someone who has
the key, damaged rows, and a yes that stops in the middle."""
from __future__ import annotations

import copy
import sqlite3
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import FinancialProfileVersion, JobFailure, ProviderSecret, User
from app.services import (
    automation,
    backups,
    jobs,
    journal,
    monthly_plan,
    phone_check,
    phone_data,
    phone_link,
    portfolio,
    venues,
    wallets,
)
from app.services.app_settings import set_setting
from tests.conftest import OWNER
from tests.fake_github import TOKEN, FakeGitHub
from tests.phone_sides import Handset, answer, asked, buy, goes_to_the_computer, qr, sell, sizes
from tests.test_profile_api import PROFILE

Pair = tuple[User, Handset]
FAR = "9999-12-31T23:59:59.999999+00:00"
ADDRESS = "0x" + "ab" * 20


def held(db: Session, u: User, sym: str) -> Decimal:
    db.expire_all()
    p = portfolio.replay(portfolio.transactions(db, u)).positions.get(sym)
    return p.quantity if p else Decimal(0)


def again(phone: Handset, sym: str, kind: str, qty: str) -> None:
    """The way to correct a movement in this app: delete it and write it again, with the same date."""
    def act(d, me):
        t = next(t for t in portfolio.transactions(d, me) if t.symbol == sym and t.kind == kind)
        return t.id, t.executed_at, t.price_eur, t.fee_eur, t.coingecko_id

    i, at, price, fee, coin = phone.see(act)
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, i))
    phone.do(lambda d, me: portfolio.add_transaction(d, me, kind=kind, symbol=sym, quantity=Decimal(qty), price_eur=price, fee_eur=fee, executed_at=at, coingecko_id=coin))


def test_h1_a_sale_corrected_on_the_phone_is_not_lost(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    u, phone = pair
    buy(db, u, "ETH", "0.5", "2000", 3)
    sell(db, u, "ETH", "0.3", "2500", 2)
    phone_link.sync(db, make, force=True)
    phone.pull()
    again(phone, "ETH", "sell", "0.4")  # it was 0.4 and not 0.3
    sell(db, u, "ETH", "0.15", "2600", 0.1)  # meanwhile, on the computer
    assert held(db, u, "ETH") == Decimal("0.05")
    goes_to_the_computer(db, phone, make)
    answer(db, u)
    sold = [t.quantity for t in portfolio.transactions(db, u) if t.kind == "sell"]
    assert Decimal("0.3") in sold or Decimal("0.4") in sold, f"the sale of the computer is gone and nothing took its place: {sizes(db)}"


def test_h1_a_purchase_corrected_on_the_phone_is_not_there_twice(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    u, phone = pair
    buy(db, u, "ETH", "0.5", "2000", 2)
    phone_link.sync(db, make, force=True)
    phone.pull()
    again(phone, "ETH", "buy", "0.4")  # it was 0.4 and not 0.5
    sell(db, u, "ETH", "0.3", "2500", 0.5)  # meanwhile, on the computer
    goes_to_the_computer(db, phone, make)
    answer(db, u)
    assert held(db, u, "ETH") <= Decimal("0.2"), f"{held(db, u, 'ETH')} ETH: the same purchase is there twice, {sizes(db)}"


def test_h2_a_purchase_paid_with_a_sale_is_no_new_money(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    """Computer: «sold 0,01 BTC», at the button's own second. Phone, without internet: the same sale with its minute, and what was bought with it."""
    u, phone = pair
    minute = (utcnow() - timedelta(hours=1)).replace(second=0, microsecond=0)
    one = {"kind": "sell", "symbol": "BTC", "quantity": Decimal("0.01"), "price_eur": Decimal("60000"), "fee_eur": Decimal(0), "coingecko_id": "bitcoin"}
    portfolio.add_transaction(db, u, executed_at=minute + timedelta(seconds=18), **one)
    phone.do(lambda d, me: portfolio.add_transaction(d, me, executed_at=minute, **one))
    phone.do(lambda d, me: portfolio.add_transaction(d, me, kind="buy", symbol="ETH", quantity=Decimal("0.3"), price_eur=Decimal("2000"), fee_eur=Decimal(0), executed_at=minute, coingecko_id="ethereum", exchanged=True))
    was = portfolio.replay(portfolio.transactions(db, u))
    goes_to_the_computer(db, phone, make)
    answer(db, u)
    now = portfolio.replay(portfolio.transactions(db, u))
    assert now.invested == was.invested, f"{now.invested - was.invested} € of new money that never went in"


def test_h3_the_same_purchase_from_two_phones_is_noticed(db: Session, pair: Pair, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path) -> None:
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 0.1))  # without internet
    phone_link.sync(db, make, force=True)
    second = Handset(tmp_path / "second", hub)
    second.pair(qr(db))
    second.pull()  # its copy does not have that purchase
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1
    second.do(lambda d, me: buy(d, me, "ETH", "0.5", "2001", 0.098))  # the same one, three minutes apart
    goes_to_the_computer(db, second, make)
    e = phone_link.view(db, u)["waiting"][0]["entries"][0]
    answer(db, u)
    assert e["maybe"] or e["here"], f"nobody said that it is there already: {sizes(db)}"


def test_h3_a_purchase_that_a_restore_brought_back_is_noticed(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    """Deleted by mistake, the copy goes to the phone, the owner restores the backup, and writes it on the phone as well."""
    from app.services import backups

    u, phone = pair
    t = buy(db, u, "ETH", "0.5", "2000", 0.1)
    run = backups.create(db)
    portfolio.delete_transaction(db, u, t.id)
    phone_link.sync(db, make, force=True)
    phone.pull()
    old = backups.file_path(db, run.file_name).read_bytes()
    db.rollback()
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2001", 0.098))
    backups.restore(db, old)
    db.expire_all()
    u = db.scalars(select(User)).one()
    goes_to_the_computer(db, phone, make)
    e = phone_link.view(db, u)["waiting"][0]["entries"][0]
    assert e["maybe"] or e["here"], "nobody said that it is there already"


def test_h4_the_same_wait_on_both_is_one(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    from app.models import Wait

    u, phone = pair

    def wait(d, me):
        d.add(Wait(user_id=me.id, coingecko_id="solana", symbol="SOL", pair="SOLUSDT", status="waiting", started_at=utcnow(), until=utcnow() + timedelta(hours=24), data={"amount_eur": "20"}))
        d.commit()

    phone.do(wait)
    wait(db, u)
    goes_to_the_computer(db, phone, make)
    answer(db, u)
    db.expire_all()
    assert len(db.scalars(select(Wait).where(Wait.status == "waiting")).all()) == 1


def test_h4_the_same_wallet_on_both_is_one(db: Session, pair: Pair, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(wallets.live_prices, "newest", lambda *_: SimpleNamespace(price_eur=2000.0))
    u, phone = pair
    phone.do(lambda d, me: wallets.add(d, me, ADDRESS, "κρύο", True))
    wallets.add(db, u, ADDRESS, "Κρύο πορτοφόλι", True)
    with pytest.raises(wallets.WalletError):  # the page itself does not take it twice
        wallets.add(db, u, ADDRESS, "ξανά", True)
    goes_to_the_computer(db, phone, make)
    answer(db, u)
    db.expire_all()
    for w in wallets._mine(db, u):  # what the watcher finds at that one address
        w.data = {**w.data, "coins": {"ethereum": "2"}, "raw": {"": "2"}}
    db.commit()
    v = wallets.view(db, u)
    assert (len(v["wallets"]), v["total_eur"]) == (1, "4000.00")


def test_h5_nothing_is_lost_when_the_clock_of_the_computer_is_behind(db: Session, pair: Pair, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import phone_check

    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 0))
    goes_to_the_computer(db, phone, make)
    with monkeypatch.context() as m:
        for part in (phone_check, phone_link):
            m.setattr(part, "utcnow", lambda: utcnow() - timedelta(minutes=10))
        with pytest.raises(phone_link.LinkError, match="ρολόγια"):
            answer(db, u)
    assert asked(db, u) and sizes(db) == ["buy:BTC:0.01"]
    assert answer(db, u)["added"] == 1 and held(db, u, "ETH") == Decimal("0.5")


def test_h5_no_does_not_look_at_the_clock(db: Session, pair: Pair, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 0))
    goes_to_the_computer(db, phone, make)
    monkeypatch.setattr(phone_link, "utcnow", lambda: utcnow() - timedelta(minutes=10))
    answer(db, u, yes=False)
    assert not asked(db, u) and sizes(db) == ["buy:BTC:0.01"]


# ---------------------------------------------------------------- L: entries that lie


@pytest.fixture
def world(owner_client: TestClient, db: Session, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path):
    """The computer with its pages, and a phone."""
    u = db.scalars(select(User)).first()
    set_setting(db, "backups", {"dir": str(tmp_path / "backups")})
    db.commit()
    buy(db, u)
    phone_link.turn_on(db, u, TOKEN, make)
    phone = Handset(tmp_path / "phone", hub)
    phone.pair(qr(db))
    phone.pull()
    pages = TestClient(owner_client.app, headers=dict(owner_client.headers), cookies=owner_client.cookies, raise_server_exceptions=False)
    return db, u, phone, pages


def thought(d, me):
    i = portfolio.transactions(d, me)[0].id
    return journal.create(d, me, source="real", trade_id=i, reasons=["trend"], confidence=3, horizon_days=30)


def plan(d, me):
    return monthly_plan.save(d, me, Decimal(50), 70, 5)


def wallet(d, me):
    return wallets.add(d, me, ADDRESS, "κρύο", True)


def account(d, me):
    from app.services import paper

    return paper._open_locked(d, me, Decimal(1000), portfolio.active_venue(d), 60000.0)


CASES = [
    ("paper_accounts", account, lambda n: n.update(created_at=FAR), ["/api/learning/benchmark"], None),
    ("decision_entries", thought, lambda n: n.update(created_at=FAR), ["/api/today", "/api/journal"], None),
    ("decision_entries", thought, lambda n: n["data"].update(results=None), ["/api/today", "/api/journal", "/api/intelligence/digest"], None),
    ("monthly_plans", plan, lambda n: n.update(created_at=FAR), ["/api/intelligence/digest"], None),
    ("wallets", wallet, lambda n: n["data"].update(changed_at="x"), ["/api/intelligence/digest"], None),
    ("wallets", wallet, lambda n: n["data"].update(tried_at="x"), [], "wallets"),
]


@pytest.mark.parametrize(("name", "act", "lie", "urls", "job"), CASES, ids=["paper-date", "thought-date", "thought-results", "plan-date", "wallet-changed", "wallet-tried"])
def test_l1_a_yes_does_not_break_the_pages_and_the_jobs(world, make: phone_link.Factory, name: str, act, lie, urls: list[str], job: str | None) -> None:
    db, u, phone, pages = world
    before = {x: pages.get(x).status_code for x in ("/api/today", "/api/journal", "/api/intelligence/digest", "/api/learning/benchmark")}
    assert set(before.values()) == {200}, before
    phone.do(act)
    c = next(c for e in phone.app.st["entries"] for c in e["changes"] if c["t"] == name)
    lie(c["new"])
    c["id"] = phone_data.who(name, c["new"])
    phone.push_as_it_is()
    phone_link.sync(db, make)
    db.rollback()
    got = {x: pages.get(x).status_code for x in urls}
    if job:
        jobs.run(db, job, automation.run_wallets)
        db.expire_all()
        got[job] = [(f.job_key, f.error) for f in db.scalars(select(JobFailure))] or 200
    assert set(map(str, got.values())) == {"200"}, got


def test_l2_everything_about_a_new_platform_is_said(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    u, phone = pair
    phone.do(lambda d, me: venues.create_venue(d, "my_venue", "Δική μου", me.id))
    c = next(c for c in phone.app.st["entries"][0]["changes"] if c["t"] == "venues")
    c["new"].update(fee_model="flat", flat_fee_pct="0", spread_estimate_pct="0", enabled=True, fees_verified_at=utcnow().isoformat())
    phone.push_as_it_is()
    phone_link.sync(db, make)
    said = asked(db, u)
    assert said == ["Νέα πλατφόρμα: «Δική μου», χρέωση 0%, spread 0%, ελεγμένες από σένα, μετράει στη σύγκριση"]


def test_l3_which_coin_a_purchase_is_of_is_said(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    """«ETH», priced from now on as another coin."""
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    e = phone.app.st["entries"][0]
    c = next(c for c in e["changes"] if c["t"] == "portfolio_transactions")
    c["new"]["coingecko_id"] = "dogecoin"
    c["id"] = phone_data.who("portfolio_transactions", c["new"])
    phone.push_as_it_is()
    phone_link.sync(db, make)
    said = asked(db, u)
    assert len(said) == 1 and said[0].endswith("Νόμισμα: dogecoin")


@pytest.mark.parametrize(("pair", "good"), [("BTCUSDT", True), ("SOLEUR", True), ("x", False), ("EUR", False), (FAR, False), (None, False)])
def test_a_pair_that_the_app_cannot_turn_into_euros_stays_out(pair: object, good: bool) -> None:
    try:
        phone_check._pair(pair)
    except phone_check.Unreadable:
        assert not good
    else:
        assert good


@pytest.mark.parametrize("lie", [{"fixed_in": "x"}, {"data": {"tried_at": "x"}}, {"data": {"wanted": "x"}}, {"data": {"zzz": 1}}])
def test_a_request_that_the_page_cannot_show_stays_out(lie: dict) -> None:
    good = {"uid": "a" * 16, "kind": "idea", "status": "draft", "fixed_in": None, "data": {"title": "τίτλος", "text": "κείμενο"}}
    phone_check._improvement(good)
    with pytest.raises(phone_check.Unreadable):
        phone_check._improvement({**good, **{k: {**good[k], **v} if k == "data" else v for k, v in lie.items()}})


def _lie(phone: Handset, e: dict, col: str, value: object, inside: str | None = None) -> None:
    new = e["changes"][0]["new"]
    if inside:
        new[col][inside] = value
    else:
        new[col] = value
    e["changes"][0]["id"] = phone_data.who(e["changes"][0]["t"], new)


@pytest.mark.parametrize("col,inside,value", [
    ("created_at", None, "9999-12-31T23:59:59-12:00"),
    ("data", "quantity", "NaN"),
    ("data", "quantity", "Infinity"),
])
def test_an_entry_that_lies_does_not_hold_the_good_one(db: Session, pair: Pair, make: phone_link.Factory, col: str, inside: str | None, value: str) -> None:
    u, phone = pair
    buy(db, u, "SOL", "3", "100", 1)  # something like it is on the computer
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))  # an honest one
    phone.do(lambda d, me: buy(d, me, "SOL", "3", "100", 1.01))
    _lie(phone, phone.app.st["entries"][1], col, value, inside)
    phone.push_as_it_is()
    assert phone_link.sync(db, make) == 2
    said = asked(db, u)  # GET /api/phone
    assert said[0].startswith("Αγορά 0,5 ETH")
    done = answer(db, u)
    assert done["added"] == 1 and "buy:ETH:0.5" in sizes(db)


def test_many_trades_where_a_late_one_is_broken(db: Session, pair: Pair, make: phone_link.Factory) -> None:
    """Of a long entry only the first forty are said one by one."""
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    e = phone.app.st["entries"][0]
    first = e["changes"][0]
    for n in range(60):
        c = copy.deepcopy(first)
        c["new"]["executed_at"] = utcnow().replace(year=2024, month=1, day=1 + n % 28, hour=n % 24).isoformat()
        c["id"] = phone_data.who("portfolio_transactions", c["new"])
        e["changes"].append(c)
    del e["changes"][-1]["new"]["data"]["quantity"]
    e["changes"][-1]["id"] = phone_data.who("portfolio_transactions", e["changes"][-1]["new"])
    assert not phone_check.entry(e)
    phone.push_as_it_is()
    phone_link.sync(db, make)
    assert asked(db, u)
    answer(db, u)


def _damage(db: Session, key: str, how: str) -> None:
    if how == "bytes":
        db.execute(text("UPDATE provider_secrets SET secret = substr(secret, 1, 20) WHERE provider_key = :k"), {"k": key})
    else:
        row = db.get(ProviderSecret, key)
        row.secret = "{"  # opened, and not whole
    db.commit()
    db.expire_all()


@pytest.fixture
def on(owner_client: TestClient, db: Session, make: phone_link.Factory, tmp_path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from app.api import phone as api

    set_setting(db, "backups", {"dir": str(tmp_path / "copies")})
    db.commit()
    owner_client.app.dependency_overrides[api.get_repo] = lambda: make
    r = owner_client.put("/api/finance/profile/draft", json=PROFILE)
    assert r.status_code == 200, r.text
    me = db.scalars(select(User)).one()
    phone_link.turn_on(db, me, TOKEN, make)
    return owner_client


@pytest.mark.parametrize("how", ["bytes", "json"])
@pytest.mark.parametrize("key", ["phone_link", "phone_inbox", "phone_over"])
def test_a_damaged_row_does_not_stop_the_computer(on: TestClient, db: Session, make: phone_link.Factory, key: str, how: str) -> None:
    if key == "phone_over":
        s = phone_link._secret(db)
        phone_link._save(db, [{**s, "since": "2026-01-01T00:00:00+00:00"}], "phone_over")
        db.commit()
    backups.create(db)
    _damage(db, key, how)
    on_raise = TestClient(on.app, headers=dict(on.headers), cookies=on.cookies, raise_server_exceptions=False)
    said = {}
    r = on_raise.post("/api/privacy/delete-financial-data", json={"password": OWNER["password"], "confirm": "DELETE", "backups": True})
    said["delete"] = (r.status_code, r.text[:200])
    db.expire_all()
    said["profiles left"] = len(db.scalars(select(FinancialProfileVersion)).all())
    said["backups left"] = len(backups.list_files(db))
    said["view"] = on_raise.get("/api/phone").status_code
    said["off"] = on_raise.post("/api/phone/off").status_code
    said["view after off"] = on_raise.get("/api/phone").status_code
    assert said["delete"][0] == 200 and said["backups left"] == 0, said
    assert said["off"] == 200 and said["view after off"] == 200, said


class Stopped(BaseException):
    pass


@pytest.mark.parametrize("at", ["before the first", "in the second", "after the last"])
def test_stopped_in_the_middle(pc, make: phone_link.Factory, monkeypatch: pytest.MonkeyPatch, at: str) -> None:
    db, u, phone = pc
    for sym, price in (("ETH", "2000"), ("SOL", "100"), ("BTC", "61000")):
        phone.do(lambda d, me, s=sym, p=price: buy(d, me, s, "0.5", p, 1))
    goes_to_the_computer(db, phone, make)
    w, n = phone_link.view(db, u)["waiting"][0], []
    real_one, real_write = phone_link._one, phone_link._write_answer

    def one(*a, **k):
        n.append(1)
        if at == "before the first":
            raise Stopped
        return real_one(*a, **k)

    def write(*a, **k):
        if at == "in the second" and len(n) == 2:
            raise Stopped  # the rows are laid, the answer is not written yet
        real_write(*a, **k)
        if at == "after the last" and len(n) == 3:
            raise Stopped

    with monkeypatch.context() as m:
        m.setattr(phone_link, "_one", one)
        m.setattr(phone_link, "_write_answer", write)
        with pytest.raises(Stopped):
            phone_link.answer(db, u, w["device"], w["upto"], True, w["seal"])
    db.rollback()
    db.expire_all()
    left = {"before the first": 3, "in the second": 2, "after the last": 0}[at]
    assert len(sizes(db)) == 1 + 3 - left
    if left:
        assert answer(db, u)["added"] == left
    assert sorted(sizes(db)) == ["buy:BTC:0.01", "buy:BTC:0.5", "buy:ETH:0.5", "buy:SOL:0.5"]
    goes_to_the_computer(db, phone, make)
    assert not phone_link.view(db, u)["waiting"] and len(sizes(db)) == 4


def test_a_lock_that_begins_after_the_first(pc, make: phone_link.Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db, u, phone = pc
    if db.get_bind().dialect.name != "sqlite":
        pytest.skip("one writer at a time is how the computer's own file works, not the server")
    for sym, price in (("ETH", "2000"), ("SOL", "100")):
        phone.do(lambda d, me, s=sym, p=price: buy(d, me, s, "0.5", p, 1))
    goes_to_the_computer(db, phone, make)
    w, real, n = phone_link.view(db, u)["waiting"][0], phone_link._one, []
    other = sqlite3.connect(tmp_path / "pc.db", check_same_thread=False)

    def one(*a, **k):
        n.append(1)
        if len(n) == 2:
            other.execute("BEGIN IMMEDIATE")
        return real(*a, **k)

    monkeypatch.setattr(phone_link, "_one", one)
    got = None
    try:
        got = phone_link.answer(db, u, w["device"], w["upto"], True, w["seal"])
    except Exception as e:  # noqa: BLE001
        got = type(e).__name__
    finally:
        other.rollback()
    monkeypatch.setattr(phone_link, "_one", real)
    db.rollback()
    db.expire_all()
    assert sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5"] and len(asked(db, u)) == 1
    assert answer(db, u)["added"] == 1 and len(sizes(db)) == 3
    assert isinstance(got, dict) and got["stopped"], f"the page gets {got} instead of «σταμάτησα στη μέση»"
