# ruff: noqa: E501
"""Notifications on the phone: the standard's own example, who gets them, and when they stop."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import User, UserSession
from app.services import channels, notifications, push

APPLE = "https://web.push.apple.com/QOsyE2abc"
GOOGLE = "https://fcm.googleapis.com/fcm/send/abc:def"


class Phone:
    """What a browser keeps: it can open the messages made for it."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"

    def body(self, endpoint: str) -> dict[str, str]:
        return {"endpoint": endpoint, "p256dh": push.b64(push._point(self.key.public_key())), "auth": push.b64(self.auth)}

    def open(self, blob: bytes) -> dict[str, Any]:
        salt, theirs = blob[:16], blob[21:86]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
        secret = push._hkdf(self.auth, shared, b"WebPush: info\x00" + push._point(self.key.public_key()) + theirs, 32)
        key = push._hkdf(salt, secret, b"Content-Encoding: aes128gcm\x00", 16)
        nonce = push._hkdf(salt, secret, b"Content-Encoding: nonce\x00", 12)
        return json.loads(AESGCM(key).decrypt(nonce, blob[86:], None).removesuffix(b"\x02"))


class Carrier:
    def __init__(self) -> None:
        self.status: dict[str, int] = {}
        self.seen: list[httpx.Request] = []

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.seen.append(r)
        return httpx.Response(self.status.get(r.url.host, 201))


@pytest.fixture
def carrier(monkeypatch: pytest.MonkeyPatch) -> Carrier:
    c = Carrier()
    real = push.PushChannel.__init__

    def init(self: push.PushChannel, db: Session, client: httpx.Client | None = None) -> None:
        real(self, db, httpx.Client(transport=httpx.MockTransport(c)))

    monkeypatch.setattr(push.PushChannel, "__init__", init)
    return c


def test_the_example_of_the_standard() -> None:
    """RFC 8291, appendix A."""
    once = push._private("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")
    out = push.encrypt(
        b"When I grow up, I want to be a watermelon",
        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "BTBZMqHH6r4Tts7J_aSIgg",
        once=once, salt=push.unb64("DGv6ra1nlYgDCS1FRnbzlw"),
    )  # fmt: skip
    assert push.b64(out) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
        "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
    )


def test_on_send_and_off(owner_client: TestClient, db: Session, carrier: Carrier) -> None:
    c, phone = owner_client, Phone()
    key = c.get("/api/push").json()["key"]
    assert c.get("/api/notifications/settings").json()["channels"]["push"] is False
    s = c.post("/api/push/devices", json=phone.body(APPLE)).json()
    assert s["key"] == key and len(s["devices"]) == 1 and s["devices"][0]["this"] is True
    assert "apple" not in json.dumps(s) and "private" not in json.dumps(s)
    st = c.get("/api/notifications/settings").json()
    assert st["channels"]["push"] is True and st["channel_state"]["push"] == {"configured": True, "devices": 1}

    user = db.query(User).one()
    notifications.set_prefs(db, user, {"quiet": {"enabled": False}})
    n = notifications.notify(db, user, "watchlist", "k", "SOL: έφτασε στο όριό σου", "Δες το στην εφαρμογή.", link="/watchlist")
    assert n is not None and n.deliveries["push"] == "sent"
    r = carrier.seen[0]
    m = phone.open(r.content)
    assert m == {"title": "SOL: έφτασε στο όριό σου", "body": "Δες το στην εφαρμογή.", "link": "/watchlist", "unread": 1}
    assert b"SOL" not in r.content and r.headers["content-encoding"] == "aes128gcm"

    token = r.headers["authorization"].removeprefix("vapid t=").split(", k=")
    head, claims, sig = token[0].split(".")
    raw = push.unb64(sig)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.unb64(key)).verify(
        encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:])), f"{head}.{claims}".encode(), ec.ECDSA(SHA256()))
    said = json.loads(push.unb64(claims))
    assert token[1] == key and said["aud"] == "https://web.push.apple.com" and "owner@example.com" in said["sub"]

    assert c.post("/api/notifications/channels/push/test").status_code == 200
    s = c.delete(f"/api/push/devices/{s['devices'][0]['id']}").json()
    assert s["devices"] == [] and c.get("/api/notifications/settings").json()["channels"]["push"] is False
    assert c.post("/api/notifications/channels/push/test").status_code == 502


