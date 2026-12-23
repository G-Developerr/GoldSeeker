PROFILE = {
    "income": [{"label": "Salary", "kind": "salary", "monthly_amount": "2000"}],
    "expenses": [{"label": "Living", "category": "other", "monthly_amount": "750"}],
    "emergency_savings": "1000",
    "objectives": {"protection_profile": "conservative"},
}


def _approve(client, version):
    draft = client.get("/api/finance/profile").json()["draft"]
    payload = {"version": version, "content_hash": draft["content_hash"] if draft else "0" * 64}
    return client.post("/api/finance/profile/approve", json=payload)


def test_draft_does_not_take_effect_until_approved(owner_client):
    assert owner_client.get("/api/finance/summary").json() is None
    r = owner_client.put("/api/finance/profile/draft", json=PROFILE)
    assert r.status_code == 200 and r.json()["version"] == 1
    assert owner_client.get("/api/finance/summary").json() is None  # not approved yet

    prof = owner_client.get("/api/finance/profile").json()
    assert prof["active"] is None
    assert prof["draft"]["preview_summary"]["phase"] == "build_reserve"
    assert any(c["field"] == "income[0].monthly_amount" for c in prof["draft"]["changes"])

    assert _approve(owner_client, 1).status_code == 200
    s = owner_client.get("/api/finance/summary").json()
    assert s["disposable_income"] == "1250.00"
    assert s["reserve_contribution_monthly"] == "625.00"


def test_second_version_supersedes_and_diff(owner_client):
    owner_client.put("/api/finance/profile/draft", json=PROFILE)
    _approve(owner_client, 1)
    owner_client.put("/api/finance/profile/draft", json={**PROFILE, "emergency_savings": "2250"})
    changes = owner_client.get("/api/finance/profile").json()["draft"]["changes"]
    assert changes == [{"field": "emergency_savings", "before": "1000", "after": "2250"}]
    _approve(owner_client, 2)
    hist = owner_client.get("/api/finance/profile/history").json()
    assert [(h["version"], h["status"]) for h in hist] == [(2, "active"), (1, "superseded")]
    assert owner_client.get("/api/finance/summary").json()["crypto_monthly_cap"] == "375.00"


def test_reject_draft(owner_client):
    owner_client.put("/api/finance/profile/draft", json=PROFILE)
    assert owner_client.post("/api/finance/profile/reject", json={"version": 1}).status_code == 200
    assert owner_client.get("/api/finance/profile").json()["draft"] is None
    assert _approve(owner_client, 1).status_code == 409


def test_validation_rejects_negative_and_unknown_fields(owner_client):
    bad = {**PROFILE, "emergency_savings": "-5"}
    assert owner_client.put("/api/finance/profile/draft", json=bad).status_code == 422
    assert (
        owner_client.put("/api/finance/profile/draft", json={**PROFILE, "seed_phrase": "x"}).status_code
        == 422
    )


def test_export_and_delete(owner_client, monkeypatch, tmp_path):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "desktop_data_dir", str(tmp_path))
    copy = tmp_path / "before-update" / "goldseeker-0011-20260101-000000.db"
    copy.parent.mkdir()
    copy.write_text("the database before an update")
    owner_client.put("/api/finance/profile/draft", json=PROFILE)
    _approve(owner_client, 1)
    r = owner_client.get("/api/privacy/export")
    assert r.status_code == 200
    assert r.json()["financial_profile_versions"][0]["data"]["emergency_savings"] == "1000"
    bad = owner_client.post(
        "/api/privacy/delete-financial-data", json={"password": "wrong", "confirm": "DELETE"}
    )
    assert bad.status_code == 400 and copy.exists()
    from tests.conftest import OWNER

    ok = owner_client.post(
        "/api/privacy/delete-financial-data", json={"password": OWNER["password"], "confirm": "DELETE"}
    )
    assert ok.json() == {"deleted_versions": 1} and not copy.exists()
    assert owner_client.get("/api/finance/summary").json() is None


def test_position_size_endpoint(owner_client):
    r = owner_client.post(
        "/api/finance/position-size",
        json={"max_loss_eur": "4", "entry": "100", "stop": "95", "round_trip_fee_pct": "0.2"},
    )
    assert r.json() == {"position_size_eur": "76.92"}


def test_greek_thousands_input_is_never_read_as_decimals() -> None:
    import pytest
    from pydantic import ValidationError

    from app.schemas.finance import ExpenseItem

    for bad in ("1.200", "12.000", "0.125"):
        with pytest.raises(ValidationError):
            ExpenseItem(label="Ενοίκιο", monthly_amount=bad)
    from decimal import Decimal

    assert ExpenseItem(label="Ενοίκιο", monthly_amount="1200.50").monthly_amount == Decimal("1200.50")
    assert ExpenseItem(label="Ενοίκιο", monthly_amount="1.20").monthly_amount == Decimal("1.20")


def test_approval_covers_exactly_the_reviewed_content(owner_client):
    owner_client.put("/api/finance/profile/draft", json=PROFILE)
    seen = owner_client.get("/api/finance/profile").json()["draft"]["content_hash"]
    # Another tab saves different numbers into the same draft version.
    owner_client.put("/api/finance/profile/draft", json={**PROFILE, "emergency_savings": "5"})
    r = owner_client.post("/api/finance/profile/approve", json={"version": 1, "content_hash": seen})
    assert r.status_code == 409
    assert owner_client.get("/api/finance/summary").json() is None
    assert _approve(owner_client, 1).status_code == 200  # after reviewing the new content
