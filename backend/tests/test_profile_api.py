PROFILE = {
    "income": [{"label": "Salary", "kind": "salary", "monthly_amount": "800"}],
    "expenses": [{"label": "Living", "category": "other", "monthly_amount": "300"}],
    "emergency_savings": "400",
    "objectives": {"protection_profile": "conservative"},
}


def test_draft_does_not_take_effect_until_approved(owner_client):
    assert owner_client.get("/api/finance/summary").json() is None
    r = owner_client.put("/api/finance/profile/draft", json=PROFILE)
    assert r.status_code == 200 and r.json()["version"] == 1
    assert owner_client.get("/api/finance/summary").json() is None  # not approved yet

    prof = owner_client.get("/api/finance/profile").json()
    assert prof["active"] is None
    assert prof["draft"]["preview_summary"]["phase"] == "build_reserve"
    assert any(c["field"] == "income[0].monthly_amount" for c in prof["draft"]["changes"])

    assert owner_client.post("/api/finance/profile/approve", json={"version": 1}).status_code == 200
    s = owner_client.get("/api/finance/summary").json()
    assert s["disposable_income"] == "500.00"
    assert s["reserve_contribution_monthly"] == "250.00"


def test_second_version_supersedes_and_diff(owner_client):
    owner_client.put("/api/finance/profile/draft", json=PROFILE)
    owner_client.post("/api/finance/profile/approve", json={"version": 1})
    owner_client.put("/api/finance/profile/draft", json={**PROFILE, "emergency_savings": "900"})
    changes = owner_client.get("/api/finance/profile").json()["draft"]["changes"]
    assert changes == [{"field": "emergency_savings", "before": "400", "after": "900"}]
    owner_client.post("/api/finance/profile/approve", json={"version": 2})
    hist = owner_client.get("/api/finance/profile/history").json()
    assert [(h["version"], h["status"]) for h in hist] == [(2, "active"), (1, "superseded")]
    assert owner_client.get("/api/finance/summary").json()["crypto_monthly_cap"] == "150.00"


def test_reject_draft(owner_client):
    owner_client.put("/api/finance/profile/draft", json=PROFILE)
    assert owner_client.post("/api/finance/profile/reject", json={"version": 1}).status_code == 200
    assert owner_client.get("/api/finance/profile").json()["draft"] is None
    assert owner_client.post("/api/finance/profile/approve", json={"version": 1}).status_code == 409


def test_validation_rejects_negative_and_unknown_fields(owner_client):
    bad = {**PROFILE, "emergency_savings": "-5"}
    assert owner_client.put("/api/finance/profile/draft", json=bad).status_code == 422
    assert owner_client.put("/api/finance/profile/draft",
                            json={**PROFILE, "seed_phrase": "x"}).status_code == 422


def test_export_and_delete(owner_client):
    owner_client.put("/api/finance/profile/draft", json=PROFILE)
    owner_client.post("/api/finance/profile/approve", json={"version": 1})
    r = owner_client.get("/api/privacy/export")
    assert r.status_code == 200
    assert r.json()["financial_profile_versions"][0]["data"]["emergency_savings"] == "400"
    bad = owner_client.post("/api/privacy/delete-financial-data",
                            json={"password": "wrong", "confirm": "DELETE"})
    assert bad.status_code == 400
    from tests.conftest import OWNER

    ok = owner_client.post("/api/privacy/delete-financial-data",
                           json={"password": OWNER["password"], "confirm": "DELETE"})
    assert ok.json() == {"deleted_versions": 1}
    assert owner_client.get("/api/finance/summary").json() is None


def test_position_size_endpoint(owner_client):
    r = owner_client.post("/api/finance/position-size", json={
        "max_loss_eur": "4", "entry": "100", "stop": "95", "round_trip_fee_pct": "0.2"})
    assert r.json() == {"position_size_eur": "76.92"}
