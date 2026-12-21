import pytest
from sqlalchemy import text

from app.core.crypto import Cipher, DecryptionError, EncryptionConfigError, generate_key
from app.models import FinancialProfileVersion, User


def test_roundtrip_and_nonce_uniqueness():
    c = Cipher.from_config(generate_key())
    a, b = c.encrypt("salary=2000"), c.encrypt("salary=2000")
    assert a != b
    assert c.decrypt(a) == "salary=2000"


def test_tamper_detected():
    c = Cipher.from_config(generate_key())
    token = c.encrypt("secret")
    prefix, kid, blob = token.split(":", 2)
    flipped = blob[:-4] + ("AAAA" if blob[-4:] != "AAAA" else "BBBB")
    with pytest.raises(DecryptionError):
        c.decrypt(f"{prefix}:{kid}:{flipped}")


def test_key_rotation_old_key_still_decrypts():
    old, new = generate_key(), generate_key()
    token = Cipher.from_config(old).encrypt("x")
    rotated = Cipher.from_config(f"{new},{old}")
    assert rotated.decrypt(token) == "x"
    assert rotated.encrypt("y").split(":")[1] != token.split(":")[1]


def test_missing_or_bad_key_fails():
    with pytest.raises(EncryptionConfigError):
        Cipher.from_config("")
    with pytest.raises(EncryptionConfigError):
        Cipher.from_config("c2hvcnQ=")


def test_profile_is_encrypted_at_rest(db):
    u = User(username="u", password_hash="x")
    db.add(u)
    db.flush()
    db.add(FinancialProfileVersion(user_id=u.id, version=1, data={"income": "2000-secret"}))
    db.commit()
    raw = db.execute(text("SELECT data FROM financial_profile_versions")).scalar_one()
    assert "2000-secret" not in raw
    assert raw.startswith("gs1:")
    assert db.query(FinancialProfileVersion).one().data == {"income": "2000-secret"}
