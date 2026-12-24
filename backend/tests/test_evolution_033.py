# ruff: noqa: E501
"""0.33: Revolut X read only, the 24-hour wait and the monthly plan. Made-up accounts and numbers, no network."""

from __future__ import annotations

import base64
import inspect
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import athens_to_utc, month_key
from app.models import (
    AssetAssessment,
    AuditLog,
    JobStatus,
    MonthlyPlan,
    Notification,
    PortfolioTransaction,
    ProviderSecret,
    User,
    Wait,
)
from app.providers import revolut_x
from app.services import (
    automation,
    cooling,
    jobs,
    monthly_plan,
    portfolio,
    precheck,
    revolut_link,
    sizing,
)
from tests.test_phase5 import Fakes
from tests.test_precheck import TECH, coin, ready

API_KEY = "k" * 64


def oid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def order(n: int, at: datetime, side: str = "buy", pair: str = "SOL/EUR", qty: str = "2", price: str = "50", **kw: Any) -> dict[str, Any]:
    ms = int(at.timestamp() * 1000)
    o = {"id": oid(n), "client_order_id": oid(n), "symbol": pair, "side": side, "type": "limit", "quantity": qty, "filled_quantity": qty, "leaves_quantity": "0",
         "filled_amount": f"{D(qty) * D(price):f}", "average_fill_price": price, "status": "filled", "created_date": ms, "updated_date": ms,
         "total_fee": "0.09", "fee_currency": "EUR"}  # fmt: skip
    return {**o, **kw}


class Exchange:
    """Answers like Revolut X, and refuses a request whose signature is not right."""

    def __init__(self, orders: list[dict[str, Any]] | None = None, balances: list[dict[str, str]] | None = None) -> None:
        self.orders, self.balances = orders or [], balances or []
        self.public: Any = None
        self.fills: dict[str, list[int]] = {}
        self.asked: list[tuple[str, str]] = []
        self.status: int | None = None
        self.page, self.endless = 1000, False

    def __call__(self, api_key: str, private: str) -> revolut_x.RevolutX:
        return revolut_x.RevolutX(api_key, private, transport=httpx.MockTransport(self._answer), sleep=lambda s: None)

    def _answer(self, r: httpx.Request) -> httpx.Response:
        self.asked.append((r.method, r.url.path))
        assert r.url.host == "revx.revolut.com" and r.method == "GET" and not r.content
        if self.status:
            return httpx.Response(self.status, json={"message": "no"})
        said = f"{r.headers['X-Revx-Timestamp']}GET{r.url.path}{r.url.query.decode()}".encode()
        try:
            self.public.verify(base64.b64decode(r.headers["X-Revx-Signature"]), said)
        except InvalidSignature:
            return httpx.Response(401, json={"message": "bad signature"})
        if r.headers["X-Revx-API-Key"] != API_KEY:
            return httpx.Response(401, json={"message": "unknown key"})
        path = r.url.path.removeprefix("/api/1.0")
        if path == "/balances":
            return httpx.Response(200, json=self.balances)
        if path == "/orders/active":
            return httpx.Response(200, json={"data": [o for o in self.orders if o["status"] in ("new", "partially_filled")], "metadata": {"timestamp": 1}})
        if path.startswith("/orders/fills/"):
            return httpx.Response(200, json={"data": [{"tdt": t} for t in self.fills.get(path.removeprefix("/orders/fills/"), [])]})
        if path == "/orders/historical":
            a, b, skip = int(r.url.params["start_date"]), int(r.url.params["end_date"]), int(r.url.params.get("cursor", "0"))
            assert 0 < b - a <= 7 * 86_400_000
            mine = [{k: v for k, v in o.items() if k not in ("total_fee", "fee_currency")} for o in self.orders if a <= o["created_date"] <= b and o["status"] not in ("new", "partially_filled")]
            if self.endless:
                return httpx.Response(200, json={"data": mine, "metadata": {"next_cursor": "0"}})
            more = {"next_cursor": str(skip + self.page)} if len(mine) > skip + self.page else {}
            return httpx.Response(200, json={"data": mine[skip : skip + self.page], "metadata": {"timestamp": 1, **more}})
        found = next((o for o in self.orders if path == f"/orders/{o['id']}"), None)
        return httpx.Response(200, json={"data": found}) if found else httpx.Response(404, json={"message": "not found"})


class Rates:
    """1 BTC = 40,000 €, 1 USDT = 0.8 €."""

    def klines(self, pair: str, interval: str, limit: int, start: datetime, end: datetime) -> list[Any]:
        price = {"BTCEUR": 40000.0, "EURUSDT": 1.25}.get(pair)
        k = type("K", (), {"open_time": start, "close": price})
        return [k] if price else []

    def close(self) -> None: ...


def linked(db: Session, u: User, x: Exchange) -> None:
    v = revolut_link.start(db, u)
    x.public = load_pem_public_key(v["public_key"].encode())
    assert revolut_link.finish(db, u, f" {API_KEY}\n", x)["linked"]


