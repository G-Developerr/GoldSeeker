from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.core.db import utcnow
from app.models import AuditLog, SpendRequest
from app.services import spend_guard as sg
from app.services import venues as vs


def test_seeded_venues_and_revolut_x_active(owner_client):
    data = owner_client.get("/api/venues").json()
    keys = {v["key"]: v for v in data["venues"]}
    assert data["mode"] == "active_only"
    assert keys["revolut_x"]["is_active"] is True
    for v in keys.values():  # every platform comes with its published fee, where it was read and when
        fee = v["flat_fee_pct"] if v["fee_model"] == "flat" else v["taker_fee_pct"]
        assert fee is not None and v["fees_checked_on"], v["key"]
        assert v["fees_source_url"].startswith("https://")
    r = owner_client.post("/api/venues", json={"key": "other", "name": "Άλλη"}).json()
    assert r["taker_fee_pct"] is None and r["fees_checked_on"] is None  # unknown, never invented


def test_an_older_installation_gets_the_published_fees_and_the_owners_own_stay(db, owner_client):
    vs.seed_venues(db)
    old, mine = vs.get_venue(db, "crypto_com"), vs.get_venue(db, "kraken")
    old.name = "Crypto.com"
    old.notes = "Άγνωστες χρεώσεις μέχρι να τις περάσεις από τον πίνακα χρεώσεων του λογαριασμού σου."
    old.maker_fee_pct = old.taker_fee_pct = old.fees_source_url = None
    vs.update_venue(db, "kraken", {"taker_fee_pct": D("0.3"), "notes": "δική μου"}, 1)
    assert vs.seed_venues(db) == 0
    assert (old.name, old.maker_fee_pct, old.taker_fee_pct) == ("Crypto.com Exchange", D("0.25"), D("0.50"))
    assert "Άγνωστες" not in old.notes
    assert mine.taker_fee_pct == D("0.3") and mine.notes == "δική μου"


def test_switch_active_venue(owner_client):
    owner_client.patch("/api/venues/binance", json={"maker_fee_pct": "0.1", "taker_fee_pct": "0.075"})
    assert owner_client.post("/api/venues/binance/activate").status_code == 200
    venues = {v["key"]: v for v in owner_client.get("/api/venues").json()["venues"]}
    assert venues["binance"]["is_active"] and not venues["revolut_x"]["is_active"]
    assert venues["binance"]["fees_verified_at"] is not None
    # cannot disable the active one
    r = owner_client.post("/api/venues/binance/enabled", json={"enabled": False})
    assert r.status_code == 400


def test_fee_compare_cheapest_first_and_unknown_last(owner_client):
    owner_client.post("/api/venues", json={"key": "other", "name": "Άλλη"})
    rows = owner_client.get("/api/venues/fees/compare?amount=60").json()
    order = ["revolut_x", "binance", "crypto_com", "kraken", "crypto_com_app", "revolut_app", "other"]
    assert [r["venue_key"] for r in rows] == order  # also those that are not enabled
    rows = [r for r in rows if r["venue_key"] in ("revolut_x", "revolut_app", "other")]
    assert rows[0]["round_trip_eur"] == "0.00"  # limit order, 0% maker
    assert rows[1]["round_trip_eur"] == "2.98"  # 1.49% x 60 = 0.894, but the least for 50 to 150 € is 1.49
    assert rows[2]["known"] is False and rows[2]["reason"] == "fees_unknown"


def test_min_fee_applies(db, owner_client):
    vs.seed_venues(db)
    v = vs.get_venue(db, "revolut_app")
    paid = [vs.estimate_round_trip(v, D(a)).buy_fee_eur for a in ("20", "50", "150", "199", "200", "1000")]
    assert paid == [D(x) for x in ("0.99", "1.49", "2.24", "2.97", "2.98", "14.90")]
    vs.update_venue(db, "revolut_app", {"min_fee_eur": D("2")}, 1)
    assert vs.estimate_round_trip(v, D("20")).buy_fee_eur == D("2.00")  # the owner's own number wins


def test_venue_update_rejects_unknown_fields(owner_client):
    r = owner_client.patch("/api/venues/kraken", json={"is_active": True})
    assert r.status_code == 422


def test_editing_notes_does_not_mark_fees_verified(owner_client):
    r = owner_client.patch(
        "/api/venues/revolut_x",
        json={
            "notes": "Σημείωση",
            "maker_fee_pct": "0",
            "taker_fee_pct": "0.09",
            "mica_status": "owner_verified",
        },
    )
    assert r.status_code == 200 and r.json()["fees_verified_at"] is None
    r = owner_client.patch("/api/venues/revolut_x", json={"fees_confirmed": True})
    assert r.json()["fees_verified_at"] is not None


