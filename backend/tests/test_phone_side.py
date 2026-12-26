# ruff: noqa: E501
"""The phone alone: lost, with no room to keep what was written, without internet, with old or strange copies."""

from __future__ import annotations

import copy
import io
import json
import shutil
import sys
import time
import zipfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core import db as core_db
from app.core.db import Base, session_factory, utcnow
from app.main import create_app
from app.models import MarketPicture, NewsItem, PortfolioTransaction, ResearchCycle, User, WatchlistItem
from app.providers import base
from app.providers.futures import BinanceFutures, KrakenFutures
from app.providers.rss import RssFeed
from app.schemas.finance import MonthActual
from app.services import (
    actuals,
    landscape,
    news,
    phone_data,
    phone_link,
    portfolio,
    proofs,
    research,
)
from tests.fake_github import TOKEN, FakeGitHub
from tests.phone_sides import Handset, answer, asked, buy, goes_to_the_computer, qr, sizes

Pair = tuple[User, Handset]
Make = phone_link.Factory


# ---------------------------------------------------------------- a phone that was lost


@pytest.mark.parametrize("links", [1, 3])
def test_a_lost_phone_is_emptied_also_after_a_new_link(db: Session, pair: Pair, hub: FakeGitHub, make: Make, tmp_path: Path, links: int) -> None:
    u, lost = pair
    lost.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    lost.push()
    for i in range(links):  # the owner opens it again for the new phone, before the old one is ever switched on
        assert phone_link.turn_off(db, u, make)
        phone_link.turn_on(db, u, TOKEN, make)
        phone = Handset(tmp_path / f"new{i}", hub)
        phone.pair(qr(db))
        assert phone.pull() == "taken"
    assert lost.pull() == "over"
    assert not lost.app.paired and lost.app.view()["waiting"] == []
    with lost.side.here(), session_factory()() as d:
        assert not d.scalars(select(User)).all() and not d.scalars(select(PortfolioTransaction)).all()
    phone.do(lambda d, me: buy(d, me, "SOL", "1", "150", 1))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1 and sizes(db) == ["buy:BTC:0.01", "buy:SOL:1"]
    assert phone.pull() == "same" or phone.app.paired


# ---------------------------------------------------------------- what was written did not fit in the browser


def _kept(phone: Handset, where: Path) -> None:
    """What the browser has stored."""
    with phone.side.here():
        core_db.get_engine().dispose()
    shutil.copytree(phone.folder, where)


def _opened_from(phone: Handset, where: Path) -> None:
    """The app opens again and finds what was stored last."""
    with phone.side.here():
        core_db.get_engine().dispose()
    shutil.rmtree(phone.folder)
    shutil.copytree(where, phone.folder)
    phone.closed_and_opened()


def test_a_number_that_was_used_is_not_used_again(db: Session, pair: Pair, make: Make, tmp_path: Path) -> None:
    """The browser had no room and lost the last purchase, after it was sent and got its yes. The next one takes its number."""
    u, phone = pair
    _kept(phone, tmp_path / "before")
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1
    _opened_from(phone, tmp_path / "before")
    phone.do(lambda d, me: buy(d, me, "SOL", "1", "150", 1))
    phone.push()
    assert phone_link.sync(db, make) == 0 and asked(db, u) == []  # number 1 has its answer
    assert phone.pull() == "taken"
    assert [(e["n"], e["lines"][0][:11]) for e in phone.app.st["entries"]] == [(2, "Αγορά 1 SOL")]
    assert goes_to_the_computer(db, phone, make) == 1
    assert answer(db, u)["added"] == 1 and sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5", "buy:SOL:1"]


