# ruff: noqa: E501
"""0.34: the digest gathers everything that matters: the day in euro, one line for the same news, the protections."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import ResearchCycle
from app.services import agent_rules, day_result, digest, live_prices
from app.services.agent_nlu import tokenize
from app.services.portfolio import Tx
from tests.test_agent_three import _says
from tests.test_benchmark import free_venue
from tests.test_benchmark import lately as real
from tests.test_digest import scan, titles
from tests.test_own_coins import follow
from tests.test_phase6 import _user

NOW = utcnow()


def tx(n: int, kind: str, symbol: str, hours_ago: float, qty: str, price: str, fee: str = "0", exchanged: bool = False) -> Tx:
    return Tx(n, kind, symbol, symbol.lower(), "v", NOW - timedelta(hours=hours_ago), D(qty), D(price), D(fee), None, False, exchanged)


def quotes(**coins: tuple[float | None, float | None]):  # type: ignore[no-untyped-def]
    return lambda symbol, _: coins.get(symbol, (None, None))


def test_the_day_counts_only_what_the_price_did() -> None:
    txs = [tx(1, "buy", "SOL", 90, "2", "80"), tx(2, "buy", "SOL", 5, "1", "105", "1")]
    d = day_result.of(txs, quotes(SOL=(110.0, 10.0)), NOW)
    # Two coins went from 100 to 110; the third cost 106 with its fee and is worth 110.
    assert d and d["eur"] == "24.00" and d["pct"] == round(24 / 306 * 100, 2) and d["missing"] == []
    assert d["coins"] == [{"symbol": "SOL", "coingecko_id": "sol", "eur": "24.00", "change_pct": 10.0, "traded": True}]


def test_a_sale_inside_the_day_and_a_swap() -> None:
    sold = [tx(1, "buy", "SOL", 90, "1", "80"), tx(2, "sell", "SOL", 3, "1", "104", "1")]
    d = day_result.of(sold, quotes(SOL=(110.0, 10.0)), NOW)
    assert d and d["eur"] == "3.00"  # from 100 yesterday to 103 in the hand
    swap = [*sold, tx(3, "buy", "ETH", 3, "0.1", "1030", "0", True)]
    d = day_result.of(swap, quotes(SOL=(110.0, 10.0), ETH=(1000.0, 1.0)), NOW)
    assert d and d["eur"] == "0.00" and d["pct"] == 0.0  # +3 and −3, on the 100 that were there
    assert [r["symbol"] for r in d["coins"]] == ["SOL", "ETH"]


def test_what_is_not_known_is_named_and_never_zero() -> None:
    txs = [tx(1, "buy", "SOL", 90, "1", "80"), tx(2, "buy", "ADA", 90, "10", "1")]
    d = day_result.of(txs, quotes(SOL=(110.0, 10.0)), NOW)
    assert d and d["eur"] == "10.00" and d["missing"] == ["ADA"]
    d = day_result.of(txs[1:], quotes(), NOW)
    assert d and d["eur"] is None and d["missing"] == ["ADA"]
    assert day_result.of([], quotes(), NOW) is None
    gone = [tx(1, "buy", "SOL", 90, "1", "80"), tx(2, "sell", "SOL", 50, "1", "104")]
    assert day_result.of(gone, quotes(), NOW) is None


def test_a_coin_bought_today_does_not_need_yesterday() -> None:
    d = day_result.of([tx(1, "buy", "SOL", 5, "1", "100", "1")], quotes(SOL=(103.0, None)), NOW)
    assert d and d["eur"] == "2.00" and d["pct"] == round(2 / 101 * 100, 2)


def many(db: Session, **coins: dict) -> tuple:  # type: ignore[type-arg]
    u = _user(db)
    free_venue(db)
    for sym in coins:
        real(db, u, "buy", 3, "1", "100", sym.lower(), sym)
    return u, scan(db, 1, coins)


def test_the_same_news_of_many_coins_is_one_line(db: Session) -> None:
    low = {"price_eur": 70.0}
    u, _ = many(db, SOL=low, ADA=low, XRP=low, ETH={"price_eur": 70.0, "change_24h_pct": -12.0})
    d = digest.build(db, u)
    group = next(i for i in d["folded"] if i.get("parts"))
    assert group["title"].startswith("3 νομίσματα έσπασαν το κάτω όριό τους: ") and group["level"] == "urgent"
    assert {p["coin"] for p in group["parts"]} == {"SOL", "ADA", "XRP"}
    assert sum(i["title"].startswith("ETH: ") for i in d["folded"]) == 1  # it has a second serious reason: its own line
    assert len([t for t in titles(d) if "κάτω όριό" in t]) == 4  # nothing was lost
    assert d["verdict"]["text"].startswith("2 πράγματα")


def test_two_coins_stay_two_lines(db: Session) -> None:
    u, _ = many(db, SOL={"price_eur": 70.0}, ADA={"price_eur": 70.0})
    assert not any(i.get("parts") for i in digest.build(db, u)["folded"])


def test_the_message_says_them_together_and_later_only_the_new_one(db: Session) -> None:
    low = {"price_eur": 70.0}
    u, _ = many(db, SOL=low, ADA=low, XRP=low, DOT={})
    lines = digest.message(db, u)
    assert any(line.startswith("3 νομίσματα") and "SOL" in line for line in lines) and not any("€" in line for line in lines)
    digest.keep_morning(db, u)
    assert digest.fresh(db, u) == ([], 0)
    scan(db, 0.5, {"SOL": low, "ADA": low, "XRP": low, "DOT": low})
    said, n = digest.fresh(db, u)
    assert n == 1 and said == ["DOT: έσπασε το κάτω όριό του"]


def test_the_digest_holds_the_money_the_protections_and_the_accuracy(db: Session) -> None:
    u, cycle = many(db, SOL={"price_eur": 120.0, "change_24h_pct": 20.0})
    follow(db, u, "ADA")
    d = digest.build(db, u)
    assert D(d["day"]["eur"]) == 20 and d["day"]["pct"] == 20.0
    m = d["money"]
    assert m["month"]["realized_eur"] == "0.00" and D(m["fees_year_eur"] or "0") >= 0 and m["plan"] is None
    assert m["tax"]["free_eur"] and m["at_stops"]["over"] is False
    assert d["accuracy"]["signals"]["closed"] == 0 and d["accuracy"]["race"]["early"] is True
    json.dumps(d, default=str)
    old = db.get(ResearchCycle, cycle.id)
    assert old is not None


def test_nothing_recorded_means_no_day(db: Session) -> None:
    d = digest.build(db, _user(db))
    assert d["day"] is None and d["money"]["month"] is None and d["money"]["fees_year_eur"] is None


def test_the_eye_learns_that_a_scan_runs(owner_client: TestClient, db: Session) -> None:
    assert owner_client.get("/api/notifications/unread-count").json() == {"unread": 0, "scanning": False, "fresh": [], "prices_at": None}
    db.add(ResearchCycle(status="running", trigger="manual", started_at=utcnow(), universe_size=0, passed_filters=0, analysed=0, candidates=0, data_warnings=[], market={}, engine_version="t"))
    db.commit()
    assert owner_client.get("/api/notifications/unread-count").json()["scanning"] is True


def test_the_assistant_says_the_same_day_as_the_digest(db: Session) -> None:
    u, _ = many(db, SOL={"price_eur": 120.0, "change_24h_pct": 20.0}, ADA={"price_eur": 90.0, "change_24h_pct": -10.0})
    assert digest.build(db, u)["day"]["eur"] == "10.00"
    for q in ("πώς πήγε το χαρτοφυλάκιό μου σήμερα;", "τι έγινε με τα χρήματά μου σε 24 ώρες;", "ποιο νόμισμα με έβαλε μέσα σήμερα;"):
        text = _says(db, u, q)
        assert "άλλαξαν +10,00 €" in text and "• SOL: +20,00 €" in text and "• ADA: -10,00 €" in text, q
    assert "Τα χρήματά σου στις 24 ώρες: +10,00 €" in _says(db, u, "τι νέα;")


def test_only_the_last_day_is_the_day() -> None:
    for q in ("πόσα έβγαλα χθες;", "πόσα λεφτά μου πήγαν σε προμήθειες μέχρι σήμερα;", "πόσα χρήματά μου πήγαν σε χρεώσεις σήμερα;", "πώς πήγε το χαρτοφυλάκιό μου από την αρχή μέχρι σήμερα;", "πώς πήγαν τα λεφτά μου ως σήμερα;", "τι έγινε με τα λεφτά μου στην τράπεζα σήμερα;", "πόσα χρήματά μου πάνε για κρυπτό σήμερα;", "πώς πάει το χαρτοφυλάκιό μου;", "τι έκανε η αγορά σήμερα;", "ποιο νόμισμα ανέβηκε σήμερα;"):
        assert agent_rules.own(tokenize(q), 0, False) != "day", q


def test_the_percent_of_a_day_with_quick_trades() -> None:
    there_and_back = [tx(1, "buy", "SOL", 5, "10", "100"), tx(2, "sell", "SOL", 3, "10", "99")]
    d = day_result.of(there_and_back, quotes(SOL=(99.0, 1.0)), NOW)
    assert d and d["eur"] == "-10.00" and d["pct"] == -1.0  # on the 1.000 € that were in, not on the 10 € that are missing
    gain = [tx(1, "buy", "SOL", 5, "10", "100"), tx(2, "sell", "SOL", 3, "10", "102")]
    d = day_result.of(gain, quotes(SOL=(99.0, 1.0)), NOW)
    assert d and d["eur"] == "20.00" and d["pct"] == 2.0
    dust = [tx(1, "buy", "SOL", 90, "1", "100"), tx(2, "sell", "SOL", 50, "0.99999", "100")]
    assert day_result.of(dust, quotes(), NOW) is None  # nothing is held, so nothing is missing


def test_a_newer_price_is_not_joined_with_an_older_change(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u, _ = many(db, SOL={"price_eur": 100.0, "change_24h_pct": 0.0}, BTC={"price_eur": 100.0, "change_24h_pct": 25.0})
    monkeypatch.setattr(live_prices, "_kept", {"sol": live_prices.Live(80.0, utcnow())})
    d = digest.build(db, u)
    sol = next(c for c in d["day"]["coins"] if c["symbol"] == "SOL")
    assert sol["eur"] == "-20.00" and round(sol["change_pct"], 6) == -20.0
    assert next(c for c in d["coins"] if c["symbol"] == "SOL")["change_24h_pct"] == sol["change_pct"]


def test_an_old_scan_says_nothing_about_today(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _user(db)
    free_venue(db)
    real(db, u, "buy", 9, "1", "100", "sol", "SOL")
    scan(db, 72, {"SOL": {"change_24h_pct": 7.0}})
    monkeypatch.setattr(live_prices, "_kept", {"sol": live_prices.Live(80.0, utcnow())})
    d = digest.build(db, u)
    assert d["market"]["old"] is True and d["day"]["eur"] is None and d["day"]["missing"] == ["SOL"]
    assert next(c for c in d["coins"] if c["symbol"] == "SOL")["change_24h_pct"] is None


def test_stops_that_are_not_checked_yet_are_not_a_figure(db: Session) -> None:
    u, _ = many(db, SOL={"price_eur": 120.0})
    s = digest.build(db, u)["money"]["at_stops"]
    assert s["waiting"] is True and s["stands"] == "none"


def test_a_group_of_followed_coins_opens_the_list(db: Session) -> None:
    u = _user(db)
    for sym in ("SOL", "ADA", "XRP"):
        follow(db, u, sym)
    scan(db, 1, {s: {"price_eur": 70.0} for s in ("SOL", "ADA", "XRP")})
    group = next(i for i in digest.build(db, u)["folded"] if i.get("parts"))
    assert group["link"] == "/watchlist"
