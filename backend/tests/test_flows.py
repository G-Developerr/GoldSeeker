# ruff: noqa: E501
"""0.22.0: who is in a hurry, buyers or sellers, and how big the trades are."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.providers.binance import Binance, Candle
from app.services import agent_nlu as nlu
from app.services import flows
from tests.market_fakes import FakeMarket, default_coins
from tests.test_research import _api

START = datetime(2026, 1, 1, tzinfo=UTC)


def days(n: int = 200, last_share: float = 0.5, last_trades: int = 100, **kw) -> list[Candle]:  # type: ignore[no-untyped-def]
    """Shares that wave around 50%, and a last week that differs."""
    out = []
    for i in range(n):
        late = i >= n - 7
        share = last_share if late else 0.5 + 0.01 * ((i % 11) - 5) / 5
        trades = last_trades if late else 100 + i % 5
        out.append(Candle(START + timedelta(days=i), 1, 1.1, 0.9, 1, 1000, 1000, kw.get("trades", trades), kw.get("taker", 1000 * share)))
    return out


def test_an_unusual_week_is_told_from_a_usual_one() -> None:
    quiet = flows.measure(days())
    assert quiet and quiet["pressure"] == "usual" and quiet["buyers_pct"] == 50 and quiet["net_7d"] == 0
    buyers = flows.measure(days(last_share=0.55, last_trades=50))
    assert buyers and buyers["pressure"] == "buyers" and buyers["pressure_rank"] == 100
    assert buyers["net_7d"] == pytest.approx(700) and buyers["volume_7d"] == 7000
    assert buyers["trades"] == "bigger" and buyers["trade"] == 20 and buyers["trade_ratio"] > 1.9
    sellers = flows.measure(days(last_share=0.45, last_trades=300))
    assert sellers and sellers["pressure"] == "sellers" and sellers["trades"] == "smaller" and sellers["net_7d"] < 0
    assert len(sellers["days"]) == flows.DAYS_SHOWN and sellers["as_of"] == "2026-07-19"


def test_what_is_not_known_is_not_guessed() -> None:
    assert flows.measure(days(100)) is None  # short past
    assert flows.measure([]) is None
    hole = days()
    hole[150] = Candle(hole[150].open_time, 1, 1.1, 0.9, 1, 1000, 1000)
    assert flows.measure(hole) is None  # one day without the split
    assert flows.measure(days(taker=0)) is None  # a week without a single buyer in a hurry is a broken source
    constant = flows.measure(days(taker=500, trades=100))
    assert constant and constant["pressure"] == "usual" and constant["trades"] == "usual"  # equal weeks are not "low"
    f = flows.in_eur(flows.measure(days(last_share=0.55)), None)
    assert f and f["net_7d_eur"] is None and "net_7d" not in f  # no rate: unknown, never dollars called euro
    assert flows.together([f]) is None and flows.together([]) is None


def test_the_market_weighs_each_coin_by_its_volume() -> None:
    a = flows.in_eur(flows.measure(days(last_share=0.55)), 2.0)
    b = flows.in_eur(flows.measure(days(last_share=0.45)), 1.0)
    assert a and b
    m = flows.together([a, b])
    assert m and m["buyers"] == m["sellers"] == 1 and m["volume_7d_eur"] == 21000 and m["net_7d_eur"] == 700
    assert m["buyers_pct"] == 51.7


def test_the_source_is_checked() -> None:
    def row(trades: object, taker: object) -> list:
        return [int(START.timestamp() * 1000), "1", "1.1", "0.9", "1", "10", 0, "10", trades, "5", taker, "0"]

    b = Binance.__new__(Binance)
    b.get_json = lambda *a, **k: type("F", (), {"data": rows})()  # type: ignore[method-assign,assignment]
    rows = [row(7, "4"), row(-1, "11"), row("x", "nan"), row(3, None)[:9]]
    got = [(c.trades, c.taker_quote) for c in b.klines("X")]
    assert got == [(7, 4.0), (None, None), (None, None), (3, None)]


def test_the_page_and_the_assistant(owner_client: TestClient, db: Session) -> None:
    c = _api(owner_client, FakeMarket(default_coins()))
    empty = c.get("/api/market/flows").json()
    assert empty["coins"] == [] and empty["market"] is None and empty["study"]["coins"] == 40

    def ask(q: str) -> str:
        return c.post("/api/agent/chat", json={"message": q}).json()["answer"]["content"]

    assert "σάρωση" in ask("τι κάνουν οι φάλαινες;")
    assert c.post("/api/research/run").status_code == 200
    r = c.get("/api/market/flows").json()
    assert r["coins"] and r["market"]["coins"] == len(r["coins"]) <= r["analysed"]
    assert all(x["net_7d_eur"] == 0 and x["pressure"] == "usual" and "days" not in x for x in r["coins"])
    market = ask("τι κάνουν οι φάλαινες;")
    assert "το ίδιο και οι δύο" in market and "Μεγαλύτερες συναλλαγές" in market and "σαν σήμα" in market
    assert "BTC: οι αγοραστές που βιάστηκαν ήταν το 50,0% του όγκου" in ask("ποιοι σπρώχνουν το btc;")
    one = c.get("/api/research/assets/" + r["coins"][0]["coingecko_id"]).json()
    assert len(one["technical"]["flow"]["days"]) == flows.DAYS_SHOWN


COINS = [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("SOL", "Solana", 5), nlu.Coin("LINK", "Chainlink", 12)]


@pytest.mark.parametrize("q", ["τι κάνουν οι φάλαινες;", "ποιοι αγοράζουν το sol;", "ποιος σπρώχνει το link", "πίεση πωλητών στο btc;", "οι μεγάλοι πουλάνε;", "ti kanoun oi falaines"])
def test_questions_about_who_pushes(q: str) -> None:
    assert nlu.understand(q, [], COINS).intents == ["flows"]


@pytest.mark.parametrize("q", ["τι να αγοράσω", "να πουλήσω το sol;", "πώς πάει η αγορά;", "ποιος πουλάει sol με λιγότερη χρέωση", "να βάλω 50€ στο btc;", "πόσο έχει το sol;"])
def test_other_questions_stay_what_they_were(q: str) -> None:
    assert nlu.understand(q, [], COINS).intents != ["flows"]