def test_neither_is_one_that_was_answered_before_its_turn(db: Session, pair: Pair, make: Make, tmp_path: Path) -> None:
    u, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    _kept(phone, tmp_path / "before")
    month = MonthActual.model_validate({"income": "900", "expenses": []})
    phone.do(lambda d, me: actuals.save(d, me, f"{utcnow():%Y-%m}", month))
    goes_to_the_computer(db, phone, make)
    phone_link.forget_finances(db)  # number 2 is answered, number 1 still waits
    _opened_from(phone, tmp_path / "before")
    phone.do(lambda d, me: buy(d, me, "SOL", "1", "150", 1))  # number 2 once more
    goes_to_the_computer(db, phone, make)
    assert phone.pull() == "taken" and [e["n"] for e in phone.app.st["entries"]] == [3, 4]
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 2 and sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.5", "buy:SOL:1"]


def test_the_right_one_of_three_is_deleted_before_a_new_copy(db: Session, pair: Pair, make: Make) -> None:
    """A purchase with a mistake is deleted, then a statement brings three: the first of them has the number of the deleted one."""
    u, phone = pair
    wrong = phone.do(lambda d, me: buy(d, me, "ETH", "9", "2000", 1).id)
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, wrong))
    phone.do(lambda d, me: [buy(d, me, "ETH", q, "2000", 1) for q in ("0.1", "0.2", "0.3")])
    goes_to_the_computer(db, phone, make)
    answer(db, u)
    first = phone.see(lambda d, me: next(t.id for t in portfolio.transactions(d, me) if t.quantity == Decimal("0.1")))
    phone.do(lambda d, me: portfolio.delete_transaction(d, me, first))
    goes_to_the_computer(db, phone, make)
    assert len(asked(db, u)) == 1 and asked(db, u)[0].startswith("Διαγραφή: Αγορά 0,1 ETH")
    assert answer(db, u)["added"] == 1 and sizes(db) == ["buy:BTC:0.01", "buy:ETH:0.2", "buy:ETH:0.3"]


# ---------------------------------------------------------------- papers


@pytest.fixture
def papers(db: Session, pair: Pair, make: Make) -> list[int]:
    u, phone = pair
    ids = [proofs.add(db, u, f"{i}.csv", f"date;{i}\n".encode() * 5000, [1]).id for i in range(3)]
    phone_link.sync(db, make)
    phone.pull()
    return ids


def test_a_paper_comes_when_it_is_opened(pair: Pair, papers: list[int], hub: FakeGitHub) -> None:
    _, phone = pair
    came = phone.came
    assert phone.paper(papers[0]) == b"date;0\n" * 5000 and phone.came == came + 1
    hub.down = True
    assert phone.paper(papers[0]) == b"date;0\n" * 5000 and phone.came == came + 1  # it stays on the phone


def test_a_paper_without_internet(pair: Pair, papers: list[int], monkeypatch: pytest.MonkeyPatch) -> None:
    """The page says why. Never an empty file in the place of the real one."""
    _, phone = pair
    monkeypatch.setattr(sys, "platform", "emscripten")
    with phone.side.here(), TestClient(create_app()) as c:
        r = c.get(f"/api/tax/documents/{papers[0]}/file")
        assert r.status_code == 409 and "θέλουν ίντερνετ" in r.json()["detail"]
        assert len(phone.app.blobs_of(r.headers["x-goldseeker-lacks"].split(","))) == 1
        r = c.get("/api/tax/folder.zip")
        missing = phone.app.blobs_of(r.headers["x-goldseeker-lacks"].split(","))
        assert r.status_code == 409 and len(missing) == 3
        phone.app.bring({sha: phone._file(sha) for sha in missing})  # like phone/worker.js, which then asks once more
        z = zipfile.ZipFile(io.BytesIO(c.get("/api/tax/folder.zip").content))
        assert [len(z.read(n)) for n in z.namelist() if n.startswith("apodeiktika/")] == [35000] * 3


def test_a_paper_of_the_phone_itself_needs_no_internet(pair: Pair, hub: FakeGitHub) -> None:
    _, phone = pair
    i = phone.do(lambda d, me: proofs.add(d, me, "δικό μου.csv", b"a;b\n").id)
    hub.down = True
    assert phone.paper(i) == b"a;b\n"


