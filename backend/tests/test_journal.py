# ruff: noqa: E501
"""0.13: the decision journal, the yearly statement and the full privacy export."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import DecisionEntry, Notification, PaperTrade, PortfolioTransaction, User
from app.services import agent_nlu as nlu
from app.services import automation, backups, jobs, journal, portfolio, statement, weekly
from tests.test_agent import _agent_client, _ask
from tests.test_benchmark import account, free_venue, market, real, trade
from tests.test_phase6 import _asset, _user, fake_source

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def _no_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(automation, "_last_journal", None)


def prices(sol: Any, btc: Any = 100.0) -> Any:
    fn = {"SOLUSDT": sol, "BTCUSDT": btc, "ETHUSDT": 100.0, "EURUSDT": 1.0}

    def f(pair: str, t: datetime) -> float:
        p = fn[pair]
        return p(t) if callable(p) else p

    return fake_source(f)


def tx(db: Session) -> PortfolioTransaction:
    row = db.scalars(select(PortfolioTransaction).order_by(PortfolioTransaction.id.desc())).first()
    assert row is not None
    return row


def write(db: Session, u: User, days_ago: float, kind: str = "buy", reasons: tuple[str, ...] = ("trend",), horizon: int = 7,
          confidence: int = 2, late: timedelta = timedelta(0)) -> DecisionEntry:
    at = NOW - timedelta(days=days_ago)
    db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol="SOL", coingecko_id="solana", executed_at=at,
                                data={"quantity": "1", "price_eur": "100", "fee_eur": "0"}))
    db.commit()
    return journal.create(db, u, source="real", trade_id=tx(db).id, reasons=list(reasons), confidence=confidence, horizon_days=horizon,
                          text="γιατί", now=at + late)


# ---------------------------------------------------------------- writing


def test_entry_comes_from_the_trade_itself(db: Session) -> None:
    u = _user(db)
    _asset(db)
    real(db, u, "sell", 0, "1", "100")
    t = tx(db)
    r = journal.create(db, u, source="real", trade_id=t.id, action="skip", coingecko_id="bitcoin", reasons=["target", "target"], confidence=3,
                       horizon_days=30, text="  έφτασε εκεί που ήθελα  ", now=NOW)
    assert (r.action, r.symbol, r.pair, r.decided_at) == ("sell", "SOL", "SOLUSDT", t.executed_at)
    assert r.data["reasons"] == ["target"] and r.data["text"] == "έφτασε εκεί που ήθελα"
    with pytest.raises(journal.JournalError, match="ήδη"):
        journal.create(db, u, source="real", trade_id=t.id, reasons=["dip"], confidence=1, horizon_days=7, now=NOW)
    assert len(journal.entries(db, u)) == 1


def test_only_own_and_manual_trades(db: Session) -> None:
    u = _user(db)
    other = User(username="other", password_hash="x", role="owner")
    db.add(other)
    db.commit()
    free_venue(db)
    acc = account(db, u, 5)
    trade(db, acc, "buy", 1, "1", "100")
    t = db.scalar(select(PaperTrade))
    assert t is not None
    args: dict[str, Any] = {"source": "paper", "trade_id": t.id, "reasons": ["dip"], "confidence": 1, "horizon_days": 7, "now": NOW}
    with pytest.raises(journal.JournalError, match="Δεν βρέθηκε"):
        journal.create(db, other, **args)
    t.reason = "stop"
    db.commit()
    with pytest.raises(journal.JournalError, match="αυτόματα"):
        journal.create(db, u, **args)
    assert journal.pending(db, u, NOW) == []
    with pytest.raises(journal.JournalError, match="λόγους"):
        journal.create(db, u, **{**args, "reasons": ["trend", "dip", "news", "tip"]})
    with pytest.raises(journal.JournalError, match="7, 30 ή 90"):
        journal.create(db, u, **{**args, "horizon_days": 8})


def test_decision_not_to_buy_needs_a_measurable_coin(db: Session) -> None:
    u = _user(db)
    _asset(db)
    r = journal.create(db, u, source="idea", action="skip", coingecko_id="solana", reasons=["news"], confidence=2, horizon_days=7, now=NOW)
    assert r.symbol == "SOL" and r.decided_at == NOW and r.tx_id is None
    with pytest.raises(journal.JournalError, match="νόμισμα"):
        journal.create(db, u, source="idea", action="skip", coingecko_id="unknown", reasons=["news"], confidence=2, horizon_days=7, now=NOW)
    with pytest.raises(journal.JournalError, match="Διάλεξε"):
        journal.create(db, u, source="idea", action="buy", coingecko_id="solana", reasons=["news"], confidence=2, horizon_days=7, now=NOW)


def test_the_thought_locks_but_the_lesson_does_not(db: Session) -> None:
    u = _user(db)
    r = write(db, u, 10)
    at = r.created_at
    journal.update(db, u, r.id, {"reasons": ["dip"], "confidence": 3, "horizon_days": 30, "text": "άλλο"}, now=at + timedelta(hours=5))
    assert r.data["reasons"] == ["dip"] and r.horizon_days == 30 and r.data["confidence"] == 3 and r.data["text"] == "άλλο"
    with pytest.raises(journal.JournalError, match="κλείδωσε"):
        journal.update(db, u, r.id, {"reasons": ["fomo"], "lesson": "x"}, now=at + timedelta(hours=25))
    db.rollback()
    assert r.data["lesson"] is None
    journal.update(db, u, r.id, {"lesson": "να περιμένω"}, now=at + timedelta(days=9))
    assert r.data["lesson"] == "να περιμένω" and r.data["reasons"] == ["dip"]


# ---------------------------------------------------------------- measuring


def test_measured_at_each_horizon_and_in_both_directions(db: Session) -> None:
    u = _user(db)
    _asset(db)
    turn = NOW - timedelta(days=28)
    src = prices(lambda t: 100.0 if t <= turn else 120.0, lambda t: 100.0 if t <= turn else 110.0)
    bought, sold = write(db, u, 31), write(db, u, 31, "sell")
    assert journal.run(db, src, NOW) and journal.due(db, NOW) == []
    for r, mark in ((bought, "right"), (sold, "wrong")):
        db.refresh(r)
        assert sorted(r.data["results"]) == ["30", "7"]
        got = r.data["results"]["7"]
        assert got["return_pct"] == 20.0 and got["btc_pct"] == 10.0 and journal.verdict(r.action, got) == mark
        assert r.next_check_at == r.decided_at + timedelta(days=90, hours=1)
    assert journal.run(db, src, NOW) == []  # nothing twice


def test_small_moves_count_for_neither_side_and_bitcoin_is_not_compared_with_itself() -> None:
    def res(v: float) -> dict[str, Any]:
        return {"status": "done", "return_pct": v, "btc_pct": None}

    assert [journal.verdict("buy", res(v)) for v in (1.5, 1.0, -1.0, -1.5)] == ["right", "even", "even", "wrong"]
    assert journal.verdict("skip", res(-5)) == "right" and journal.verdict("hold", res(-5)) == "wrong"
    assert journal.verdict("buy", {"status": "unavailable", "reason": "no_pair"}) is None and journal.verdict("buy", None) is None


def test_bitcoin_has_no_comparison(db: Session) -> None:
    u = _user(db)
    _asset(db, "bitcoin", "BTC", "BTCUSDT")
    r = journal.create(db, u, source="idea", action="hold", coingecko_id="bitcoin", reasons=["plan"], confidence=2, horizon_days=7, now=NOW - 8 * DAY)
    journal.run(db, prices(100.0), NOW)
    db.refresh(r)
    assert r.data["results"]["7"]["btc_pct"] is None
    assert journal.stats([r])["total"]["avg_vs_btc_pct"] is None


def test_no_answer_waits_and_is_never_invented(db: Session) -> None:
    from app.providers.base import ProviderError

    u = _user(db)
    _asset(db)
    r = write(db, u, 8)

    def dead(*_: Any) -> list[Any]:
        raise ProviderError("offline")

    good = prices(100.0)

    def only_sol_fails(pair: str, *a: Any) -> list[Any]:
        if pair == "SOLUSDT":
            raise ProviderError("x")
        return good(pair, *a)

    assert journal.run(db, dead, NOW + 30 * DAY) == []  # everything is down: wait, however long it takes
    db.refresh(r)
    assert r.data["results"] == {}
    assert journal.run(db, only_sol_fails, NOW) == []
    db.refresh(r)
    assert r.data["results"] == {} and r.next_check_at is not None
    assert journal.run(db, only_sol_fails, NOW + 5 * DAY) == []  # Binance answers, this coin does not
    db.refresh(r)
    assert r.data["results"]["7"]["status"] == "unavailable"
    s = journal.stats([r])
    assert s["total"]["n"] == 0 and s["waiting"] == 0
    assert journal.out(r, NOW)["results"][0]["reason"] == "Η Binance δεν έδωσε τιμές"


def test_a_coin_without_a_pair_is_unknown(db: Session) -> None:
    u = _user(db)
    r = write(db, u, 8)
    assert r.pair is None
    journal.run(db, prices(100.0), NOW)
    db.refresh(r)
    assert r.data["results"] == {}  # a later scan may still find where it trades
    journal.run(db, prices(100.0), NOW + timedelta(days=3))
    db.refresh(r)
    assert r.data["results"]["7"] == {"status": "unavailable", "reason": "no_pair"}


def test_deleting_the_trade_keeps_the_thought(db: Session) -> None:
    u = _user(db)
    r = write(db, u, 1)
    portfolio.delete_transaction(db, u, r.tx_id or 0)
    db.refresh(r)
    o = journal.out(r, NOW)
    assert r.tx_id is None and o["trade_deleted"] is True and o["text"] == "γιατί"


def test_owner_writes_while_results_arrive(db: Session) -> None:
    """The lesson written during the (slow) download is not lost, and a deleted entry does not come back."""
    from app.core.db import session_factory

    u = _user(db)
    _asset(db)
    a, b = write(db, u, 8), write(db, u, 8)
    base = prices(130.0)
    done: list[int] = []

    def src(*args: Any) -> list[Any]:
        if not done:
            done.append(1)
            with session_factory()() as other:
                me = other.get(User, u.id)
                assert me is not None
                journal.update(other, me, a.id, {"lesson": "έμαθα"}, now=NOW)
                journal.delete(other, me, b.id)
        return base(*args)

    b_id = b.id
    journal.run(db, src, NOW)
    db.expire_all()
    row = db.get(DecisionEntry, a.id)
    assert row is not None and row.data["lesson"] == "έμαθα" and "7" in row.data["results"]
    assert db.get(DecisionEntry, b_id) is None


# ---------------------------------------------------------------- learning from it


def test_statistics_need_enough_decisions_and_leave_hindsight_out(db: Session) -> None:
    u = _user(db)
    _asset(db)
    src = prices(lambda t: 100.0 * (1 - 0.002 * (t - (NOW - 40 * DAY)) / DAY * 5))  # falls all the time
    for i in range(7):
        write(db, u, 30 - i, reasons=("fomo",))
    write(db, u, 20, reasons=("cash",), kind="sell")
    write(db, u, 19, late=timedelta(hours=49))
    journal.run(db, src, NOW)
    s = journal.stats(journal.entries(db, u))
    assert s["not_counted"] == 2 and s["total"]["n"] == 7 and s["total"]["wrong"] == 7
    assert s["by_reason"][0]["state"] == "early" and "νωρίς" in s["lines"][1] and not any("Φοβήθηκα" in ln for ln in s["lines"])
    write(db, u, 15, reasons=("fomo",))
    write(db, u, 14, reasons=("target",), kind="sell")
    journal.run(db, src, NOW)
    s = journal.stats(journal.entries(db, u))
    fomo = next(g for g in s["by_reason"] if g["key"] == "fomo")
    assert fomo["state"] == "bad" and fomo["right_pct"] == 0.0 and fomo["avg_move_pct"] < 0 and "δεν σου βγαίνει" in " ".join(s["lines"])
    target = next(g for g in s["by_reason"] if g["key"] == "target")
    assert target["right"] == 1 and target["avg_move_pct"] > 0  # the price fell after a sale: the right direction
    assert not any(w in " ".join(s["lines"]).lower() for w in ("αγόρασε ", "πούλα "))


def test_judged_at_the_chosen_horizon(db: Session) -> None:
    u = _user(db)
    _asset(db)
    r = write(db, u, 10, horizon=30)
    assert journal.run(db, prices(lambda t: 100.0 + (t - NOW + 20 * DAY) / DAY), NOW) == []  # measured at 7 days, but not judged yet
    s = journal.stats([r])
    assert s["total"]["n"] == 0 and s["waiting"] == 1 and s["next_at"] == r.decided_at + 30 * DAY


def test_pending_lists_recent_trades_without_a_thought(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    real(db, u, "buy", 20, "1", "100")
    write(db, u, 2)
    real(db, u, "buy", 1, "1", "100")
    acc = account(db, u, 5)
    trade(db, acc, "buy", 3, "1", "100")
    p = journal.pending(db, u, NOW)
    assert [(x["source"], x["action"]) for x in p] == [("real", "buy"), ("paper", "buy")]
    assert p[0]["counts_until"] == NOW + DAY


# ---------------------------------------------------------------- around it


def test_message_does_not_say_how_it_went(db: Session) -> None:
    u = _user(db)
    _asset(db)
    write(db, u, 7.5)
    write(db, u, 60)  # caught up after a long absence: measured, but no message
    n = automation.run_journal(db, NOW, lambda: (prices(lambda t: 100.0 + (t - NOW) / DAY), lambda: None))
    assert n == 2
    notes = db.scalars(select(Notification).where(Notification.kind == "journal")).all()
    assert len(notes) == 1 and notes[0].link == "/journal"
    body = notes[0].title + notes[0].body
    assert "SOL" in body and "€" not in body and "%" not in body and "γιατί" not in body and "λάθος" not in body
    assert automation.run_journal(db, NOW, lambda: (prices(100.0), lambda: None)) is jobs.SKIPPED


def test_stored_encrypted_and_in_the_backup(db: Session) -> None:
    u = _user(db)
    write(db, u, 1)
    raw = db.execute(text("SELECT data FROM decision_entries")).scalar_one()
    assert "γιατί" not in raw and "trend" not in raw
    row = backups.create(db, "manual", NOW)
    assert row.status == "ok"
    assert backups.drill(db, "manual", now=NOW)


def test_weekly_review_mentions_the_decisions(db: Session) -> None:
    u = _user(db)
    _asset(db)
    end = datetime(2026, 12, 20, 17, 0, tzinfo=UTC)
    write(db, u, 9, horizon=7)
    write(db, u, 1)
    real(db, u, "buy", 2, "1", "100")
    journal.run(db, prices(lambda t: 200.0 + (t - NOW) / DAY * 5), NOW)
    src = market({"BTCUSDT": 100.0, "ETHUSDT": 100.0, "SOLUSDT": 100.0})
    d = weekly.compose(db, u, src, end - weekly.WEEK, end)
    lines = " ".join(ln for s in d["sections"] if s["key"] == "journal" for ln in s["lines"])
    assert "1 νέα απόφαση" in lines and "1 σωστή," in lines
    assert any(t["link"] == "/journal" and "1 κίνηση (SOL)" in t["text"] for t in d["todo"])


def test_journal_api(owner_client: TestClient, db: Session, client: TestClient) -> None:
    _asset(db)
    r = owner_client.post("/api/portfolio/transactions", json={"kind": "buy", "symbol": "SOL", "coingecko_id": "solana", "quantity": "1", "price_eur": "100",
                                                               "fee_eur": "0", "executed_at": utcnow().isoformat()})
    tx_id = r.json()["id"]
    assert [p["trade_id"] for p in owner_client.get("/api/journal/pending").json()] == [tx_id]
    body = {"source": "real", "trade_id": tx_id, "reasons": ["trend"], "confidence": 2, "horizon_days": 30, "text": "σκέψη"}
    e = owner_client.post("/api/journal", json=body)
    assert e.status_code == 200 and e.json()["editable"] is True and e.json()["not_counted"] is None
    assert owner_client.post("/api/journal", json=body).status_code == 400
    assert owner_client.post("/api/journal", json={**body, "reasons": ["nonsense"]}).status_code == 400
    eid = e.json()["id"]
    p = owner_client.patch(f"/api/journal/{eid}", json={"text": None, "reasons": None, "lesson": "μάθημα"}).json()
    assert p["text"] is None and p["reasons"] == ["trend"] and p["lesson"] == "μάθημα"
    o = owner_client.get("/api/journal").json()
    assert o["pending"] == [] and len(o["entries"]) == 1 and o["stats"]["waiting"] == 1 and o["options"]["horizons"] == [7, 30, 90]
    export = owner_client.get("/api/privacy/export").json()
    assert export["decision_journal"][0]["data"]["lesson"] == "μάθημα" and export["portfolio_transactions"][0]["data"]["quantity"] == "1"
    assert owner_client.delete(f"/api/journal/{eid}").status_code == 200
    assert owner_client.delete(f"/api/journal/{eid}").status_code == 404


def test_needs_login(client: TestClient) -> None:
    for path in ("/api/journal", "/api/journal/pending", "/api/reports/statement", "/api/reports/statement.csv"):
        assert client.get(path).status_code == 401


# ---------------------------------------------------------------- the yearly statement


def record(db: Session, u: User, kind: str, at: datetime, qty: str, price: str, fee: str = "0", sym: str = "SOL") -> None:
    db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol=sym, coingecko_id=sym.lower(), executed_at=at, venue_key="revolut_x",
                                data={"quantity": qty, "price_eur": price, "fee_eur": fee}))
    db.commit()


def d(month: int, day: int, year: int = 2026, hour: int = 12) -> datetime:
    return datetime(year, month, day, hour, tzinfo=UTC)


def test_statement_average_and_fifo(db: Session) -> None:
    u = _user(db)
    record(db, u, "buy", d(6, 1, 2025), "1", "100", "1")
    record(db, u, "buy", d(2, 1), "1", "200", "1")
    record(db, u, "sell", d(3, 1), "1", "180", "2")
    record(db, u, "sell", d(4, 1), "0.5", "100")
    s = statement.build(db, u, 2026, NOW)
    # average: 302 for 2 units; FIFO: the first unit cost 101
    assert [(r["cost_average_eur"], r["result_average_eur"], r["cost_fifo_eur"], r["result_fifo_eur"]) for r in s["rows"] if r["kind"] == "sell"] == [
        ("151.00", "27.00", "101.00", "77.00"), ("75.50", "-25.50", "100.50", "-50.50")]
    t = s["totals"]
    assert t["result_average_eur"] == "1.50" and t["result_fifo_eur"] == "26.50" and t["gains_fifo_eur"] == "77.00" and t["losses_fifo_eur"] == "-50.50"
    assert t["bought_eur"] == "201.00" and t["sold_eur"] == "228.00" and t["fees_eur"] == "3.00"
    assert s["opening"] == [{"symbol": "SOL", "quantity": "1", "cost_average_eur": "101.00", "cost_fifo_eur": "101.00"}]
    assert s["closing"] == [{"symbol": "SOL", "quantity": "0.5", "cost_average_eur": "75.50", "cost_fifo_eur": "100.50"}]
    assert s["years"] == [2026, 2025] and s["buys"] == 1 and s["sells"] == 2
    old = statement.build(db, u, 2025, NOW)
    assert old["opening"] == [] and old["closing"] == s["opening"] and old["totals"]["sold_eur"] == "0"


def test_statement_totals_are_the_sum_of_the_rows(db: Session) -> None:
    u = _user(db)
    record(db, u, "buy", d(1, 5), "3", "33.335", "0.004")
    for i in range(3):
        record(db, u, "sell", d(2, 1 + i), "1", "10.005", "0.003")
    s = statement.build(db, u, 2026, NOW)
    for key, total in (("result_average_eur", "result_average_eur"), ("result_fifo_eur", "result_fifo_eur")):
        assert sum(D(r[key]) for r in s["rows"] if r[key]) == D(s["totals"][total])
    assert s["closing"] == [] and "-0.00" not in str(s)


def test_statement_year_follows_the_greek_calendar(db: Session) -> None:
    u = _user(db)
    record(db, u, "buy", datetime(2025, 12, 31, 22, 30, tzinfo=UTC), "1", "100")  # 00:30 on 1 January in Athens
    assert statement.build(db, u, 2026, NOW)["buys"] == 1 and statement.build(db, u, 2025, NOW)["buys"] == 0


def test_statement_csv_and_api(owner_client: TestClient, db: Session) -> None:
    u = db.scalar(select(User))
    assert u is not None
    record(db, u, "buy", d(1, 5), "0.5", "1000.5", "0.45")
    record(db, u, "sell", d(1, 6), "0.5", "1100", "0.5", )
    s = owner_client.get("/api/reports/statement?year=2026").json()
    assert s["totals"]["result_average_eur"] == "48.80"
    r = owner_client.get("/api/reports/statement.csv?year=2026")
    assert "goldseeker-statement-2026.csv" in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    assert rows[3][:7] == ["05/01/2026 14:00", "Αγορά", "SOL", "0,5", "1000,5", "0,45", "500,70"]
    assert rows[4][9] == "48,80" and "συμβουλή" in r.text
    assert owner_client.get("/api/reports/statement?year=2008").status_code == 400
    assert owner_client.get("/api/reports/statement?year=2050").status_code == 400


# ---------------------------------------------------------------- the assistant


@pytest.mark.parametrize(("question", "intent"), [
    ("εβγαλε αποτελεσμα η αποφαση που πηρα για το SOL;", "journal"), ("Πόσο συχνά κάνω τη σωστή επιλογή;", "journal"), ("anoikse to imerologio", "journal"),
    ("ο λογιστης μου θελει τα κερδη απο τα κρυπτο", "statement"), ("πληρωνω φορο αν κρατησω απλα τα eth", "statement"),
    ("ποσο κερδιζω", "portfolio"), ("πως αποφασιζεις ποτε να αγορασω", "rule"), ("τι προμηθειες εχει η revolut", "fees"), ("γιατι επεσε το sol", "why"),
])  # fmt: skip
def test_assistant_knows_the_questions(question: str, intent: str) -> None:
    coins = [nlu.Coin("BTC", "Bitcoin", 1), nlu.Coin("ETH", "Ethereum", 2), nlu.Coin("SOL", "Solana", 3)]
    assert nlu.understand(question, [], coins).intents[0] == intent


def test_assistant_answers_from_the_records(owner_client: TestClient, db: Session) -> None:
    _agent_client(owner_client)
    empty = _ask(owner_client, "Πώς πάνε οι αποφάσεις μου;")["content"]
    assert "άδειο" in empty
    u = db.scalar(select(User))
    assert u is not None
    this = utcnow()
    _asset(db)
    db.add(PortfolioTransaction(user_id=u.id, kind="buy", symbol="SOL", coingecko_id="solana", executed_at=this - timedelta(minutes=5),
                                data={"quantity": "2", "price_eur": "50", "fee_eur": "0.5"}))
    db.commit()
    journal.create(db, u, source="real", trade_id=tx(db).id, reasons=["dip"], confidence=2, horizon_days=7, text="έπεσε πολύ γρήγορα")
    a = _ask(owner_client, "Τι είχα γράψει όταν αγόρασα SOL;")
    assert "έπεσε πολύ γρήγορα" in a["content"] and "είχε πέσει πολύ" in a["content"] and "Κρίνεται" in a["content"]
    s = _ask(owner_client, "Βγάλε κατάσταση για τον λογιστή")["content"]
    assert "1 αγορά 100,50 €" in s and "δεν το ξέρω" in s
    raw = " ".join(r for (r,) in db.execute(text("SELECT content FROM agent_messages")).all())
    assert "έπεσε πολύ γρήγορα" not in raw and "100,50" not in raw  # private answers are kept encrypted
