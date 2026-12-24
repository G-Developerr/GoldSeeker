# ruff: noqa: E501
"""Revolut X statement import. Synthetic data only, in the shapes seen in public samples."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import AssetAssessment, AuditLog, ResearchCycle, User
from app.services import portfolio
from app.services import revolut_import as ri
from app.services.venues import seed_venues

HEAD = "Symbol,Type,Quantity,Price,Value,Fees,Date\n"
ENGLISH = HEAD + (
    'BTC,Buy,0.001,"€50,000.00",€50.00,€0.05,"Mar 8, 2026, 2:08:54 PM"\n'
    'BTC,Buy,0.001,"€50,000.00",€50.00,€0.05,"Mar 8, 2026, 2:08:54 PM"\n'
    'BTC,Sell,0.0005,"€60,000.00",€30.00,€0.03,"Jul 9, 2026, 12:05:00 AM"\n'
    'ETH,Staking reward,0.00002061,,,,"Jan 15, 2026, 12:23:31 AM"\n'
    'ETH,Send,0.5,"€2,000.00","€1,000.00",€0.00,"Jan 16, 2026, 1:00:00 PM"\n'
    'EUR,Other,,,€100.00,€0.00,"Jan 1, 2026, 1:00:00 PM"\n'
)


def _user(db: Session) -> User:
    u = User(username="owner", password_hash="x", role="owner")
    db.add(u)
    db.commit()
    return u


def rows(body: str) -> list[ri.Row]:
    return ri.parse(body.encode())


def one(cells: str) -> ri.Row:
    return rows(HEAD + cells + "\n")[0]


def test_english_statement() -> None:
    r = rows(ENGLISH)
    assert [x.status for x in r] == ["new", "new", "new", "skipped", "skipped", "skipped"]
    b = r[0]
    assert (b.kind, b.symbol, b.quantity, b.price_eur, b.fee_eur) == ("buy", "BTC", D("0.001"), D("50000"), D("0.05"))
    assert str(b.price_eur) == "50000"
    assert b.executed_at == datetime(2026, 3, 8, 12, 8, 54, tzinfo=UTC)  # winter: Athens is UTC+2
    assert r[2].executed_at == datetime(2026, 7, 8, 21, 5, tzinfo=UTC)  # summer, 12 AM is midnight
    assert [x.reason for x in r[3:]] == ["reward", "transfer", "other"]


def test_greek_statement_with_holder_details_and_semicolons() -> None:
    body = (
        "Κάτοχος;Ονομα Επωνυμο\nΔιεύθυνση;Κάπου 1\n\n"
        "Σύμβολο;Τύπος;Ποσότητα;Τιμή;Αξία;Χρεώσεις;Ημερομηνία\n"
        "SOL;Αγορά — Revolut X;1,5;1.234,50 €;1.851,75 €;1,67 €;3 Μαΐου 2026, 08:23:04\n"
        "SOL;Πώληση;0,5;1\u00a0300,00\u00a0€;650,00 €;0,59 €;04/06/2026, 9:15 μ.μ.\n"
        "SOL;Κάτι καινούργιο;0,5;1.300,00 €;650,00 €;0,59 €;04/06/2026, 9:15 μ.μ.\n"
    )
    buy, sell, odd = rows(body)
    assert (buy.kind, buy.quantity, buy.price_eur, buy.fee_eur) == ("buy", D("1.5"), D("1234.5"), D("1.67"))
    assert buy.executed_at == datetime(2026, 5, 3, 5, 23, 4, tzinfo=UTC)
    assert sell.kind == "sell" and sell.price_eur == D("1300")
    assert sell.executed_at == datetime(2026, 6, 4, 18, 15, tzinfo=UTC)
    assert (odd.status, odd.reason) == ("error", "unknown_type")


@pytest.mark.parametrize(
    ("cells", "reason"),
    [
        ('BTC,Buy,0.001,"$50,000.00",$50.00,$0.05,"Mar 8, 2026, 2:08:54 PM"', "foreign_currency"),
        ('BTC,Buy,0.001,"50,000.00",50.00,0.05,"Mar 8, 2026, 2:08:54 PM"', "unknown_currency"),
        ('BTC,Buy,0.001,"€50,000.00",€50.00,,"Mar 8, 2026, 2:08:54 PM"', "missing_fee"),
        ('BTC,Buy,0.001,"€50,000.00",€90.00,€0.05,"Mar 8, 2026, 2:08:54 PM"', "inconsistent"),
        ('BTC,Buy,0.001,"€50,000.00",€50.00,€0.05,"Mar 8, 2026"', "bad_date"),
        ('BTC,Buy,0.001,"€50,000.00",€50.00,€0.05,"03/04/2026, 14:08:54"', "bad_date"),
        ('BTC,Buy,0.001,"€50,000.00",€50.00,€0.05,"Mar 8, 2190, 2:08:54 PM"', "future_date"),
        ('BTC,Buy,abc,"€50,000.00",€50.00,€0.05,"Mar 8, 2026, 2:08:54 PM"', "bad_number"),
        ('BTC,Buy,"1,234",,,€0,"Mar 8, 2026, 2:08:54 PM"', "bad_number"),
        ('=X(),Buy,1,€50.00,€50.00,€0.05,"Mar 8, 2026, 2:08:54 PM"', "bad_symbol"),
    ],
)
def test_uncertain_rows_are_refused_with_a_reason(cells: str, reason: str) -> None:
    r = one(cells)
    assert (r.status, r.reason) == ("error", reason)
    assert reason in ri.REASON_EL


def test_ambiguous_number_uses_only_evidence_from_the_file() -> None:
    assert ri.parse_number("1,234", None) is None
    assert ri.parse_number("1,234", ".") == D("1234") and ri.parse_number("1,234", ",") == D("1.234")
    assert ri.parse_number("0,123", None) == D("0.123") and ri.parse_number("1.234.567", None) == D("1234567")
    assert ri.split_amount("50.00 SEK") == ("50.00", "SEK") and ri.split_amount("4,99€") == ("4,99", "EUR")


def test_price_of_cheap_coins_comes_from_the_value() -> None:
    r = one('PEPE,Buy,1234567,€0.00001,€12.00,€0.01,"Mar 8, 2026, 2:08:54 PM"')
    assert r.status == "new" and r.price_eur is not None and abs(r.price_eur * 1234567 - 12) < D("0.001")


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"PK\x03\x04rest", "Excel"),
        (b"%PDF-1.7", "PDF"),
        (b"a,b\n1,2\n", "στήλες"),
        (b"Type,Product,Started Date,Completed Date,Description,Amount\n", "Revolut X"),
        (b"\x00\x01\x02", "CSV"),
        (b"x" * (ri.MAX_BYTES + 1), "μεγάλο"),
    ],
)
def test_wrong_files_get_a_clear_message(raw: bytes, message: str) -> None:
    with pytest.raises(ri.ImportFileError, match=message):
        ri.parse(raw)


def test_import_then_again_finds_only_duplicates(db: Session) -> None:
    u = _user(db)
    seed_venues(db)
    c = ResearchCycle(trigger="manual", status="completed", engine_version="4.0.0", market={})
    db.add(c)
    db.flush()
    for cg, cap in (("small-btc", 1e6), ("bitcoin", 1e12)):
        db.add(AssetAssessment(cycle_id=c.id, coingecko_id=cg, symbol="BTC", name=cg, stage="analysed", reasons=[], market_cap_eur=cap))
    db.commit()
    raw = ENGLISH.encode()
    rs = ri.analyse(db, u, raw)
    assert {r.coingecko_id for r in rs[:3]} == {"bitcoin"}
    lines = {r.line for r in rs if r.status == "new"}
    assert len(ri.commit(db, u, raw, lines)) == 3
    txs = portfolio.transactions(db, u)
    assert [t.kind for t in txs] == ["buy", "buy", "sell"] and {t.venue_key for t in txs} == {"revolut_x"}
    assert portfolio.replay(txs).positions["BTC"].quantity == D("0.0015")
    again = ri.analyse(db, u, raw)
    assert [r.status for r in again[:3]] == ["duplicate"] * 3
    with pytest.raises(ri.ImportFileError, match="δεν εισάγονται"):
        ri.commit(db, u, raw, lines)
    assert len(portfolio.transactions(db, u)) == 3
    # encrypted in the database, and the audit log knows only how many
    stored = " ".join(str(x) for x in db.execute(text("SELECT data FROM portfolio_transactions")).all())
    assert "50000" not in stored and "0.05" not in stored
    log = db.scalars(select(AuditLog).where(AuditLog.action == "portfolio.imported")).one()
    assert log.detail == {"source": "revolut_x", "rows": 3}


def test_hand_typed_transaction_is_flagged_as_possible_duplicate(db: Session) -> None:
    u = _user(db)
    portfolio.add_transaction(db, u, kind="buy", symbol="BTC", quantity=D("0.001"), price_eur=D("50000"), fee_eur=D("0.05"),
                              executed_at=datetime(2026, 3, 8, 13, 0, tzinfo=UTC))
    rs = ri.analyse(db, u, ENGLISH.encode())
    assert [r.status for r in rs[:3]] == ["possible_duplicate", "new", "new"]


def test_sell_without_known_coins_is_not_imported(db: Session) -> None:
    u = _user(db)
    raw = (HEAD + 'BTC,Sell,0.0005,"€60,000.00",€30.00,€0.03,"Jul 9, 2026, 12:05:00 AM"\n').encode()
    assert ri.analyse(db, u, raw)[0].reason == "oversell"
    # choosing the sell but not the buys that cover it is refused as a whole
    rs = ri.analyse(db, u, ENGLISH.encode())
    with pytest.raises(portfolio.PortfolioError, match="ξεπερνά"):
        ri.commit(db, u, ENGLISH.encode(), {rs[2].line})
    db.rollback()
    assert portfolio.transactions(db, u) == []


def test_import_api(owner_client: TestClient, db: Session) -> None:
    seed_venues(db)
    r = owner_client.post("/api/portfolio/import/revolut-x/preview", content=ENGLISH.encode())
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["counts"] == {"new": 3, "skipped": 3}
    assert d["rows"][0]["total_eur"] == "50.05" and d["rows"][3]["reason"]
    assert owner_client.get("/api/portfolio/transactions").json() == []  # a preview saves nothing
    lines = ",".join(str(x["line"]) for x in d["rows"] if x["status"] == "new")
    r = owner_client.post(f"/api/portfolio/import/revolut-x?lines={lines}", content=ENGLISH.encode())
    assert r.status_code == 200 and r.json()["imported"] == 3
    assert len(owner_client.get("/api/portfolio/transactions").json()) == 3
    assert owner_client.post("/api/portfolio/import/revolut-x?lines=x", content=b"a").status_code == 422
    assert owner_client.post("/api/portfolio/import/revolut-x/preview", content=b"x" * (ri.MAX_BYTES + 10)).status_code == 413


def test_import_needs_the_owner(client: TestClient) -> None:
    assert client.post("/api/portfolio/import/revolut-x/preview", content=b"a").status_code in (401, 403)


def test_future_limit_is_minutes_not_days() -> None:
    from app.core.timeutil import athens_local

    soon = athens_local(datetime.now(UTC) + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
    assert one(f'BTC,Buy,0.001,"€50,000.00",€50.00,€0.05,"{soon}"').reason == "future_date"
