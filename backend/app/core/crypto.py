"""Field-level encryption at rest (AES-256-GCM).

Ciphertext format: ``gs1:<key_id>:<base64(nonce || ciphertext+tag)>``.
The key id is the first 8 hex chars of SHA-256(key), so rotated keys can still
decrypt older rows. Tampering is detected by the GCM tag and raises DecryptionError.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "gs1"


class EncryptionConfigError(RuntimeError):
    pass


class DecryptionError(RuntimeError):
    pass


def _key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:8]


def generate_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


@dataclass(frozen=True)
class Cipher:
    keys: tuple[bytes, ...]

    @classmethod
    def from_config(cls, encoded: str) -> Cipher:
        parts = [p.strip() for p in encoded.split(",") if p.strip()]
        if not parts:
            raise EncryptionConfigError(
                "GOLDSEEKER_ENCRYPTION_KEYS is not set. Run scripts/generate_secrets.py"
            )
        keys = []
        for p in parts:
            try:
                raw = base64.urlsafe_b64decode(p)
            except Exception as exc:  # noqa: BLE001
                raise EncryptionConfigError("Encryption key is not valid base64") from exc
            if len(raw) != 32:
                raise EncryptionConfigError("Encryption keys must be 32 bytes (AES-256)")
            keys.append(raw)
        return cls(tuple(keys))

    def encrypt(self, plaintext: str, aad: bytes = b"") -> str:
        key = self.keys[0]
        nonce = os.urandom(12)
        ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), aad or None)
        blob = base64.urlsafe_b64encode(nonce + ct).decode()
        return f"{PREFIX}:{_key_id(key)}:{blob}"

    def decrypt(self, token: str, aad: bytes = b"") -> str:
        try:
            prefix, kid, blob = token.split(":", 2)
        except ValueError as exc:
            raise DecryptionError("Malformed ciphertext") from exc
        if prefix != PREFIX:
            raise DecryptionError("Unknown ciphertext version")
        key = next((k for k in self.keys if _key_id(k) == kid), None)
        if key is None:
            raise DecryptionError("No key available for this ciphertext (rotated out?)")
        raw = base64.urlsafe_b64decode(blob)
        try:
            pt = AESGCM(key).decrypt(raw[:12], raw[12:], aad or None)
        except InvalidTag as exc:
            raise DecryptionError("Ciphertext failed authentication (tampered?)") from exc
        return pt.decode("utf-8")

    def encrypt_json(self, value: Any) -> str:
        return self.encrypt(json.dumps(value, separators=(",", ":"), default=str))

    def decrypt_json(self, token: str) -> Any:
        return json.loads(self.decrypt(token))


_cipher: Cipher | None = None


def get_cipher() -> Cipher:
    global _cipher
    if _cipher is None:
        from app.core.config import get_settings

        _cipher = Cipher.from_config(get_settings().encryption_keys)
    return _cipher


def reset_cipher() -> None:
    """Used by tests after changing settings."""
    global _cipher
    _cipher = None