def look(db: Session, u: User, x: Exchange, **kw: Any) -> dict[str, Any]:
    return revolut_link.look(db, u, x, Rates, **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------- Revolut X


def test_the_client_can_only_read() -> None:
    source = inspect.getsource(revolut_x)
    assert not any(w in source for w in (".post(", ".put(", ".delete(", ".patch(", ".request(", '"POST"', '"DELETE"'))
    x = Exchange()
    private, public = revolut_x.new_pair()
    x.public = load_pem_public_key(public.encode())
    c = x(API_KEY, private)
    for path in ("/orders", "/orders/active/", "/orders/fills", f"/orders/fills/{oid(1)}/x", "/orders/x", "/sub-accounts", f"/orders/{oid(1)}/../../orders", "/balances/", "//evil.example/balances"):
        with pytest.raises(revolut_x.RevolutXError):
            c._get(path)  # noqa: SLF001
    assert x.asked == [] and c.balances() == []


def test_connecting_keeps_the_private_key_here_and_encrypted(db: Session) -> None:
    u, x = ready(db), Exchange()
    first = revolut_link.start(db, u)
    assert "BEGIN PUBLIC KEY" in first["public_key"] and "PRIVATE" not in json.dumps(first)
    assert revolut_link.start(db, u)["public_key"] == first["public_key"]  # pressed twice: the same pair
    for wrong in ("abc", first["public_key"], "k" * 63 + "!"):
        with pytest.raises(revolut_link.LinkError, match="64"):
            revolut_link.finish(db, u, wrong, x)
    x.public = load_pem_public_key(first["public_key"].encode())
    with pytest.raises(revolut_link.LinkError, match="δεν δέχτηκε"):
        revolut_link.finish(db, u, "z" * 64, x)
    assert not revolut_link.linked(db)
    v = revolut_link.finish(db, u, API_KEY, x)
    assert v["linked"] and v["public_key"] is None and not v["auto"] and API_KEY not in json.dumps(v)
    raw = db.execute(text("SELECT secret FROM provider_secrets")).scalar_one()
    assert API_KEY not in raw and "PRIVATE" not in raw
    assert all(API_KEY not in json.dumps(a.detail or {}) for a in db.scalars(select(AuditLog)))
    revolut_link.remove(db, u)
    assert db.get(ProviderSecret, "revolut_x") is None and not revolut_link.view(db)["linked"]


def test_orders_are_shown_first_and_go_in_after_the_yes(db: Session) -> None:
    now = utcnow()
    x = Exchange([order(1, now - timedelta(days=400)), order(2, now - timedelta(days=30), qty="1", price="80"), order(3, now - timedelta(days=2), "sell", qty="1", price="90")],
                 [{"currency": "SOL", "available": "2", "reserved": "0", "total": "2"}, {"currency": "EUR", "available": "10", "reserved": "0", "total": "10"}])  # fmt: skip
    u = ready(db)
    linked(db, u, x)
    r = look(db, u, x)
    assert r["counts"] == {"new": 3} and r["waiting"] == 3 and portfolio.transactions(db, u) == []
    assert r["differences"] == [{"symbol": "SOL", "there": "2", "here": "0"}]  # nothing of it is recorded yet
    assert revolut_link.accept(db, u, {row["ref"] for row in r["rows"]}) == 3
    txs = portfolio.transactions(db, u)
    assert [(t.kind, t.quantity, t.price_eur, t.fee_eur, t.venue_key) for t in txs] == [("buy", D(2), D(50), D("0.09"), "revolut_x"), ("buy", D(1), D(80), D("0.09"), "revolut_x"), ("sell", D(1), D(90), D("0.09"), "revolut_x")]
    assert revolut_link.view(db)["waiting"] == 0
    asked = len(x.asked)
    again = look(db, u, x)
    assert again["rows"] == [] and again["differences"] == []
    assert len(x.asked) - asked < 6  # not from the beginning, and no order asked for twice
    assert look(db, u, x, everything=True)["rows"] == []


def test_what_was_typed_or_imported_is_not_counted_twice(db: Session) -> None:
    now = utcnow().replace(microsecond=0)
    u, x = ready(db), Exchange([order(1, now - timedelta(days=9)), order(2, now - timedelta(days=5), qty="1.004")])
    portfolio.add_transaction(db, u, kind="buy", symbol="SOL", coingecko_id="sol", quantity=D(2), price_eur=D(50), fee_eur=D("0.09"), executed_at=now - timedelta(days=9), venue_key="revolut_x")
    portfolio.add_transaction(db, u, kind="buy", symbol="SOL", coingecko_id="sol", quantity=D(1), price_eur=D(50), fee_eur=D(0), executed_at=now - timedelta(days=5, hours=2), venue_key="revolut_x")
    linked(db, u, x)
    r = look(db, u, x)
    assert [row["status"] for row in r["rows"]] == ["possible_duplicate"] and r["counts"] == {"possible_duplicate": 1}
    with pytest.raises(revolut_link.LinkError, match="άλλαξε"):
        revolut_link.accept(db, u, {f"{oid(1)}:0"})  # the certain duplicate can never go in


def test_an_order_without_a_fee_or_in_dollars_is_refused(db: Session) -> None:
    now = utcnow()
    u = ready(db)
    x = Exchange([order(1, now - timedelta(days=3), total_fee=None), order(2, now - timedelta(days=2), pair="SOL/USD", fee_currency="USD"),
                  order(3, now - timedelta(days=1), filled_quantity="0", filled_amount="0", status="cancelled"), order(4, now - timedelta(hours=5), qty="1", quantity="5", status="cancelled"),
                  order(5, now - timedelta(hours=4), filled_amount="1", average_fill_price="70")])  # fmt: skip
    linked(db, u, x)
    r = look(db, u, x)
    assert [(row["status"], row["symbol"]) for row in r["rows"]] == [("error", "SOL"), ("error", "SOL"), ("new", "SOL"), ("error", "SOL")]
    assert "χρέωση" in r["rows"][0]["reason"] and "ευρώ" in r["rows"][1]["reason"]


def test_a_coin_paid_with_another_coin_is_two_movements(db: Session) -> None:
    now = utcnow()
    u = ready(db)
    x = Exchange([order(1, now - timedelta(days=9), pair="BTC/EUR", qty="0.01", price="30000"), order(2, now - timedelta(days=3), pair="SOL/BTC", qty="2", price="0.002", total_fee="0.002", fee_currency="SOL")])
    linked(db, u, x)
    r = look(db, u, x)
    assert [(row["kind"], row["symbol"], row["quantity"]) for row in r["rows"]] == [("buy", "BTC", "0.01"), ("buy", "SOL", "1.998"), ("sell", "BTC", "0.004")]
    assert r["waiting"] == 2
    revolut_link.accept(db, u, {row["ref"] for row in r["rows"]})
    sol = next(t for t in portfolio.transactions(db, u) if t.symbol == "SOL")
    assert sol.exchanged and round(sol.cash, 2) == D("160.00")
    assert look(db, u, x, everything=True)["rows"] == []


def test_by_itself_only_what_is_certain_goes_in(db: Session) -> None:
    now = utcnow()
    u, x, f = ready(db), Exchange([order(1, now - timedelta(hours=30))]), Fakes()
    linked(db, u, x)
    run = lambda at: revolut_link.run(db, u, x, Rates, at, f)  # type: ignore[arg-type,return-value]  # noqa: E731
    assert run(now) == 1 and portfolio.transactions(db, u) == []  # off by default: it waits and says so once
    assert run(now + timedelta(minutes=30)) is jobs.SKIPPED
    run(now + timedelta(hours=1))
    said = [n for n in db.scalars(select(Notification)) if n.kind == "revolut"]
    assert len(said) == 1 and "περιμένει" in said[0].title and "50" not in said[0].title + said[0].body
    revolut_link.set_auto(db, u, True)
    x.orders += [order(2, now - timedelta(hours=1), "sell", qty="9"), order(3, now - timedelta(minutes=50), qty="1")]
    run(now + timedelta(hours=2))
    assert [(t.kind, t.quantity) for t in portfolio.transactions(db, u)] == [("buy", D(2)), ("buy", D(1))]  # the impossible sale stayed out
    assert any("2 κινήσεις μπήκαν" in n.title for n in db.scalars(select(Notification)))


def test_a_newer_reading_cannot_change_what_the_yes_means(db: Session) -> None:
    now = utcnow()
    u, x, f = ready(db), Exchange([order(1, now - timedelta(days=30), total_fee=None), order(2, now - timedelta(days=5), qty="1"), order(3, now - timedelta(days=4), qty="2.004")]), Fakes()
    portfolio.add_transaction(db, u, kind="buy", symbol="SOL", coingecko_id="sol", quantity=D(2), price_eur=D(50), fee_eur=D(0), executed_at=now - timedelta(days=4), venue_key="revolut_x")
    linked(db, u, x)
    r = look(db, u, x)
    assert [row["status"] for row in r["rows"]] == ["error", "new", "possible_duplicate"] and (r["waiting"], r["attention"]) == (2, 1)
    revolut_link.run(db, u, x, Rates, now + timedelta(hours=1), f)  # type: ignore[arg-type]
    assert revolut_link.accept(db, u, {f"{oid(2)}:0"}) == 1
    assert [t.quantity for t in portfolio.transactions(db, u)] == [D(1), D(2)]
    assert (revolut_link.view(db)["waiting"], revolut_link.view(db)["attention"]) == (1, 1)


def test_what_cannot_go_in_is_told_kept_and_can_be_put_aside(db: Session) -> None:
    """No rate now, no fee, or a doubt: none of them may vanish, and none may make every hour read years again."""
    now = utcnow()
    u, f = ready(db), Fakes()
    x = Exchange([order(1, now - timedelta(days=200), pair="SOL/USDT", fee_currency="USDT"), order(2, now - timedelta(days=100), total_fee=None)])
    linked(db, u, x)

    class Down(Rates):
        def klines(self, *a: Any, **k: Any) -> list[Any]:
            return []

    revolut_link.run(db, u, x, Down, now, f)  # type: ignore[arg-type]
    assert (revolut_link.view(db)["waiting"], revolut_link.view(db)["attention"]) == (0, 2)
    said = [n for n in db.scalars(select(Notification)) if n.kind == "revolut"]
    assert len(said) == 1 and said[0].title == "1 κίνηση δεν μπορεί να μπει μόνη της"  # a rate that did not answer is not told
    asked = len(x.asked)
    revolut_link.run(db, u, x, Rates, now + timedelta(hours=1), f)  # type: ignore[arg-type]
    assert len(x.asked) - asked < 8 and (revolut_link.view(db)["waiting"], revolut_link.view(db)["attention"]) == (1, 1)
    r = look(db, u, x)
    assert {row["ref"][:36]: row["status"] for row in r["rows"]}[oid(2)] == "error"
    assert revolut_link.ignore(db, u, {f"{oid(2)}:0"})["attention"] == 0
    assert all(row["ref"][:36] != oid(2) for row in look(db, u, x)["rows"])
    again = look(db, u, x, everything=True)
    assert any(row["ref"][:36] == oid(2) for row in again["rows"]) and again["attention"] == 0
    with pytest.raises(revolut_link.LinkError):
        revolut_link.ignore(db, u, {f"{oid(9)}:0"})


def test_what_the_owner_deleted_does_not_come_back_by_itself(db: Session) -> None:
    now = utcnow()
    u, x, f = ready(db), Exchange([order(1, now - timedelta(days=1))]), Fakes()
    linked(db, u, x)
    revolut_link.set_auto(db, u, True)
    revolut_link.run(db, u, x, Rates, now, f)  # type: ignore[arg-type]
    portfolio.delete_transaction(db, u, portfolio.transactions(db, u)[0].id)
    revolut_link.run(db, u, x, Rates, now + timedelta(hours=2), f)  # type: ignore[arg-type]
    assert portfolio.transactions(db, u) == [] and look(db, u, x)["rows"] == []
    assert [row["status"] for row in look(db, u, x, everything=True)["rows"]] == ["new"]
    assert revolut_link.accept(db, u, {f"{oid(1)}:0"}) == 1


def test_an_old_limit_order_is_found_when_it_ends(db: Session) -> None:
    now = utcnow().replace(microsecond=0)
    ms = int((now - timedelta(days=20)).timestamp() * 1000)
    u, x, f = ready(db), Exchange([order(1, now - timedelta(days=60), status="partially_filled", filled_quantity="1", filled_amount="50"), order(2, now - timedelta(days=50), status="new", filled_quantity="0")]), Fakes()
    linked(db, u, x)
    assert look(db, u, x)["rows"] == []  # not a purchase yet, or not all of it
    done = int((now - timedelta(hours=1)).timestamp() * 1000)
    x.orders[0] |= {"status": "filled", "filled_quantity": "2", "filled_amount": "100", "updated_date": done}
    x.orders[1] |= {"status": "cancelled", "filled_quantity": "0.5", "filled_amount": "25", "updated_date": done}
    x.fills[oid(2)] = [ms - 1000, ms]
    revolut_link.run(db, u, x, Rates, now, f)  # type: ignore[arg-type]
    rows = look(db, u, x)["rows"]
    assert [(row["quantity"], int(row["executed_at"].timestamp() * 1000)) for row in rows] == [("0.5", ms), ("2", done)]  # when it was traded, not when it was cancelled


def test_an_order_written_as_its_parts_waits_for_a_yes(db: Session) -> None:
    now = utcnow().replace(microsecond=0)
    u, f = ready(db), Fakes()
    x = Exchange([order(1, now - timedelta(days=3)), order(2, now - timedelta(days=1), qty="0.4"), order(3, now - timedelta(days=1), qty="0.6")])
    for q, at in (("0.7", 3), ("1.3", 3), ("1", 1)):
        portfolio.add_transaction(db, u, kind="buy", symbol="SOL", coingecko_id="sol", quantity=D(q), price_eur=D(50), fee_eur=D(0), executed_at=now - timedelta(days=at), venue_key="revolut_x")
    linked(db, u, x)
    revolut_link.set_auto(db, u, True)
    revolut_link.run(db, u, x, Rates, now, f)  # type: ignore[arg-type]
    assert len(portfolio.transactions(db, u)) == 3 and revolut_link.view(db)["waiting"] == 3


def test_disconnecting_stops_a_reading_that_has_begun(db: Session) -> None:
    now = utcnow()
    u, x, f = ready(db), Exchange([order(1, now - timedelta(days=1))]), Fakes()
    linked(db, u, x)
    revolut_link.set_auto(db, u, True)

    def leaving(key: str, private: str) -> revolut_x.RevolutX:
        revolut_link.remove(db, u)
        return x(key, private)

    assert revolut_link.run(db, u, leaving, Rates, now, f) == 0  # type: ignore[arg-type]
    assert portfolio.transactions(db, u) == [] and not revolut_link.view(db)["linked"] and not db.scalars(select(Notification)).all()
    linked(db, u, x)
    revolut_link.set_auto(db, u, True)

    def by_hand(key: str, private: str) -> revolut_x.RevolutX:
        revolut_link.set_auto(db, u, False)
        return x(key, private)

    revolut_link.run(db, u, by_hand, Rates, now + timedelta(hours=2), f)  # type: ignore[arg-type]
    assert portfolio.transactions(db, u) == [] and revolut_link.view(db)["waiting"] == 1


def test_a_key_that_stopped_working_is_told_and_an_outage_is_not(db: Session) -> None:
    now = utcnow()
    u, x, f = ready(db), Exchange(), Fakes()
    linked(db, u, x)
    x.status = 503
    jobs.run(db, "revolut", automation.run_revolut, now, f, x, sensitive=True)
    assert db.get(JobStatus, "revolut").last_error == "RevolutXUnavailable" and not db.scalars(select(Notification)).all()  # type: ignore[union-attr]
    x.status = 401
    revolut_link.run(db, u, x, Rates, now + timedelta(hours=2), f)  # type: ignore[arg-type]
    n = db.scalars(select(Notification)).one()
    assert "σταμάτησε" in n.title and revolut_link.view(db)["error"]
    with pytest.raises(revolut_link.LinkError):
        look(db, u, x)
    x.status = None
    look(db, u, x)
    assert revolut_link.view(db)["error"] is None


def test_pages_are_followed_and_an_endless_list_is_an_error(db: Session) -> None:
    now = utcnow()
    u, x = ready(db), Exchange([order(i, now - timedelta(hours=i), qty="0.1") for i in range(1, 8)])
    linked(db, u, x)
    x.page = 3
    assert look(db, u, x)["counts"] == {"new": 7}
    x.endless = True
    with pytest.raises(revolut_link.LinkError, match="πάρα πολλές"):
        look(db, u, x)


def test_the_limits_of_the_exchange_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """A list of orders costs one for each day it covers, up to 1000 a minute. Three years must not run into it."""
    clock, asked = [1000.0], []

    def answer(r: httpx.Request) -> httpx.Response:
        if not asked:
            asked.append((clock[0], 0))
            return httpx.Response(429, headers={"Retry-After": "5000"})
        asked.append((clock[0], round((int(r.url.params["end_date"]) - int(r.url.params["start_date"])) / 86_400_000)))
        return httpx.Response(200, json={"data": [], "metadata": {}})

    monkeypatch.setattr(revolut_x.time, "monotonic", lambda: clock[0])
    c = revolut_x.RevolutX(API_KEY, revolut_x.new_pair()[0], transport=httpx.MockTransport(answer), sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    end = int(utcnow().timestamp() * 1000)
    c.orders(end - 1100 * 86_400_000, end)
    assert asked[1][0] - asked[0][0] >= 5 and sum(d for _, d in asked) == 1100
    assert all(sum(d for t, d in asked if at <= t < at + 60) <= 1000 for at, _ in asked)
    assert clock[0] - 1000 < 90


def test_the_yes_does_not_count_after_a_while(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u, x = ready(db), Exchange([order(1, utcnow() - timedelta(days=1))])
    linked(db, u, x)
    look(db, u, x)
    monkeypatch.setattr(revolut_link, "KEEP_READ", -1)
    with pytest.raises(revolut_link.LinkError, match="ξανά"):
        revolut_link.accept(db, u, {f"{oid(1)}:0"})


# ---------------------------------------------------------------- 24 hours


def path(change: float) -> Any:
    """Hourly candles that go evenly from 100 to 100 + change."""
    from app.providers.binance import Candle as C

    def source(pair: str, interval: str, start: datetime, end: datetime) -> list[Any]:
        n = int((end - start) / timedelta(hours=1))
        if pair != "SOLUSDT":
            return [C(start + timedelta(hours=i), 1.25, 1.25, 1.25, 1.25, 1.0, 1.0) for i in range(n)]
        out = []
        for i in range(n):
            a, b = 100 + change * i / n, 100 + change * (i + 1) / n
            out.append(C(start + timedelta(hours=i), a, max(a, b), min(a, b), b, 1.0, 1.0))
        return out

    return source


def test_a_coin_that_ran_up_suggests_a_wait_and_the_wait_holds_the_check(db: Session) -> None:
    u = ready(db)
    coin(db)
    assert precheck.check(db, u, "sol", D(5))["wait"]["suggest"] is False
    coin(db, change_24h_pct=18.0)
    r = precheck.check(db, u, "sol", D(5))
    assert r["wait"]["suggest"] and r["wait"]["active"] is None
    w = cooling.start(db, u, "sol", D(5))
    assert cooling.start(db, u, "sol").id == w.id  # pressed twice
    r = precheck.check(db, u, "sol", D(5))
    assert r["verdict"] == "no" and r["wait"]["active"]["id"] == w.id and not r["wait"]["suggest"]
    assert any("Έχεις αποφασίσει να περιμένεις" in p["text"] for p in r["points"])
    cooling.stop(db, u, w.id)
    assert precheck.check(db, u, "sol", D(5))["wait"]["active"] is None
    with pytest.raises(cooling.WaitError):
        cooling.stop(db, u, w.id)


@pytest.mark.parametrize(("change", "side"), [(-6.0, "cheaper"), (4.0, "dearer"), (0.2, "same")])
def test_after_the_day_it_says_plainly_what_the_wait_did(db: Session, change: float, side: str) -> None:
    u, f = ready(db), Fakes()
    coin(db, technical={**TECH, "eur_per_quote": 0.8})
    w = cooling.start(db, u, "sol", D(5))
    src = lambda: (path(change), lambda: None)  # noqa: E731
    assert automation.run_patience(db, w.started_at + timedelta(hours=23), src, f) is jobs.SKIPPED
    automation.run_patience(db, w.until + timedelta(minutes=1), src, f)
    n = db.scalars(select(Notification)).one()
    assert "SOL" in n.title and "5" not in n.title + n.body and w.status == "waiting"
    assert cooling.view(db, u, w.until + timedelta(minutes=2))["items"][0]["status"] == "measuring"
    automation.run_patience(db, w.until + timedelta(hours=2), src, f)
    v = cooling.view(db, u)
    assert v["measured"] == 1 and v["items"][0]["side"] == side and abs(v["mean_pct"] - change) < 0.3
    assert len(db.scalars(select(Notification)).all()) == 1


def test_an_old_wait_is_measured_quietly_and_a_dead_source_is_given_days(db: Session) -> None:
    from app.providers.base import ProviderUnavailable

    u, f = ready(db), Fakes()
    coin(db, technical={**TECH, "eur_per_quote": 0.8})
    w = cooling.start(db, u, "sol")

    def dead(*_: Any) -> list[Any]:
        raise ProviderUnavailable("x")

    late = w.until + timedelta(days=9)
    assert cooling.tell(db, late, f) == 0 and cooling.measure(db, dead, late) == 0 and w.status == "waiting"
    assert cooling.measure(db, dead, late + timedelta(days=1)) == 0
    assert cooling.measure(db, dead, late + timedelta(days=4)) == 1 and w.status == "unknown"
    assert cooling.view(db, u)["mean_pct"] is None


# ---------------------------------------------------------------- the plan


def both(db: Session, **others: float) -> None:
    now = utcnow()
    from app.models import ResearchCycle

    c = ResearchCycle(trigger="manual", status="completed", engine_version="t", started_at=now, finished_at=now, market={"btc_trend": {"state": "above"}})
    db.add(c)
    db.flush()
    for cid, s in (("bitcoin", "BTC"), ("ethereum", "ETH"), *((k.lower(), k) for k in others)):
        db.add(AssetAssessment(cycle_id=c.id, coingecko_id=cid, symbol=s, name=s, stage="candidate", reasons=[], price_eur=others.get(s, 100.0), price_retrieved_at=now, technical=TECH,
                               status="WATCH", venue_available=True, candle_pair=f"{s}USDT", change_24h_pct=1.0, change_7d_pct=2.0))  # fmt: skip
    db.commit()


def test_the_plan_never_goes_over_a_limit(db: Session) -> None:
    u = ready(db)
    both(db)
    with pytest.raises(monthly_plan.PlanError, match="μηνιαίο όριό"):
        monthly_plan.save(db, u, D(5000), 50, 5)
    monthly_plan.save(db, u, D(300), 50, 5)
    m = monthly_plan.view(db, u)["plan"]["now"]
    ctx = sizing.build_context(db, u)
    for part in m["parts"]:
        most = sizing.size(db, ctx, symbol=part["symbol"], coingecko_id=part["coingecko_id"], entry_eur=100.0, stop_eur=92.0)
        assert D(0) < D(part["fits_eur"]) <= D(most["amount_eur"]) and D(part["fits_eur"]) <= D(part["planned_eur"])
        assert part["fits_eur"] == part["planned_eur"] or part["why"]
    assert D(m["fits_eur"]) <= sizing.budget_left(ctx)


def test_the_second_coin_is_sized_as_if_the_first_was_bought(db: Session) -> None:
    u = ready(db)
    both(db, **{f"AA{i}": 1.0 for i in range(9)})
    ctx = sizing.build_context(db, u)
    assert ctx.summary is not None
    for i in range(ctx.summary.limits.max_open_positions - 1):
        portfolio.add_transaction(db, u, kind="buy", symbol=f"AA{i}", coingecko_id=f"aa{i}", quantity=D(1), price_eur=D(1), fee_eur=D(0), executed_at=utcnow() - timedelta(days=60))
    monthly_plan.save(db, u, D(20), 50, 5)
    btc, eth = monthly_plan.view(db, u)["plan"]["now"]["parts"]
    assert D(btc["fits_eur"]) > 0 and D(eth["fits_eur"]) == 0 and any("θέσεων" in w for w in eth["why"])


def test_both_parts_fit_one_after_the_other(db: Session) -> None:
    u = ready(db)
    both(db, SOL=30.0)
    portfolio.add_transaction(db, u, kind="buy", symbol="SOL", coingecko_id="sol", quantity=D(1), price_eur=D(30), fee_eur=D(0), executed_at=utcnow() - timedelta(days=60))
    cap = sizing.budget_left(sizing.build_context(db, u))
    monthly_plan.save(db, u, cap, 50, 5)
    btc, eth = monthly_plan.view(db, u)["plan"]["now"]["parts"]
    assert D(btc["fits_eur"]) > 0
    portfolio.add_transaction(db, u, kind="buy", symbol="BTC", coingecko_id="bitcoin", quantity=D(btc["fits_eur"]) / 100, price_eur=D(100), fee_eur=D(0), executed_at=utcnow())
    a = db.scalars(select(AssetAssessment).where(AssetAssessment.coingecko_id == "ethereum")).first()
    assert a is not None
    real = sizing.size(db, sizing.build_context(db, u), symbol="ETH", coingecko_id="ethereum", entry_eur=eth["price_eur"], stop_eur=(a.technical or {}).get("invalidation_eur"))
    assert D(eth["fits_eur"]) <= D(real["amount_eur"])


def test_a_plan_that_starts_again_does_not_tell_a_day_that_passed(db: Session) -> None:
    u, f = ready(db), Fakes()
    both(db)
    monthly_plan.save(db, u, D(20), 50, 5, now=datetime(2027, 1, 2, 9, tzinfo=UTC))
    monthly_plan.pause(db, u, False)
    monthly_plan.save(db, u, D(25), 50, 5, now=datetime(2027, 1, 3, 9, tzinfo=UTC))
    assert not monthly_plan.view(db, u)["plan"]["active"]  # a change does not start it
    monthly_plan.pause(db, u, True, datetime(2027, 1, 20, 9, tzinfo=UTC))
    assert monthly_plan.run(db, datetime(2027, 1, 20, 10, tzinfo=UTC), f) == 0
    assert not monthly_plan.waiting(db, u, datetime(2027, 1, 20, 10, tzinfo=UTC))
    assert monthly_plan.run(db, datetime(2027, 2, 5, 10, tzinfo=UTC), f) == 1


def test_what_was_bought_this_month_leaves_the_plan(db: Session) -> None:
    u = ready(db)
    both(db)
    p = monthly_plan.save(db, u, D(20), 100, 5)
    assert [x["symbol"] for x in monthly_plan.view(db, u)["plan"]["now"]["parts"]] == ["BTC"]
    portfolio.add_transaction(db, u, kind="buy", symbol="BTC", coingecko_id="bitcoin", quantity=D("0.198"), price_eur=D(100), fee_eur=D("0.02"), executed_at=utcnow())
    m = monthly_plan.view(db, u)["plan"]
    assert m["now"]["done"] and m["now"]["fits_eur"] == "0" and m["history"][0]["bought_eur"] == "19.82"
    p.told_month = None
    db.commit()
    assert monthly_plan.run(db, datetime(*map(int, month_key(utcnow()).split("-")), 28, 12, tzinfo=UTC), Fakes()) == 0


def test_it_reminds_once_a_month_without_an_amount(db: Session) -> None:
    u, f = ready(db), Fakes()
    both(db)
    monthly_plan.save(db, u, D(20), 50, 15, now=datetime(2027, 1, 20, 9, tzinfo=UTC))
    at = lambda *a: athens_to_utc(datetime(*a))  # noqa: E731
    assert monthly_plan.run(db, at(2027, 1, 25, 12), f) == 0  # made after the 15th: starts next month
    assert monthly_plan.next_date(db.scalars(select(MonthlyPlan)).one(), at(2027, 1, 25, 12)) == at(2027, 2, 15, 10)
    assert monthly_plan.run(db, at(2027, 2, 15, 9, 59), f) == 0
    assert monthly_plan.run(db, at(2027, 2, 17, 8), f) == 1  # the computer was off on the day
    assert monthly_plan.run(db, at(2027, 2, 18, 8), f) == 0
    n = db.scalars(select(Notification)).one()
    assert "20" not in n.title + n.body and n.link == "/plan"
    monthly_plan.pause(db, u, False)
    assert monthly_plan.run(db, at(2027, 3, 16, 8), f) == 0 and monthly_plan.view(db, u)["plan"]["next_at"] is None


def test_a_limit_that_stops_purchases_stops_the_plan(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u, f = ready(db), Fakes()
    both(db)
    monthly_plan.save(db, u, D(20), 50, 1)
    monkeypatch.setattr(sizing, "frozen", lambda ctx: ["monthly_loss_reached"])
    m = monthly_plan.view(db, u)["plan"]["now"]
    assert m["fits_eur"] == "0" and m["stopped"] == [sizing.BLOCKER_EL["monthly_loss_reached"]]
    p = db.scalars(select(MonthlyPlan)).one()
    p.told_month = None
    db.commit()
    monthly_plan.run(db, utcnow().replace(day=2, hour=12), f)
    assert "περιμένει" in db.scalars(select(Notification)).one().title


# ---------------------------------------------------------------- the addresses


def test_the_new_pages_answer_and_strangers_do_not_get_in(owner_client: TestClient, client: TestClient, db: Session) -> None:
    from app.api.patience import get_revolut
    from app.api.portfolio import get_binance

    x = Exchange([order(1, utcnow() - timedelta(days=1))])
    owner_client.app.dependency_overrides[get_revolut] = lambda: x  # type: ignore[attr-defined]
    owner_client.app.dependency_overrides[get_binance] = lambda: Rates  # type: ignore[attr-defined]
    assert owner_client.get("/api/waits").json()["items"] == [] and owner_client.get("/api/plan").json()["plan"] is None
    assert owner_client.post("/api/revolut-x/read").status_code == 422
    v = owner_client.post("/api/revolut-x/start").json()
    x.public = load_pem_public_key(v["public_key"].encode())
    assert owner_client.post("/api/revolut-x/key", json={"api_key": API_KEY}).json()["linked"]
    r = owner_client.post("/api/revolut-x/read").json()
    assert r["counts"] == {"new": 1}
    assert owner_client.post("/api/revolut-x/accept", json={"refs": [f"{oid(1)}:0"]}).json() == {"imported": 1}
    assert owner_client.post("/api/revolut-x/auto", json={"auto": True}).json()["auto"]
    assert not owner_client.delete("/api/revolut-x").json()["linked"]
    assert len(owner_client.get("/api/portfolio/transactions").json()) == 1  # what came in stays
    assert owner_client.post("/api/waits", json={"coingecko_id": "nothing"}).status_code == 422
    assert owner_client.put("/api/plan", json={"monthly_eur": "50", "btc_pct": 60, "day": 30}).status_code == 422
    assert owner_client.put("/api/plan", json={"monthly_eur": "50", "btc_pct": 60, "day": 5}).json()["plan"]["btc_pct"] == 60
    assert owner_client.delete("/api/plan").json()["plan"] is None
    owner_client.post("/api/auth/logout")
    for path_ in ("/api/waits", "/api/plan", "/api/revolut-x"):
        assert client.get(path_).status_code == 401


def test_amounts_are_encrypted(db: Session) -> None:
    u = ready(db)
    coin(db)
    cooling.start(db, u, "sol", D("123.45"))
    monthly_plan.save(db, u, D("67.89"), 50, 5)
    raw = str(db.execute(text("SELECT data FROM waits")).scalar_one()) + str(db.execute(text("SELECT data FROM monthly_plans")).scalar_one())
    assert "123.45" not in raw and "67.89" not in raw
    assert db.scalars(select(Wait)).one().data["amount_eur"] == "123.45"
    assert db.scalars(select(PortfolioTransaction)).all() == []


# ---------------------------------------------------------------- the assistant and the digest


@pytest.mark.parametrize(("question", "about", "says"), [
    ("πόσο φόρο θα πληρώσω;", "tax", "10%"), ("πόσο απέχω από τα 500 ευρώ;", "tax", "500"), ("έχω 600€ κέρδος, πόσο φόρο πληρώνω;", "tax", "60,00 €"),
    ("αν χάσω πληρώνω φόρο;", "tax", "Με ζημιά"), ("φορολογούνται τα airdrops;", "tax", "άλλοι κανόνες"), ("αν πουλήσω το SOL πόσο φόρο θα πληρώσω;", "tax", "Αν πουλήσεις όλο το SOL"),
    ("φορολογείται αν αλλάξω BTC με ETH;", "swap_tax", "κόστος"), ("τι αποδεικτικά χρειάζομαι;", "papers", "1 αγορά σου δεν έχει"), ("τι χαρτιά να κρατάω για την εφορία;", "papers", "statement"),
    ("τι λέει το μηνιαίο πλάνο;", "plan", "Δεν αγοράζω εγώ"), ("πότε είναι η επόμενη αγορά του πλάνου μου;", "plan", "πλάνο"), ("αξίζει να αγοράζω σε δόσεις;", "plan", "37%"),
    ("να περιμένω 24 ώρες πριν αγοράσω;", "patience", "58%"), ("πώς συνδέω το revolut x;", "revolut_link", "μόνο για ανάγνωση"),
])  # fmt: skip
def test_the_assistant_answers_the_new_topics(db: Session, question: str, about: str, says: str) -> None:
    from tests.test_agent_review_031 import ask
    from tests.test_agent_review_031 import says as said

    u = ready(db)
    coin(db)
    portfolio.add_transaction(db, u, kind="buy", symbol="SOL", coingecko_id="sol", quantity=D(1), price_eur=D(50), fee_eur=D(0), executed_at=utcnow() - timedelta(days=9))
    assert ask(question).about == about
    assert says in said(db, u, question)


def test_fees_are_not_instalments() -> None:
    from app.services import agent_nlu as nlu

    assert nlu.understand("Πόσα έχω δώσει σε χρεώσεις;", [], []).about == "fees"


def test_the_digest_tells_what_waits(db: Session) -> None:
    from app.services import app_settings, digest

    u = ready(db)
    both(db)
    coin(db)
    linked(db, u, Exchange())
    app_settings.set_setting(db, "revolut_x", {"pending": [oid(1), oid(2)], "attention": [oid(3)], "last_ok": utcnow().isoformat()})
    cooling.start(db, u, "sol")
    now = datetime(2027, 3, 10, 12, tzinfo=UTC)
    monthly_plan.save(db, u, D(20), 50, 5, now=datetime(2027, 2, 1, 12, tzinfo=UTC))
    top = {i["title"]: i for i in digest._care(db, u, now)}  # noqa: SLF001
    assert "2 κινήσεις από το Revolut X περιμένουν το ναι σου" in top and "Το μηνιαίο σου πλάνο περιμένει" in top
    assert "SOL: περιμένεις 24 ώρες πριν αποφασίσεις" in {i["title"] for i in digest._care(db, u, utcnow())}  # noqa: SLF001
    assert not monthly_plan.waiting(db, u, datetime(2027, 3, 5, 7, tzinfo=UTC))  # nine in the morning of the day


def test_the_digest_speaks_near_the_line_and_never_outside_the_app(db: Session) -> None:
    from app.services import digest

    u = ready(db)
    for kind, day, price in (("buy", datetime(2026, 5, 1, tzinfo=UTC), "100"), ("sell", datetime(2027, 2, 1, tzinfo=UTC), "550")):
        db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol="SOL", coingecko_id="sol", executed_at=day, data={"quantity": "1", "price_eur": price, "fee_eur": "0"}))
    db.commit()
    item = next(i for i in digest._care(db, u, datetime(2027, 3, 1, tzinfo=UTC)) if i["area"] == "money")  # noqa: SLF001
    assert "πλησιάζει" in item["title"] and "50,00 €" in item["text"] and digest._tellable([item]) == []  # noqa: SLF001
