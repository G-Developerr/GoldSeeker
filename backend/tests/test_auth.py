from datetime import timedelta

import pyotp
from sqlalchemy import select, text

from app.models.user import UserSession
from tests.conftest import OWNER


def test_setup_only_once(client):
    assert client.get("/api/auth/status").json() == {"setup_required": True}
    assert client.post("/api/auth/setup", json=OWNER).status_code == 200
    assert client.get("/api/auth/status").json() == {"setup_required": False}
    r = client.post("/api/auth/setup", json={"username": "evil", "password": "Another-Pass-123"})
    assert r.status_code == 409


def test_weak_password_rejected(client):
    r = client.post("/api/auth/setup", json={"username": "owner", "password": "short"})
    assert r.status_code == 422
    r = client.post("/api/auth/setup", json={"username": "owner", "password": "alllowercaseletters"})
    assert r.status_code == 422


def test_session_cookie_flags_and_me(client):
    r = client.post("/api/auth/setup", json=OWNER)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/auth/me").json()["username"] == "owner"


def test_token_stored_hashed(owner_client, db):
    token = owner_client.cookies.get("gs_session")
    stored = db.execute(text("SELECT token_hash FROM user_sessions")).scalars().all()
    assert token not in stored and all(len(h) == 64 for h in stored)


def test_protected_routes_require_auth(client):
    for path in [
        "/api/auth/me",
        "/api/finance/profile",
        "/api/finance/summary",
        "/api/venues",
        "/api/spend/overview",
        "/api/audit",
    ]:
        assert client.get(path).status_code == 401, path


def test_logout_revokes(owner_client):
    assert owner_client.post("/api/auth/logout").status_code == 200
    assert owner_client.get("/api/auth/me").status_code == 401


def test_csrf_header_required(owner_client):
    r = owner_client.post("/api/auth/logout", headers={"X-GoldSeeker-CSRF": ""})
    assert r.status_code == 403


def test_lockout_after_failures(owner_client):
    owner_client.post("/api/auth/logout")
    owner_client.cookies.clear()
    for _ in range(5):
        r = owner_client.post("/api/auth/login", json={**OWNER, "password": "Wrong-Pass-1234"})
        assert r.status_code == 401
    r = owner_client.post("/api/auth/login", json=OWNER)
    assert r.status_code == 423


def test_unknown_user_generic_error(client):
    r = client.post("/api/auth/login", json={"username": "nobody", "password": "x"})
    assert r.status_code == 401
    assert r.json()["detail"] == "Λάθος όνομα χρήστη ή κωδικός"


def test_rate_limit(client):
    codes = [
        client.post("/api/auth/login", json={"username": "a", "password": "b"}).status_code for _ in range(12)
    ]
    assert 429 in codes


def test_totp_flow(owner_client):
    r = owner_client.post("/api/auth/totp/begin")
    assert r.status_code == 200 and "<svg" in r.json()["qr_svg"]
    secret = pyotp.parse_uri(r.json()["otpauth_uri"]).secret
    assert owner_client.post("/api/auth/totp/confirm", json={"code": "000000"}).status_code == 400
    code = pyotp.TOTP(secret).now()
    assert owner_client.post("/api/auth/totp/confirm", json={"code": code}).status_code == 200
    owner_client.post("/api/auth/logout")
    owner_client.cookies.clear()
    r = owner_client.post("/api/auth/login", json=OWNER)
    assert r.status_code == 401 and r.json()["detail"]["code"] == "totp_required"
    r = owner_client.post("/api/auth/login", json={**OWNER, "totp_code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200


def test_totp_secret_encrypted(owner_client, db):
    owner_client.post("/api/auth/totp/begin")
    raw = db.execute(text("SELECT totp_secret FROM users")).scalar_one()
    assert raw.startswith("gs1:")


def test_password_change_revokes_other_sessions(owner_client, client):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as other:
        other.headers.update({"X-GoldSeeker-CSRF": "1"})
        assert other.post("/api/auth/login", json=OWNER).status_code == 200
        r = owner_client.post(
            "/api/auth/password",
            json={"current_password": OWNER["password"], "new_password": "New-Strong-Pass-42"},
        )
        assert r.status_code == 200
        assert other.get("/api/auth/me").status_code == 401
        assert owner_client.get("/api/auth/me").status_code == 200


def test_audit_log_records_and_is_immutable(owner_client, db):
    import pytest

    from app.models import AuditLog
    from app.models.audit import AuditLogImmutableError

    actions = [a["action"] for a in owner_client.get("/api/audit").json()]
    assert "auth.setup_owner" in actions and "auth.login" in actions
    entry = db.query(AuditLog).first()
    entry.action = "tampered"
    with pytest.raises(AuditLogImmutableError):
        db.commit()


def test_wrong_totp_codes_lock_the_account(owner_client):
    r = owner_client.post("/api/auth/totp/begin")
    secret = pyotp.parse_uri(r.json()["otpauth_uri"]).secret
    owner_client.post("/api/auth/totp/confirm", json={"code": pyotp.TOTP(secret).now()})
    owner_client.post("/api/auth/logout")
    owner_client.cookies.clear()
    valid = pyotp.TOTP(secret).now()
    wrong = "000000" if valid != "000000" else "111111"
    for _ in range(5):
        assert owner_client.post("/api/auth/login", json={**OWNER, "totp_code": wrong}).status_code == 401
    # Locked: even the right password and code are refused for now.
    r = owner_client.post("/api/auth/login", json={**OWNER, "totp_code": pyotp.TOTP(secret).now()})
    assert r.status_code == 423


def _cookie_max_age(set_cookie: str) -> int:
    for part in set_cookie.split(";"):
        key, _, value = part.strip().partition("=")
        if key.lower() == "max-age":
            return int(value)
    raise AssertionError(f"no Max-Age in {set_cookie!r}")


def test_default_session_is_short(owner_client, db):
    owner_client.post("/api/auth/logout")
    owner_client.cookies.clear()
    r = owner_client.post("/api/auth/login", json=OWNER)
    assert r.status_code == 200
    # Without "remember me": a session cookie (gone when the window closes) ...
    assert "max-age" not in r.headers["set-cookie"].lower()
    # ... and the server still ends the session after 12 hours.
    rows = db.execute(select(UserSession).where(UserSession.revoked_at.is_(None))).scalars().all()
    ttl = max(s.expires_at - s.created_at for s in rows)
    assert timedelta(hours=11, minutes=59) < ttl <= timedelta(hours=12, minutes=1)


def test_remember_me_keeps_session_30_days(owner_client, db):
    owner_client.post("/api/auth/logout")
    owner_client.cookies.clear()
    r = owner_client.post("/api/auth/login", json={**OWNER, "remember": True})
    assert r.status_code == 200
    assert _cookie_max_age(r.headers["set-cookie"]) == 30 * 24 * 3600
    rows = db.execute(select(UserSession).where(UserSession.revoked_at.is_(None))).scalars().all()
    assert len(rows) == 1
    assert 29 <= (rows[0].expires_at - rows[0].created_at).days <= 30
    assert owner_client.get("/api/auth/me").status_code == 200


def test_setup_can_remember(client):
    r = client.post("/api/auth/setup", json={**OWNER, "remember": True})
    assert r.status_code == 200
    assert _cookie_max_age(r.headers["set-cookie"]) == 30 * 24 * 3600