def test_a_renewal_changes_nothing_the_owner_chose(owner_client: TestClient) -> None:
    c, phone = owner_client, Phone()
    c.post("/api/push/devices", json=phone.body(APPLE))
    c.put("/api/notifications/settings", json={"channels": {"push": False}})
    assert len(c.post("/api/push/devices", json={**phone.body(APPLE), "renew": True}).json()["devices"]) == 1
    assert c.get("/api/notifications/settings").json()["channels"]["push"] is False


def test_signed_out_means_silent(owner_client: TestClient, db: Session, carrier: Carrier) -> None:
    c, body = owner_client, Phone().body(APPLE)
    c.post("/api/push/devices", json=body)
    row = db.query(UserSession).filter(UserSession.revoked_at.is_(None)).order_by(UserSession.id.desc()).first()
    assert len(push.devices(db)) == 1 and row is not None
    row.revoked_at = utcnow()
    db.commit()
    assert push.devices(db) == [] and channels.default_factory(db, "push") is None
    # Signed in again on the same device: it goes on without asking.
    row.revoked_at = None
    db.commit()
    assert len(c.post("/api/push/devices", json={**body, "renew": True}).json()["devices"]) == 1


def test_a_removed_device_stays_removed(owner_client: TestClient) -> None:
    """The phone still holds its subscription and says so the next time it opens."""
    c, body = owner_client, Phone().body(APPLE)
    d = c.post("/api/push/devices", json=body).json()["devices"][0]
    c.delete(f"/api/push/devices/{d['id']}")
    assert c.post("/api/push/devices", json={**body, "renew": True}).status_code == 404
    assert c.get("/api/push").json()["devices"] == []


def test_a_device_that_is_gone_is_forgotten(owner_client: TestClient, db: Session, carrier: Carrier) -> None:
    c = owner_client
    c.post("/api/push/devices", json=Phone().body(APPLE))
    c.post("/api/push/devices", json=Phone().body(GOOGLE))
    carrier.status = {"web.push.apple.com": 410}
    assert c.post("/api/notifications/channels/push/test").status_code == 200  # the other one got it
    db.rollback()  # only what was really saved
    assert [d["endpoint"] for d in push.devices(db)] == [GOOGLE]
    carrier.status = {"fcm.googleapis.com": 500}
    assert c.post("/api/notifications/channels/push/test").status_code == 502
    db.expire_all()
    assert len(push.devices(db)) == 1  # a busy carrier is no reason to forget it
    carrier.status = {"fcm.googleapis.com": 410}
    r = c.post("/api/notifications/channels/push/test")
    assert r.status_code == 502 and "Καμία συσκευή" in r.json()["detail"]
    db.rollback()
    assert push.devices(db) == []


@pytest.mark.parametrize("endpoint", [
    "http://web.push.apple.com/abcdefgh", "https://127.0.0.1/abcdefghijk", "https://evil.example/web.push.apple.com",
    "https://web.push.apple.com.evil.example/x", "https://web.push.apple.com:8443/abc", "https://a@web.push.apple.com/abc",
    "https://evilpush.apple.com/abcdefghij",
])  # fmt: skip
def test_only_the_carriers_are_called(owner_client: TestClient, endpoint: str) -> None:
    assert owner_client.post("/api/push/devices", json=Phone().body(endpoint)).status_code == 422


def test_bad_keys_and_strangers(owner_client: TestClient, client: TestClient) -> None:
    body = Phone().body(APPLE)
    assert owner_client.post("/api/push/devices", json={**body, "p256dh": "A" * 87}).status_code == 422
    assert owner_client.post("/api/push/devices", json={**body, "auth": "A" * 20}).status_code == 422
    owner_client.post("/api/auth/logout")
    assert client.get("/api/push").status_code == 401