def test_unknown_spread_never_ranks_above_a_complete_estimate(db):
    vs.seed_venues(db)
    k = vs.get_venue(db, "kraken")
    k.enabled, k.maker_fee_pct, k.taker_fee_pct, k.spread_estimate_pct = True, D("0.1"), D("0.2"), D("0.05")
    db.commit()
    rows = vs.compare_fees(db, D("100"))
    assert [r.venue_key for r in rows][:2] == ["kraken", "revolut_x"]
    assert rows[1].reason == "spread_not_included"


def test_round_trip_pct_rounds_up(db):
    vs.seed_venues(db)
    v = vs.get_venue(db, "crypto_com_app")
    v.flat_fee_pct = D("1.49")  # 61 € -> 0.91 per side; 1.82/61 = 2.98360...%
    assert vs.estimate_round_trip(v, D("61")).round_trip_pct == D("2.9837")  # half-even: 2.9836


# ---------------- Rule #1 ----------------


def test_paid_providers_locked_by_default(owner_client):
    ov = owner_client.get("/api/spend/overview").json()
    paid = [p for p in ov["providers"] if p["paid"]]
    assert paid and all(p["locked"] for p in paid)
    assert D(ov["total_spent_this_month_eur"]) == 0


def test_spend_without_budget_is_blocked(db):
    with pytest.raises(sg.SpendNotApproved):
        sg.authorize_spend(db, "anthropic", D("0.01"))


def test_budget_caps_spending(db, owner_client):
    owner_client.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_cap_eur": "5"})
    sg.authorize_spend(db, "anthropic", D("4"))
    sg.record_spend(db, "anthropic", D("4"), "research cycle")
    with pytest.raises(sg.SpendNotApproved):
        sg.authorize_spend(db, "anthropic", D("1.01"))
    sg.authorize_spend(db, "anthropic", D("1"))


def test_overrun_recorded_and_blocks_further(db):
    sg.record_spend(db, "anthropic", D("0.50"), "unexpected")  # no budget at all
    assert sg.spent_this_month(db, "anthropic") == D("0.50")
    actions = [a.action for a in db.query(AuditLog)]
    assert "spend.overrun" in actions


def test_revoke_budget_blocks(db, owner_client):
    owner_client.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_cap_eur": "5"})
    owner_client.delete("/api/spend/budgets/anthropic")
    with pytest.raises(sg.SpendNotApproved):
        sg.authorize_spend(db, "anthropic", D("0.01"))


def test_request_approval_flow(db, owner_client):
    req = sg.create_request(db, "glassnode", D("10"), "Exchange flow data")
    ov = owner_client.get("/api/spend/overview").json()
    assert ov["pending_requests"][0]["id"] == req.id
    r = owner_client.post(f"/api/spend/requests/{req.id}/decision", json={"approve": True})
    assert r.json()["status"] == "approved"
    sg.authorize_spend(db, "glassnode", D("9.99"))


def test_unanswered_request_expires_as_rejection(db):
    req = sg.create_request(db, "nansen", D("50"), "Smart money")
    db.get(SpendRequest, req.id).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert sg.expire_stale_requests(db) == 1
    with pytest.raises(sg.SpendNotApproved):
        sg.authorize_spend(db, "nansen", D("1"))
    with pytest.raises(sg.SpendError):
        sg.decide_request(db, req.id, True, user_id=1)


def test_unknown_provider_rejected(owner_client):
    r = owner_client.post("/api/spend/budgets", json={"provider_key": "nope", "monthly_cap_eur": "5"})
    assert r.status_code == 400


def test_in_flight_paid_calls_cannot_jointly_exceed_the_cap(db, owner_client):
    sg.set_budget(db, "anthropic", D("5"), user_id=1)
    with sg.guarded_spend(db, "anthropic", D("4")) as held:
        # A second concurrent call would fit the cap on its own, but not together.
        with pytest.raises(sg.SpendNotApproved):
            with sg.guarded_spend(db, "anthropic", D("4")):
                pass
        sg.record_spend(db, "anthropic", D("4"), "first call", held)
    assert sg.remaining(db, "anthropic") == D("1")
    with sg.guarded_spend(db, "anthropic", D("1")):
        pass  # reservation released after the first call
