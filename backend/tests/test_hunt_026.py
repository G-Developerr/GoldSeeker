# ruff: noqa: E501
"""0.26.0: the cost at the stop, the fund after an overspend, signed-out phones, packed scans, breaches,
similar cases and what the owner really spent."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.timeutil import month_key, month_start_utc
from app.models import (
    AssessmentArchive,
    AssetAssessment,
    FinancialProfileVersion,
    MonthlyActual,
    ResearchCycle,
    UserSession,
    Venue,
)
from app.models.market import ImmutableRecordError
from app.providers.defillama import DefiLlama
from app.services import (
    actuals,
    agent_nlu,
    archive,
    automation,
    backups,
    evidence,
    fundamentals,
    privacy,
    push,
    scenarios,
    scoring,
    sizing,
)
from app.services import opportunity_fund as fund
from app.services.portfolio import Tx
from tests.test_agent_nlu import COINS
from tests.test_hunt_025 import _approve
from tests.test_phase3 import KW, _llama_handler
from tests.test_phase4 import _profile, _user
from tests.test_push import GOOGLE, Phone


def _venue(**kw: Any) -> Venue:
    base: dict[str, Any] = {
        "key": "x", "name": "X", "fee_model": "maker_taker", "maker_fee_pct": D("0"), "taker_fee_pct": D("0.09"),
        "supports_limit_orders": True, "min_fee_eur": None, "spread_estimate_pct": None, "is_active": True,
    }  # fmt: skip
    return Venue(**{**base, **kw})


# ---------------------------------------------------------------- the way out at the stop


def test_a_stop_pays_the_market_fee() -> None:
    v = _venue()
    assert sizing.stop_exit_pct(v) == D("0.09") and sizing.round_trip_pct(v)[0] == 0
    assert sizing.stop_exit_pct(_venue(supports_limit_orders=False)) == D("0.18")
    assert sizing.stop_exit_pct(_venue(spread_estimate_pct=D("0.1"))) == D("0.19")
    assert sizing.stop_exit_pct(_venue(taker_fee_pct=None)) is None  # unknown stays unknown
    sim = scenarios.simulate(v, D("1000"), entry=100.0, stop=90.0, target=120.0)
    rows = {r["label"]: r for r in sim["rows"]}
    assert D(rows[scenarios.AT_STOP]["net_eur"]) == D("-100.81")  # 900 € sold at the market: 0.81 €
    assert D(rows[scenarios.AT_TARGET]["net_eur"]) == D("200.00")  # a limit order at the target: nothing


# ---------------------------------------------------------------- the opportunity fund


def test_an_overspent_month_empties_the_fund(db: Session) -> None:
    u = _user(db)
    now = utcnow()
    first = month_start_utc(month_key(now))
    for _ in range(3):
        first = month_start_utc(month_key(first - timedelta(days=1)))
    _profile(db, u, approved_at=first)  # 300 € a month, three whole months ago
    months = [first + timedelta(days=5), first + timedelta(days=36), first + timedelta(days=67)]

    def buy(at: datetime, eur: str) -> Tx:
        return Tx(1, "buy", "SOL", "sol", None, at, D("1"), D(eur), D("0"), None, False)

    calm = fund.state(db, u, [buy(months[0], "100")], D("300"), True)
    wild = fund.state(db, u, [buy(months[0], "100"), buy(months[1], "450")], D("300"), True)
    # 200 left + 300 + 300, against 200 left - 150 too much + 300.
    assert D(calm["balance_eur"]) == D("800.00") and D(wild["balance_eur"]) == D("350.00")
    assert [m["over_eur"] for m in wild["months"]].count("150.00") == 1
    never_below = fund.state(db, u, [buy(months[1], "5000")], D("300"), True)
    assert D(never_below["balance_eur"]) == D("300.00")  # the last month still counts; no debt is carried


# ---------------------------------------------------------------- phones whose sign-in ran out


def test_a_phone_is_told_once_that_its_sign_in_ran_out(owner_client: TestClient, db: Session) -> None:
    phone = Phone()
    assert owner_client.post("/api/push/devices", json=phone.body(GOOGLE)).status_code == 200
    assert len(push.devices(db)) == 1
    seen: list[httpx.Request] = []
    answer = [None]

    def carrier(r: httpx.Request) -> httpx.Response:
        if answer[0]:
            raise httpx.ConnectError("offline")
        seen.append(r)
        return httpx.Response(201)

    client = httpx.Client(transport=httpx.MockTransport(carrier))
    assert push.last_words(db, client) == 0 and not seen
    s = db.scalars(select(UserSession)).one()
    s.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert push.devices(db) == []  # no more notifications there
    answer[0] = "offline"  # type: ignore[call-overload]
    assert push.last_words(db, client) == 0
    answer[0] = None
    assert push.last_words(db, client) == 1 and push.last_words(db, client) == 0 and len(seen) == 1
    told = phone.open(seen[0].content)
    assert "έληξε" in told["body"] and not any(ch.isdigit() for ch in told["body"])
    assert push.known(db, GOOGLE)  # after the next sign-in it renews itself


def test_a_closed_sign_in_is_not_written_to(owner_client: TestClient, db: Session) -> None:
    owner_client.post("/api/push/devices", json=Phone().body(GOOGLE))
    s = db.scalars(select(UserSession)).one()
    s.revoked_at, s.expires_at = utcnow(), utcnow() - timedelta(minutes=1)
    db.commit()

    def refuse(_: httpx.Request) -> httpx.Response:
        raise AssertionError("a phone that was signed out gets nothing")

    assert push.last_words(db, httpx.Client(transport=httpx.MockTransport(refuse))) == 0


# ---------------------------------------------------------------- old scans, packed


def _scan(db: Session, days_ago: int, status: str = "completed") -> ResearchCycle:
    at = utcnow() - timedelta(days=days_ago)
    c = ResearchCycle(trigger="scheduled", status=status, started_at=at, finished_at=at, engine_version="1", market={})
    db.add(c)
    db.flush()
    rows = [("btc", "candidate", "BTCUSDT", 1.5), ("eth", "analysed", "ETHUSDT", 2.25), *((f"c{i}", "filtered", None, i / 7) for i in range(30))]
    for i, (cg, stage, pair, price) in enumerate(rows):
        db.add(AssetAssessment(
            cycle_id=c.id, coingecko_id=cg, symbol=cg.upper(), name=f"Νόμισμα «{cg}»", rank=i + 1, stage=stage, reasons=["low_volume"],
            price_eur=price, candle_pair=pair, price_retrieved_at=at, venue_available=None if i % 2 else True,
        ))  # fmt: skip
    db.commit()
    return c


def _all(db: Session, cycle_id: int) -> dict[int, dict[str, Any]]:
    live = db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle_id)).all()
    return {a.id: {c: getattr(a, c) for c in archive.COLUMNS} for a in [*live, *archive.of_cycle(db, cycle_id)]}


def test_old_scans_are_packed_without_losing_a_value(db: Session, owner_client: TestClient) -> None:
    old, new = _scan(db, 120), _scan(db, 5)
    before = _all(db, old.id)
    page = owner_client.get(f"/api/research/cycles/{old.id}").json()
    assert archive.run(db) == 30
    left = db.scalar(select(func.count()).select_from(AssetAssessment).where(AssetAssessment.cycle_id == old.id))
    assert left == 2  # the candidate and the analysed one
    assert _all(db, old.id) == before and len(_all(db, new.id)) == 32
    assert owner_client.get(f"/api/research/cycles/{old.id}").json() == page
    assert archive.run(db) == 0 and archive.of_cycle(db, new.id) == []
    packed = db.scalars(select(AssessmentArchive)).one()
    packed.rows = 1
    with pytest.raises(ImmutableRecordError):
        db.commit()
    db.rollback()
    blob = backups.encrypt_blob(backups.pack(db)[0])  # and it survives a backup
    backups.restore(db, blob)
    assert _all(db, old.id) == before


def test_the_last_known_row_of_a_coin_is_never_packed(db: Session) -> None:
    old = _scan(db, 200)
    assert archive.run(db) == 0 and len(archive.of_cycle(db, old.id)) == 0
    assert len(_all(db, old.id)) == 32


def test_a_copy_that_differs_changes_nothing(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    old, _ = _scan(db, 120), _scan(db, 5)
    monkeypatch.setattr(archive, "unpack", lambda blob: [])
    with pytest.raises(archive.ArchiveError):
        archive.run(db)
    assert db.scalar(select(func.count()).select_from(AssetAssessment).where(AssetAssessment.cycle_id == old.id)) == 32
    assert db.scalar(select(func.count()).select_from(AssessmentArchive)) == 0


def test_packing_runs_by_itself_once_an_hour(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import jobs

    monkeypatch.setattr(automation, "_last_compact", None)
    _scan(db, 120), _scan(db, 5)
    now = utcnow()
    assert automation.run_compaction(db, now) == 30
    _scan(db, 110), _scan(db, 4)
    assert automation.run_compaction(db, now + timedelta(minutes=5)) is jobs.SKIPPED
    assert automation.run_compaction(db, now + timedelta(minutes=61)) == 30


# ---------------------------------------------------------------- breaches


def _hack(days_ago: int, name: str, amount: float | None, llama: str | None = None, target: str = "DeFi Protocol", parent: str | None = None) -> dict[str, Any]:
    h = {"date": int((utcnow() - timedelta(days=days_ago)).timestamp()), "name": name, "amount": amount, "returnedFunds": None,
         "classification": "Access Control", "targetType": target, "defillamaId": llama}
    return {**h, "parentProtocolId": parent} if parent else h


def _llama(hacks: Any) -> DefiLlama:
    def handler(r: httpx.Request) -> httpx.Response:
        return (httpx.Response(503) if hacks is None else httpx.Response(200, json=hacks)) if r.url.path == "/hacks" else _llama_handler(r)

    return DefiLlama(transport=httpx.MockTransport(handler), **KW)


def test_breaches_are_matched_by_id_never_by_name() -> None:
    p = _llama([
        _hack(10, "Uni V3 pool", 5e6, "2"), _hack(20, "Uni frontend", None, parent="parent#uni"), _hack(3, "Uni", 9e9), _hack(5, "Solo clone", 1e6, "77"),
        _hack(7, "Ethereum", 1e6, target="DeFi Protocol"), _hack(8, "ethereum", 2e6, target="Chain"), {"date": None, "name": "broken"}, "junk",
    ])  # fmt: skip
    fundamentals.clear_cache()
    idx = p.build_index()
    assert [h.name for h in fundamentals.hacks_of(p, idx["uni"])] == ["Uni V3 pool", "Uni frontend"]
    assert fundamentals.hacks_of(p, idx["solo"]) == []
    assert [h.amount_usd for h in fundamentals.hacks_of(p, idx["ethereum"])] == [2e6]
    fundamentals.clear_cache()


@pytest.mark.parametrize(("days", "amount", "tvl", "code"), [
    (10, 5e6, 4e8, "recent_hack"), (10, None, 4e8, "recent_hack"), (10, 2e7, 1e11, "recent_hack"), (10, 2e6, None, "recent_hack"),
    (10, 1e5, 4e8, "past_hack"), (89, 5e6, 4e8, "recent_hack"), (120, 5e6, 4e8, "past_hack"), (120, 1e5, 4e8, None), (400, 5e8, 4e8, None),
])  # fmt: skip
def test_how_much_a_breach_weighs(days: int, amount: float | None, tvl: float | None, code: str | None) -> None:
    day = (utcnow().date() - timedelta(days=days)).isoformat()
    flags = fundamentals._hack_flags([{"day": day, "name": "x", "amount_usd": amount, "returned_usd": None, "kind": None}], tvl)
    assert [f["code"] for f in flags] == ([code] if code else [])
    score, vetoes, warnings = scoring.fundamentals_score(flags)
    assert (score, vetoes, warnings) == ((0, ["recent_hack"], []) if code == "recent_hack" else (80, [], ["past_hack"]) if code else (100, [], []))


def test_unknown_breaches_are_not_no_breaches(db: Session) -> None:
    from app.models import AssetFundamentals

    row = AssetFundamentals(coingecko_id="uni", data={"detail": {"a": 1}, "defi": {"tvl_usd": 1.0}, "hacks": None, "hacks_unknown": True}, errors=["DeFiLlama Hacks"], retrieved_at=utcnow())
    assert fundamentals.unknown_sources(row) == ["DeFiLlama Hacks"]
    row.data = {**row.data, "hacks": [], "hacks_unknown": False}
    assert fundamentals.unknown_sources(row) == []
    row.data, row.errors = {k: v for k, v in row.data.items() if not k.startswith("hacks")}, []
    assert not fundamentals._fresh(row)  # stored by a version that did not ask


# ---------------------------------------------------------------- similar cases


def _signal(price: float = 100.0, stop: float = 90.0, target: float = 120.0, score: int = 70, status: str = "WAIT FOR CONFIRMATION") -> AssetAssessment:
    return AssetAssessment(symbol="X", coingecko_id="x", status=status, technical_score=score, price_eur=price, technical={"invalidation_eur": stop, "resistance_eur": target})


def test_similar_cases_say_how_many_they_were() -> None:
    e = evidence.similar(_signal(), "above")  # reward twice the risk
    assert e is not None and e["enough"] and e["cases"] == 108 and e["low_pct"] < e["target_pct"] < e["high_pct"]
    assert "108 παρόμοιες" in evidence.sentence(e) and "όχι πρόβλεψη" in evidence.sentence(e)
    near = evidence.similar(_signal(target=105.0), "above")
    assert near is not None and near["cases"] == 717
    few = evidence.similar(_signal(), "below")
    assert few is not None and not few["enough"] and "target_pct" not in few and "%" not in evidence.sentence(few)


def test_no_similar_cases_for_what_was_not_studied() -> None:
    assert evidence.similar(_signal(score=60), "above") is None
    assert evidence.similar(_signal(status="HIGH RISK"), "above") is None
    assert evidence.similar(_signal(target=99.0), "above") is None
    assert evidence.similar(_signal(), None) is None and evidence.similar(_signal(), "unknown") is None


def test_every_shown_group_is_large_enough() -> None:
    for g in evidence.GROUPS.values():
        assert g.low_pct <= g.target_pct <= g.high_pct and g.avg_low <= g.avg_pct <= g.avg_high
        assert g.target_pct + g.stop_pct <= 100


# ---------------------------------------------------------------- what was really spent


def _back(n: int) -> str:
    key = month_key(utcnow())
    for _ in range(n):
        key = month_key(month_start_utc(key) - timedelta(days=1))
    return key


def _spent(*amounts: str | None, income: str | None = "2000") -> dict[str, Any]:
    return {"income": income, "expenses": [{"label": f"e{i}", "category": "food", "amount": a} for i, a in enumerate(amounts)]}


def test_real_months_next_to_the_plan(owner_client: TestClient, db: Session) -> None:
    c = owner_client
    assert c.get("/api/finance/months").json()["months"] == []
    _approve(c)  # 2000 in, 800 out
    limits = c.get("/api/finance/summary").json()
    d = c.get("/api/finance/months").json()
    assert d["template"] == [{"label": "b", "category": "other", "planned": "800.00"}] and d["last"] == _back(1)
    d = c.put(f"/api/finance/months/{_back(1)}", json=_spent("500", "450.50")).json()
    m = d["months"][0]
    assert (m["spent"], m["over_plan"], m["left"], m["complete"]) == ("950.50", "150.50", "1049.50", True)
    d = c.put(f"/api/finance/months/{_back(2)}", json=_spent("900", None)).json()
    m = next(x for x in d["months"] if x["month"] == _back(2))
    assert m["missing"] == 1 and not m["complete"] and m["left"] is None and m["over_plan"] is None  # not zero
    assert d["average"]["finding"] is None and d["average"]["months"] == 1
    for n in (2, 3):
        d = c.put(f"/api/finance/months/{_back(n)}", json=_spent("950")).json()
    assert d["average"]["finding"] == "worse" and d["average"]["spent"] == "950.16"
    assert c.get("/api/finance/summary").json() == limits  # nothing here moves a limit
    for n in (1, 2, 3):
        d = c.put(f"/api/finance/months/{_back(n)}", json=_spent("810")).json()
    assert d["average"]["finding"] == "same" and len(d["months"]) == 3
    assert len(c.delete(f"/api/finance/months/{_back(3)}").json()["months"]) == 2
    assert c.delete(f"/api/finance/months/{_back(3)}").status_code == 404


def test_months_refuse_what_makes_no_sense(owner_client: TestClient) -> None:
    c = owner_client
    y = utcnow().year
    assert c.put(f"/api/finance/months/{y + 1}-12", json=_spent("1")).status_code == 422
    assert c.put(f"/api/finance/months/{_back(30)}", json=_spent("1")).status_code == 422
    assert c.put(f"/api/finance/months/{y}-13", json=_spent("1")).status_code == 422
    assert c.put(f"/api/finance/months/{_back(1)}", json=_spent("-5")).status_code == 422
    assert c.put(f"/api/finance/months/{_back(1)}", json=_spent("1.200")).status_code == 422
    d = c.put(f"/api/finance/months/{_back(0)}", json=_spent("10")).json()
    assert d["months"][0]["running"] and not d["months"][0]["complete"]  # half a month is not compared


def test_months_are_encrypted_exported_and_need_a_sign_in(owner_client: TestClient, db: Session, client: TestClient) -> None:
    owner_client.put(f"/api/finance/months/{_back(1)}", json=_spent("777.77"))
    raw = str(db.execute(text("SELECT data FROM monthly_actuals")).scalar_one())
    assert "777.77" not in raw and "expenses" not in raw
    row = db.scalars(select(MonthlyActual)).one()
    from app.models import User

    out = privacy.records(db, db.get(User, row.user_id))
    assert out["monthly_actuals"][0]["data"]["expenses"][0]["amount"] == "777.77"
    client.cookies.clear()
    assert client.get("/api/finance/months").status_code == 401


def test_the_plan_of_a_month_is_the_profile_of_that_month(db: Session) -> None:
    u = _user(db)
    _profile(db, u, approved_at=datetime(2026, 1, 1, tzinfo=UTC))
    assert actuals._plan(actuals._profile_of(db, u, "2026-02")) == {"income": D("2000"), "expenses": [{"label": "Living", "category": "other", "amount": D("1000")}], "total": D("1000")}
    v = db.scalars(select(FinancialProfileVersion)).one()
    assert v.decided_at is not None and actuals._profile_of(db, u, "2025-11") is not None  # before the first: the first


# ---------------------------------------------------------------- the assistant


@pytest.mark.parametrize(("q", "intent"), [
    ("πόσα ξόδεψα τον τελευταίο μήνα;", "spending"), ("τα πραγματικά έξοδά μου", "spending"), ("δείξε μου τα έξοδα του μήνα", "spending"),
    ("πόσα έχω ξοδέψει σε claude αυτόν τον μήνα", "cost"), ("τι έξοδα έχει μια αγορά 50 ευρώ", "fees"),
    ("τι πιθανότητες έχει το ETH να πιάσει τον στόχο", "forecast"), ("έχει χακαριστεί το SOL;", "risk"),
])  # fmt: skip
def test_new_questions(q: str, intent: str) -> None:
    assert agent_nlu.understand(q, [], COINS).intents[0] == intent


def test_the_household_never_reaches_the_ai() -> None:
    assert "spending" in agent_nlu.PRIVATE_INTENTS

