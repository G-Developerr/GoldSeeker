# ruff: noqa: E501
"""0.33: the estimate of the 2027 tax and the folder with the papers. Every figure can be checked by hand."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import PortfolioTransaction, ProofDocument, User
from app.services import portfolio, presell, privacy, proofs, tax
from tests.test_benchmark import free_venue
from tests.test_digest import scan
from tests.test_phase6 import _user

PDF = b"%PDF-1.7\nmade up"
JUNE = datetime(2027, 6, 1, 9, tzinfo=UTC)


def tx(db: Session, u: User, kind: str, at: datetime, qty: str, price: str, fee: str = "0", sym: str = "SOL", **data: object) -> int:
    t = PortfolioTransaction(user_id=u.id, kind=kind, symbol=sym, coingecko_id=sym.lower(), executed_at=at, data={"quantity": qty, "price_eur": price, "fee_eur": fee, **data})
    db.add(t)
    db.commit()
    return t.id


def when(year: int, month: int = 3, day: int = 1) -> datetime:
    return datetime(year, month, day, 12, tzinfo=UTC)


@pytest.mark.parametrize(("gain", "due"), [("0", "0"), ("-300", "0"), ("499.99", "0"), ("500", "0"), ("500.01", "50.00"), ("501", "50.10"), ("555.56", "55.56"), ("1000", "100.00")])
def test_above_the_line_the_whole_gain_is_taxed(gain: str, due: str) -> None:
    assert tax.due(D(gain)) == D(due)


def test_between_500_and_555_56_less_stays_than_at_500() -> None:
    assert tax.WORSE_UNTIL == D("555.56")
    assert D("555.55") - tax.due(D("555.55")) < 500 <= D("555.56") - tax.due(D("555.56"))


def test_average_cost_with_fees_and_only_sales_from_2027(db: Session) -> None:
    u = _user(db)
    tx(db, u, "buy", when(2025), "1", "100", "1")
    tx(db, u, "buy", when(2026), "1", "200", "1")
    tx(db, u, "sell", when(2026, 12, 31), "0.5", "900")  # before the law
    tx(db, u, "sell", datetime(2026, 12, 31, 22, 30, tzinfo=UTC), "0.5", "500", "2")  # half past midnight of 1/1/2027 in Athens
    v = tax.build(db, u, 2027, JUNE)
    assert [(s["received_eur"], s["cost_eur"], s["gain_eur"]) for s in v["sales"]] == [("248.00", "75.50", "172.50")]
    assert (v["gain_eur"], v["tax_eur"], v["state"], v["room_eur"], v["share_pct"]) == ("172.50", "0", "under", "327.50", 34.5)
    assert v["started"] and v["in_progress"] and v["years"] == [2027]


def test_before_2027_it_shows_the_year_to_come(db: Session) -> None:
    v = tax.build(db, _user(db), None, when(2026, 12, 24))
    assert v["year"] == 2027 and not v["started"] and v["sales"] == [] and v["gain_eur"] == "0"


def test_a_swap_hands_over_its_cost_and_the_sale_after_it_is_taxed(db: Session) -> None:
    u = _user(db)
    tx(db, u, "buy", when(2027, 1), "1", "100", "0", "BTC")
    at = when(2027, 2)
    tx(db, u, "buy", at, "10", "80", "0", "SOL", exchanged=True)  # the purchase was written first
    tx(db, u, "sell", at, "1", "800", "0", "BTC")
    v = tax.build(db, u, 2027, JUNE)
    assert v["gain_eur"] == "0" and [(s["symbol"], s["swap"], s["gain_eur"]) for s in v["sales"]] == [("BTC", True, None)]
    assert v["buys"] == 1 and v["missing_papers"] == 1  # what was swapped needs no paper of its own
    tx(db, u, "sell", when(2027, 3), "5", "90")
    v = tax.build(db, u, 2027, JUNE)
    assert v["gain_eur"] == "400.00" and v["state"] == "near"  # 450 minus half of the 100


def test_losses_are_carried_five_years_and_used_once(db: Session) -> None:
    nets = {2027: D(-1000), 2028: D(400), 2029: D(350), 2030: D(-500), 2031: D(900), 2032: D(900)}
    assert tax.carried_into(nets, 2028) == 1000 and tax.base(D(400), D(1000)) == 0
    assert tax.carried_into(nets, 2029) == 600 and tax.carried_into(nets, 2031) == 250  # a loss up to 500 is not carried
    assert tax.due(tax.base(D(900), D(250))) == D("65.00") and tax.carried_into(nets, 2032) == 0
    assert tax.carried_into({2027: D(-1000)}, 2032) == 1000 and tax.carried_into({2027: D(-1000)}, 2033) == 0
    assert tax.base(D(-700), D(300)) == -700


def test_the_line_is_looked_at_after_older_losses(db: Session) -> None:
    """Paragraph 7 of the article: 900 of gain with 600 of older losses is 300, so nothing is due."""
    assert tax.due(tax.base(D(900), D(600))) == 0 and tax.due(tax.base(D(1101), D(600))) == D("50.10")
    u = _user(db)
    tx(db, u, "buy", datetime(2027, 1, 5, tzinfo=UTC), "10", "100")
    tx(db, u, "sell", datetime(2027, 3, 5, tzinfo=UTC), "4", "0")  # 400 lost
    tx(db, u, "sell", datetime(2027, 4, 5, tzinfo=UTC), "2", "0")  # 200 more
    tx(db, u, "sell", datetime(2028, 2, 5, tzinfo=UTC), "2", "550")  # 900 won
    at = datetime(2028, 6, 1, tzinfo=UTC)
    v = tax.build(db, u, now=at)
    assert (D(v["gain_eur"]), D(v["counts_eur"]), v["state"], D(v["room_eur"]), D(v["tax_eur"]), D(v["used_losses_eur"])) == (900, 300, "under", 200, 0, 600)
    r = tax.of_sale(db, u, "SOL", D(2), D(600), at)  # 400 more: 700 count
    assert r is not None and r["crosses"] and (D(r["before_eur"]), D(r["after_eur"]), D(r["tax_after_eur"])) == (300, 700, 70)
    assert D("0.98") < D(r["most_quantity"]) < 1  # a little less than half: 200 more would be exactly 500


def test_a_purchase_without_paper_counts_as_free(db: Session) -> None:
    u = _user(db)
    a = tx(db, u, "buy", when(2026), "1", "400")
    b = tx(db, u, "buy", when(2026, 4), "1", "600")
    tx(db, u, "sell", when(2027), "1", "700")
    v = tax.build(db, u, 2027, JUNE)
    assert v["gain_eur"] == "200.00" and v["missing_papers"] == 2
    assert v["without_papers"] == {"gain_eur": "700.00", "tax_eur": "70.00", "differs": True}
    d = proofs.add(db, u, "statement.pdf", PDF, [a])
    assert tax.build(db, u, 2027, JUNE)["without_papers"]["gain_eur"] == "500.00"
    proofs.cover(db, u, d.id, [a, b])
    v = tax.build(db, u, 2027, JUNE)
    assert v["missing_papers"] == 0 and not v["without_papers"]["differs"]


def test_the_check_before_a_sale_says_when_the_line_is_crossed(db: Session) -> None:
    free_venue(db)
    u = _user(db)
    scan(db, 0, {"SOL": {"price_eur": 100.0}})
    tx(db, u, "buy", utcnow() - timedelta(days=30), "20", "50")
    now = datetime(2027, 6, 1, 9, tzinfo=UTC)
    r = presell.check(db, u, "SOL", percent=D(100), now=now)
    t = r["tax"]
    assert t and (t["gain_eur"], t["tax_after_eur"], t["extra_eur"], t["crosses"]) == ("1000.00", "100.00", "100.00", True)
    assert t["most_quantity"] == "9.899" and t["most_pct"] == 49.5
    assert any(p["level"] == "warn" and "9,899 κομμάτια" in p["text"] for p in r["points"])
    r = presell.check(db, u, "SOL", percent=D(50), now=now)
    assert r["tax"]["extra_eur"] == "0" and any("Χωρίς φόρο" in p["text"] for p in r["points"])
    tx(db, u, "sell", datetime(2027, 1, 2, 9, tzinfo=UTC), "12", "100")  # 600 of gain already
    r = presell.check(db, u, "SOL", percent=D(50), now=now)
    assert r["tax"]["extra_eur"] == "20.00" and not r["tax"]["crosses"]
    r = presell.check(db, u, "SOL", percent=D(50), now=when(2026, 12, 30))
    assert not r["tax"]["started"] and any("1/1/2027" in p["text"] for p in r["points"])


def test_an_unknown_fee_gives_no_tax(db: Session) -> None:
    assert tax.of_sale(db, _user(db), "SOL", D(1), None, JUNE) is None and tax.words(None) == []


# ---------------------------------------------------------------- the folder


@pytest.mark.parametrize(("name", "raw", "why"), [
    ("a.exe", b"MZ", "PDF"), ("a.pdf", b"<html>", "πραγματικό"), ("a.png", PDF, "πραγματικό"), ("a.pdf", b"", "άδειο"), ("a.svg", b"<svg/>", "PDF"), ("a.html", b"x", "PDF"), ("...", PDF, "PDF|όνομα"),
])  # fmt: skip
def test_only_real_papers_go_in(db: Session, name: str, raw: bytes, why: str) -> None:
    with pytest.raises(proofs.ProofError, match=why):
        proofs.add(db, _user(db), name, raw)


def test_names_cannot_be_paths() -> None:
    assert proofs.clean_name("../../etc/pass:wd.pdf") == "passwd.pdf"
    assert proofs.clean_name("C:\\Users\\x\\Απόδειξη Ιουνίου.PDF") == "Απόδειξη Ιουνίου.PDF"
    assert proofs.clean_name("fdp\u202e.pdf") == "fdp.pdf"
    assert len(proofs.clean_name("α" * 400 + ".pdf")) == 104


def test_the_folder_has_a_limit_and_the_same_file_goes_in_once(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _user(db)
    a = tx(db, u, "buy", when(2026), "1", "400")
    first = proofs.add(db, u, "a.pdf", PDF)
    assert proofs.add(db, u, "b.pdf", PDF, [a]).id == first.id and first.data["tx_ids"] == [a]
    monkeypatch.setattr(proofs, "ALL_BYTES", len(PDF) + 3)
    with pytest.raises(proofs.ProofError, match="γέμισε"):
        proofs.add(db, u, "c.csv", b"a;b;c")
    monkeypatch.setattr(proofs, "MOST_BYTES", 4)
    with pytest.raises(proofs.ProofError, match="ως"):
        proofs.add(db, u, "c.csv", b"a;b;c")


def test_papers_are_encrypted_and_the_export_has_only_their_names(db: Session) -> None:
    u = _user(db)
    proofs.add(db, u, "statement.pdf", PDF)
    raw = " ".join(str(x) for x in db.execute(text("SELECT data, content FROM proof_documents")).one())
    assert "statement" not in raw and "PDF" not in raw
    out = privacy.records(db, u)["proof_documents"]
    assert out[0]["data"]["name"] == "statement.pdf" and "content" not in out[0]


def test_a_deleted_purchase_leaves_its_paper(db: Session) -> None:
    u = _user(db)
    a = tx(db, u, "buy", when(2026), "1", "400")
    d = proofs.add(db, u, "a.pdf", PDF, [a])
    portfolio.delete_transaction(db, u, a)
    assert d.data["tx_ids"] == []


def test_the_zip_for_the_accountant(db: Session) -> None:
    u = _user(db)
    a = tx(db, u, "buy", when(2026), "1", "400", "2")
    tx(db, u, "buy", when(2026, 5), "1", "500")
    d = proofs.add(db, u, "Απόδειξη.pdf", PDF, [a])
    z = zipfile.ZipFile(io.BytesIO(proofs.folder(db, u)))
    assert z.read(f"apodeiktika/{d.id:03d}-Απόδειξη.pdf") == PDF
    index = z.read("agores-kai-apodeiktika.csv").decode("utf-8-sig").splitlines()
    assert "402,00" in index[1] and "Απόδειξη.pdf" in index[1] and "ΛΕΙΠΕΙ" in index[2]
    assert any(n.startswith("katastasi-2026") for n in z.namelist())


def test_the_pages_answer(owner_client: TestClient, db: Session) -> None:
    c = owner_client
    assert c.get("/api/tax").json()["rule"]["rate_pct"] == 10
    r = c.post("/api/tax/documents", content=PDF, headers={"X-File-Name": quote("Απόδειξη Μαΐου.pdf")})
    doc = r.json()["id"]
    r = c.get(f"/api/tax/documents/{doc}/file")
    assert r.content == PDF and r.headers["content-disposition"].startswith("attachment") and r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/tax/documents").json()["documents"][0]["name"] == "Απόδειξη Μαΐου.pdf"
    assert c.put(f"/api/tax/documents/{doc}/covers", json={"tx_ids": [999]}).status_code == 422
    assert c.post("/api/tax/documents", content=b"x" * (proofs.MOST_BYTES + 1), headers={"X-File-Name": "a.csv"}).status_code == 413
    assert c.get("/api/tax/folder.zip").headers["content-type"] == "application/zip"
    assert c.delete(f"/api/tax/documents/{doc}").status_code == 200 and c.get(f"/api/tax/documents/{doc}/file").status_code == 404
    assert db.query(ProofDocument).count() == 0
    c.post("/api/auth/logout")
    assert c.get("/api/tax").status_code == 401 and c.get("/api/tax/folder.zip").status_code == 401


def test_the_imported_file_can_stay_as_proof(owner_client: TestClient, db: Session) -> None:
    from tests.test_revolut_import import ENGLISH

    raw = ENGLISH.encode()
    lines = [r["line"] for r in owner_client.post("/api/portfolio/import/revolut-x/preview", content=raw).json()["rows"] if r["status"] == "new"]
    r = owner_client.post(f"/api/portfolio/import/revolut-x?lines={','.join(map(str, lines))}", content=raw, headers={"X-Keep-Name": "statement.csv"}).json()
    assert r["imported"] == len(lines) and r["kept"]
    v = owner_client.get("/api/tax/documents").json()
    assert all(b["covered"] for b in v["buys"]) and len(v["documents"][0]["tx_ids"]) == len(v["buys"])


def test_a_loss_an_older_year_and_other_things_are_not_answered_as_a_gain(db: Session) -> None:
    from tests.test_agent_review_031 import ask, says

    u = _user(db)
    for q, word, never in (
        ("Αν χάσω 2000 ευρώ πόσο φόρο θα πληρώσω;", "Με ζημιά δεν πληρώνεις", "200,00"), ("Έχασα 800€, πληρώνω φόρο;", "Με ζημιά δεν πληρώνεις", "80,00"),
        ("Πούλησα το 2026 και κέρδισα 900 ευρώ, πόσο φόρο πληρώνω;", "Πωλήσεις του 2026 δεν πιάνονται", "90,00"),
        ("Κέρδισα 3000 ευρώ από μετοχές, τι φόρο έχω;", "μόνο τον κανόνα για τα κρυπτονομίσματα", "300,00"),
        ("Κέρδισα 3000 ευρώ από πωλήσεις, πόσο φόρο θα πληρώσω;", "περίπου 300,00", "xxx"), ("πληρώνω φόρο αν κρατήσω απλά τα κρυπτονομίσματα;", "Όσο κρατάς", "xxx"),
    ):  # fmt: skip
        assert ask(q).intents[0] == "tell", q
        said = says(db, u, q)
        assert word in said and never not in said, (q, said)


def test_a_question_with_the_owners_numbers_stays_here(db: Session) -> None:
    from app.services import agent_care
    from app.services.agent_skills import Ctx
    from tests.test_agent_review_031 import ask

    u = _user(db)
    for q in ("Κέρδισα 3000 ευρώ από πωλήσεις, πόσο φόρο θα πληρώσω;", "Έχασα 800€, πληρώνω φόρο;", "Πήρα 300€ από staking, τι φόρο έχω;"):
        assert agent_care.tax_of(Ctx(db, u, ask(q), "Τζίνι", None)).private, q  # type: ignore[arg-type]
    c = Ctx(db, u, ask("Αν πουλήσω το SOL θα πληρώσω 10% φόρο;"), "Τζίνι", None)  # type: ignore[arg-type]
    assert agent_care._part(c) is None  # noqa: SLF001
    c = Ctx(db, u, ask("Αν πουλήσω το 30% του SOL πόσο φόρο θα πληρώσω;"), "Τζίνι", None)  # type: ignore[arg-type]
    assert agent_care._part(c) == 30  # noqa: SLF001


def test_a_swap_typed_by_hand_hands_over_its_cost(db: Session) -> None:
    u = _user(db)
    at = datetime(2026, 11, 5, 9, 0, 17, tzinfo=UTC)

    def add(kind: str, symbol: str, qty: str, price: str, when: datetime, **kw: Any) -> None:
        portfolio.add_transaction(db, u, kind=kind, symbol=symbol, quantity=D(qty), price_eur=D(price), fee_eur=D(0), executed_at=when, **kw)

    add("buy", "BTC", "1", "100", at - timedelta(days=9))
    with pytest.raises(portfolio.PortfolioError, match="Γράψε πρώτα την πώληση"):
        add("buy", "SOL", "8", "100", at, exchanged=True)
    add("sell", "BTC", "1", "800", at)
    with pytest.raises(portfolio.PortfolioError, match="περίπου όση"):
        add("buy", "SOL", "80", "100", at, exchanged=True)  # the rest would be new money outside every limit
    add("buy", "SOL", "8", "100", at + timedelta(seconds=30), exchanged=True)  # the form writes minutes
    with pytest.raises(portfolio.PortfolioError, match="Γράψε πρώτα την πώληση"):
        add("buy", "ETH", "8", "100", at, exchanged=True)  # one sale pays once
    b = tax.book(portfolio.transactions(db, u))
    assert b.held["SOL"].cost == 100 and [s.swap for s in b.sales] == [True]
    text = zipfile.ZipFile(io.BytesIO(proofs.folder(db, u))).read("agores-kai-apodeiktika.csv").decode()
    assert "Ανταλλαγή" in text and "SOL;8;100,00" in text and text.count("ΛΕΙΠΕΙ") == 1


def test_the_advice_never_lands_over_the_line_and_papers_are_mentioned(db: Session) -> None:
    u = _user(db)
    now = datetime(2027, 6, 1, tzinfo=UTC)
    tx(db, u, "buy", datetime(2026, 5, 1, tzinfo=UTC), "777.7", "3.33333")
    r = tax.of_sale(db, u, "SOL", D(700), D(700) * D("4.59777"), now)
    assert r is not None and r["crosses"]
    q = D(r["most_quantity"])
    after = tax.of_sale(db, u, "SOL", q, q * D("4.59777"), now)
    assert after is not None and not after["crosses"] and 490 < D(after["after_eur"]) <= 500
    assert D(after["without_papers_eur"]) > 0 and any("αποδεικτικό" in w["text"] for w in tax.words(after))