def test_five_big_papers_do_not_slow_the_page(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair
    for i in range(5):
        phone.do(lambda d, me, i=i: proofs.add(d, me, f"{i}.csv", bytes([65 + i]) * 2_900_000))
    goes_to_the_computer(db, phone, make)
    start = time.perf_counter()
    w = phone_link.view(db, u)["waiting"][0]
    assert time.perf_counter() - start < 0.5
    assert [e["lines"][0][:21] for e in w["entries"]] == [f"Αποδεικτικό «{i}.csv» (" for i in range(5)]
    assert answer(db, u)["added"] == 5 and proofs.read(db, u, 3)[2] == b"C" * 2_900_000


# ---------------------------------------------------------------- a scan that did not come back


@pytest.mark.parametrize("left", [None, b"", b"not a database at all" * 100, "half"])
def test_a_scan_that_broke_changes_nothing(pair: Pair, tmp_path: Path, left: Any) -> None:
    _, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.5", "2000", 1))
    phone.see(lambda d, me: research.start_cycle(d, "manual"))
    file = tmp_path / "scan.db"
    if left == "half":
        with phone.side.here():
            core_db.get_engine().dispose()
        raw = phone.app.db_file.read_bytes()
        file.write_bytes(raw[: len(raw) // 2])
    elif left is not None:
        file.write_bytes(left)
    with phone.side.here():
        assert phone.app.take_scan(file, phone.app.st["n"], phone.app.st["base"]) == "failed"
    assert not file.exists()
    assert phone.see(lambda d, me: [t.symbol for t in portfolio.transactions(d, me)]) == ["BTC", "ETH"]
    assert phone.see(lambda d, me: (research.running(d), d.scalars(select(ResearchCycle.status).order_by(ResearchCycle.id.desc())).first())) == (None, "failed")


# ---------------------------------------------------------------- copies of another time


def test_an_old_reading_keeps_its_own_time(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Some sources come from a public copy that is hours old. Its time is what the pages show, never the time of the download."""
    made = utcnow() - timedelta(hours=5)

    def handle(r: httpx.Request) -> httpx.Response:
        headers, url = {"x-goldseeker-read-at": made.isoformat()}, str(r.url)
        if "tickers" in url:
            return httpx.Response(200, headers=headers, json={"tickers": [{"symbol": "PF_XBTUSD", "markPrice": 60000, "fundingRate": 1.0, "openInterest": 5}]})
        if "premiumIndex" in url:
            return httpx.Response(200, headers=headers, json=[{"symbol": "BTCUSDT", "markPrice": "60000", "lastFundingRate": "0.0005"}])
        if "fundingInfo" in url:
            return httpx.Response(200, headers=headers, json=[])
        if "configuration/pairs" in url:
            return httpx.Response(200, headers=headers, json={"data": [{"symbol": "BTC/EUR"}]})
        return httpx.Response(200, headers=headers, content=b"<rss><channel><item><title>Bitcoin quiet</title><link>https://news.example/1</link></item></channel></rss>")

    copies = httpx.MockTransport(handle)

    class Sources:
        kraken_futures, binance_futures = KrakenFutures(transport=copies), BinanceFutures(transport=copies)

        def close(self) -> None: ...

    def look() -> dict[str, timedelta]:
        db.expire_all()
        db.execute(delete(NewsItem))
        db.merge(MarketPicture(key="futures", data={}, attempted_at=made - timedelta(days=1), retrieved_at=None))
        for key in ("networks", "sectors", "eth_btc"):
            db.merge(MarketPicture(key=key, data={}, attempted_at=utcnow(), retrieved_at=utcnow()))
        db.commit()
        news.reset_state()
        landscape.refresh(db, Sources)
        news.refresh(db, lambda: [RssFeed(f, transport=copies) for f in news.FEEDS])
        found, last = landscape.funding_of(db, "BTC", 60000), news.last_fetch(db)
        assert found and last
        return {"futures": utcnow() - found["retrieved_at"], "news": utcnow() - last}

    monkeypatch.setattr(base, "on_phone", lambda: True)
    assert all(timedelta(hours=5) <= age < timedelta(hours=5, minutes=2) for age in look().values())
    monkeypatch.setattr(base, "on_phone", lambda: False)  # the computer never reads that header
    assert all(age < timedelta(minutes=2) for age in look().values())


def test_a_copy_of_a_computer_with_an_older_layout(db: Session, pair: Pair) -> None:
    """The phone may be a version ahead: a column that the computer does not have yet gets what a new row would get."""
    _, phone = pair
    phone.do(lambda d, me: buy(d, me, "ETH", "0.7", "2000", 1))
    whole = json.loads(json.dumps(phone_data.pack(db)))
    new = {t: [c.name for c in Base.metadata.tables[t].columns if not (c.primary_key or c.foreign_keys)] for t in whole["tables"]}
    for turn in range(max(map(len, new.values()))):
        data = copy.deepcopy(whole)
        for t, cols in new.items():
            block = data["tables"][t]
            if turn < len(cols) and not {cols[turn]} & {"key", "username"}:
                i = block["columns"].index(cols[turn])
                block["columns"].pop(i)
                for r in block["rows"]:
                    r.pop(i)
        data |= {"made_at": (utcnow() + timedelta(seconds=turn)).isoformat(), "devices": {}, "files": {}}
        with phone.side.here():
            assert "need" in phone.app.look(phone_data.lock(phone.app._key(), "pc", data))
            phone.app.adopt({})
            with session_factory()() as d:
                for t in Base.metadata.sorted_tables:
                    d.execute(select(t)).all()  # every value can be read
        assert len(phone.app.st["entries"]) == 1


def test_the_phone_says_that_the_computer_changed_it_too(db: Session, pair: Pair, make: Make) -> None:
    u, phone = pair

    def note(text: str) -> Any:
        return lambda d, me: setattr(d.scalars(select(WatchlistItem)).one(), "note", text)

    def seen() -> tuple[str | None, list[bool]]:
        with phone.side.here():
            fits = [e["fits"] for e in phone.app.view()["waiting"]]
        return phone.see(lambda d, me: d.scalars(select(WatchlistItem)).one().note), fits

    phone.do(note("από το κινητό"))
    assert seen() == ("από το κινητό", [True])
    note("από τον υπολογιστή")(db, u)
    db.commit()
    phone_link.sync(db, make)
    assert phone.pull() == "taken" and seen() == ("από τον υπολογιστή", [False])
    phone.do(note("ξανά από το κινητό"))  # now it knows what the computer has
    assert seen() == ("ξανά από το κινητό", [False, True])
    goes_to_the_computer(db, phone, make)
    assert answer(db, u)["added"] == 1
    db.expire_all()
    assert db.scalars(select(WatchlistItem)).one().note == "ξανά από το κινητό"


def test_a_code_that_is_read_while_a_copy_comes_down(db: Session, pair: Pair) -> None:
    """What was opened with the old code does not come in under the new one, and nothing comes back after an erase."""
    u, phone = pair
    buy(db, u, "ETH", "0.7", "2000", 1)
    code = qr(db)
    for act in (lambda: phone.app.pair(code), phone.app.wipe):
        blob = phone_data.lock(phone.app._key(), "pc", phone_data.pack(db) | {"devices": {}, "files": {}, "made_at": (utcnow() + timedelta(seconds=5)).isoformat()})
        with phone.side.here():
            assert "need" in phone.app.look(blob)
            act()
            assert phone.app.adopt({}) is False
            with session_factory()() as d:
                assert len(d.scalars(select(PortfolioTransaction)).all()) == (1 if phone.app.paired else 0)
