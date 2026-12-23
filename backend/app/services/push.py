# ruff: noqa: E501  (Greek messages)
"""Notifications on the lock screen of a phone or tablet (Web Push). Free, no account, no third library.

The device's own maker carries the message (Apple, Google, Mozilla or Microsoft). It arrives there encrypted for that
one device (RFC 8291), so the carrier sees that something was sent, not what. Off until the owner turns it on, on the
device itself. A device that is signed out gets nothing more.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import Notification, UserSession
from app.services import channels

log = logging.getLogger("goldseeker.push")

KEY = "notify_push"
MAX_DEVICES = 10
TTL = 24 * 3600
# Only the carriers themselves: the address comes from a browser and the server would call anything written there.
CARRIERS = re.compile(r"^(?:fcm\.googleapis\.com|(?:[a-z0-9-]+\.)?push\.apple\.com|[a-z0-9.-]+\.push\.services\.mozilla\.com|[a-z0-9.-]+\.notify\.windows\.com)$")
CONTACT = "mailto:owner@example.com"  # the standard asks for one; the owner's real address stays here


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _private(text: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(unb64(text)), ec.SECP256R1())


def _hkdf(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def encrypt(message: bytes, p256dh: str, auth: str, *, once: ec.EllipticCurvePrivateKey | None = None, salt: bytes | None = None) -> bytes:
    """RFC 8291, one record. Only the device that made the subscription can open it."""
    once, salt = once or ec.generate_private_key(ec.SECP256R1()), salt or os.urandom(16)
    theirs = unb64(p256dh)
    shared = once.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    ours = _point(once.public_key())
    secret = _hkdf(unb64(auth), shared, b"WebPush: info\x00" + theirs + ours, 32)
    key = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, secret, b"Content-Encoding: nonce\x00", 12)
    return salt + (4096).to_bytes(4) + bytes([len(ours)]) + ours + AESGCM(key).encrypt(nonce, message + b"\x02", None)


def _signature(private: str, endpoint: str, now: float) -> str:
    """RFC 8292: proves to the carrier that the same server speaks that the device subscribed to."""
    u, key = urlsplit(endpoint), _private(private)
    head = b64(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    claims = b64(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(now) + 12 * 3600, "sub": CONTACT}).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={head}.{claims}.{b64(r.to_bytes(32) + s.to_bytes(32))}, k={b64(_point(key.public_key()))}"


# ---------------------------------------------------------------- devices

def _state(db: Session) -> dict[str, Any]:
    d = channels._load(db, KEY) or {}
    if not isinstance(d.get("private"), str):
        n = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
        d = {"private": b64(n.to_bytes(32)), "devices": []}
    return d


def _live(db: Session, d: dict[str, Any]) -> list[dict[str, Any]]:
    """Without the devices whose sign-in was closed or ran out: a lost phone must go quiet too."""
    ids = [x["session"] for x in d["devices"]]
    open_ = set(db.scalars(select(UserSession.id).where(
        UserSession.id.in_(ids), UserSession.revoked_at.is_(None), UserSession.expires_at > utcnow())).all())
    return [x for x in d["devices"] if x["session"] in open_]


def _ran_out(db: Session, d: dict[str, Any]) -> list[dict[str, Any]]:
    """Devices whose sign-in ended by itself and that have not been told so yet."""
    ids = [x["session"] for x in d["devices"] if not x.get("told")]
    over = set(db.scalars(select(UserSession.id).where(
        UserSession.id.in_(ids), UserSession.revoked_at.is_(None), UserSession.expires_at <= utcnow())).all())
    return [x for x in d["devices"] if x["session"] in over]


def sign_out_all(db: Session) -> None:
    """After a restore no old sign-in exists, and the numbers of the old ones are given out again."""
    d = channels._load(db, KEY)
    if d and d.get("devices"):
        channels._save(db, KEY, {**d, "devices": [{**x, "session": None} for x in d["devices"]]})


def devices(db: Session) -> list[dict[str, Any]]:
    d = channels._load(db, KEY)
    return _live(db, d) if d else []


def public_key(db: Session) -> str:
    """Made on the first request and kept: every device is tied to it."""
    d = _state(db)
    if channels._load(db, KEY) is None:
        channels._save(db, KEY, d)
        db.commit()
    return b64(_point(_private(d["private"]).public_key()))


def known(db: Session, endpoint: str) -> bool:
    """Also when it is signed out for now: after the next sign-in it goes on as before."""
    return any(x["endpoint"] == endpoint for x in _state(db)["devices"])


def add(db: Session, session: UserSession, endpoint: str, p256dh: str, auth: str) -> None:
    """The same device again only renews what is known about it."""
    u = urlsplit(endpoint)
    try:
        good = u.scheme == "https" and u.port is None and "@" not in u.netloc and bool(CARRIERS.match(u.hostname or ""))
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(p256dh))
        good = good and len(unb64(auth)) == 16
    except ValueError:
        good = False
    if not good:
        raise channels.ChannelError("Αυτή η συσκευή έδωσε στοιχεία ειδοποιήσεων που δεν αναγνωρίζω")
    d = _state(db)
    have = _live(db, d)
    old = next((x for x in d["devices"] if x["endpoint"] == endpoint), None)
    if sum(x["endpoint"] != endpoint for x in have) >= MAX_DEVICES:
        raise channels.ChannelError(f"Έως {MAX_DEVICES} συσκευές. Αφαίρεσε πρώτα κάποια που δεν χρησιμοποιείς.")
    row = {
        "id": old["id"] if old else b64(os.urandom(9)), "endpoint": endpoint, "p256dh": p256dh, "auth": auth, "session": session.id,
        "agent": session.user_agent, "added_at": old["added_at"] if old else utcnow().isoformat(),
    }  # fmt: skip
    others = [x for x in d["devices"] if x["endpoint"] != endpoint]
    closed = [x for x in others if x not in have][-MAX_DEVICES:]
    channels._save(db, KEY, {**d, "devices": closed + [x for x in others if x in have] + [row]})


def remove(db: Session, device_id: str) -> bool:
    d = _state(db)
    left = [x for x in d["devices"] if x["id"] != device_id]
    if len(left) == len(d["devices"]):
        return False
    channels._save(db, KEY, {**d, "devices": left})
    return True


# ---------------------------------------------------------------- sending

def _post(client: httpx.Client, private: str, x: dict[str, Any], message: bytes) -> int:
    return client.post(x["endpoint"], content=encrypt(message, x["p256dh"], x["auth"]), headers={
        "TTL": str(TTL), "Urgency": "high", "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
        "Authorization": _signature(private, x["endpoint"], time.time()),
    }).status_code  # fmt: skip


def last_words(db: Session, client: httpx.Client | None = None) -> int:
    """A sign-in lasts 30 days. The device then gets no more notifications, and is told once why:
    silence would look like "nothing happened". After the next sign-in there it goes on as before."""
    d = channels._load(db, KEY)
    over = _ran_out(db, d) if d and d.get("devices") else []
    if not d or not over:
        return 0
    message = json.dumps({
        "title": "Οι ειδοποιήσεις σταμάτησαν σε αυτή τη συσκευή",
        "body": "Η σύνδεσή της στο GoldSeeker έληξε. Άνοιξε την εφαρμογή και συνδέσου ξανά για να συνεχίσουν.",
        "link": "/notifications", "unread": 0,
    }, ensure_ascii=False).encode()  # fmt: skip
    own = client or httpx.Client(timeout=channels.TIMEOUT, follow_redirects=False)
    told = set()
    try:
        for x in over:
            try:
                _post(own, d["private"], x, message)
            except httpx.HTTPError:
                continue  # no internet now: at the next look
            told.add(x["id"])
    finally:
        if client is None:
            own.close()
    if told:
        channels._save(db, KEY, {**d, "devices": [{**x, "told": True} if x["id"] in told else x for x in d["devices"]]})
        db.commit()
    return len(told)


class PushChannel:
    def __init__(self, db: Session, client: httpx.Client | None = None) -> None:
        self.db, self.client = db, client
        self.link: str | None = None  # the page that opens with a tap

    def send(self, subject: str, text: str) -> None:
        d = _state(self.db)
        have = _live(self.db, d)
        unread = self.db.scalar(select(func.count()).select_from(Notification).where(Notification.read_at.is_(None))) or 0
        message = json.dumps({"title": subject[:120], "body": text[:400], "link": self.link or "/notifications", "unread": unread}, ensure_ascii=False).encode()
        client = self.client or httpx.Client(timeout=channels.TIMEOUT, follow_redirects=False)
        gone, errors, arrived = [], [], 0
        try:
            for x in have:
                try:
                    code = _post(client, d["private"], x, message)
                except httpx.HTTPError as e:
                    errors.append(type(e).__name__)
                    continue
                if code in (404, 410):
                    gone.append(x["id"])  # the app was deleted there, or notifications were turned off
                elif code >= 300:
                    errors.append(str(code))
                else:
                    arrived += 1
        finally:
            if self.client is None:
                client.close()
        if gone:
            channels._save(self.db, KEY, {**d, "devices": [x for x in d["devices"] if x["id"] not in gone]})
        if errors:
            log.warning("Push did not reach %d of %d devices (%s)", len(errors), len(have), ", ".join(errors))
        if arrived:
            return
        if errors:
            raise channels.ChannelError(f"Η υπηρεσία ειδοποιήσεων του κινητού δεν το δέχτηκε ({errors[0]})")
        raise channels.ChannelError("Καμία συσκευή δεν δέχεται ειδοποιήσεις πια. Άνοιξέ τες ξανά από το κινητό.")
