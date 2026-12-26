"""Owner account, login with lockout, server-side sessions, TOTP 2FA."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import get_settings
from app.core.db import utcnow
from app.models import AppSetting, User, UserSession
from app.services import audit
from app.services.app_settings import set_setting

_totp_lock = threading.Lock()
# Checking a password takes a moment; what is written afterwards must fit what is true by then.
_account_lock = threading.Lock()

REMOTE_NEEDS_TOTP = (
    "Από άλλη συσκευή μπαίνεις μόνο με 2FA. Άνοιξέ το πρώτα στον υπολογιστή, στη σελίδα Ασφάλεια."
)


class AuthError(Exception):
    """Generic auth failure. Message is safe to show to the client."""


class SetupClosedError(AuthError):
    pass


class LockedError(AuthError):
    pass


class TotpRequiredError(AuthError):
    pass


def user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def create_owner(db: Session, username: str, password: str, ip: str | None = None) -> User:
    """First-run setup. Only possible while no user exists."""
    if user_count(db) > 0:
        raise SetupClosedError("Ο λογαριασμός έχει ήδη δημιουργηθεί")
    security.validate_password_strength(password)
    user = User(username=username.strip().lower(), password_hash=security.hash_password(password))
    with _account_lock:
        db.commit()  # see what another request stored a moment ago
        if user_count(db) > 0:
            raise SetupClosedError("Ο λογαριασμός έχει ήδη δημιουργηθεί")
        db.add(user)
        db.flush()
        audit.record(db, "auth.setup_owner", user_id=user.id, ip=ip)
        db.commit()
    return user


@dataclass
class LoginResult:
    user: User
    token: str
    max_age_s: int


def login(
    db: Session,
    username: str,
    password: str,
    totp_code: str | None,
    ip: str | None,
    user_agent: str | None,
    remember: bool = False,
    remote: bool = False,
) -> LoginResult:
    s = get_settings()
    now = utcnow()
    user = db.scalar(select(User).where(User.username == username.strip().lower()))

    if user is None:
        security.verify_password(security.DUMMY_HASH, password)  # equalise timing
        audit.record(db, "auth.login_failed", ip=ip, reason="unknown_user")
        db.commit()
        raise AuthError("Λάθος όνομα χρήστη ή κωδικός")

    if user.locked_until and user.locked_until > now:
        audit.record(db, "auth.login_locked", user_id=user.id, ip=ip)
        db.commit()
        raise LockedError(
            "Ο λογαριασμός κλειδώθηκε προσωρινά μετά από πολλές αποτυχημένες προσπάθειες. "
            "Δοκίμασε ξανά σε 15 λεπτά."
        )

    def fail(reason: str) -> None:
        # Password and 2FA failures share one counter and one lockout.
        with _account_lock:
            db.commit()
            db.refresh(user)  # tries at the same moment all count
            user.failed_logins += 1
            if user.failed_logins >= s.login_max_failures:
                user.locked_until = now + timedelta(minutes=s.login_lockout_minutes)
                user.failed_logins = 0
                audit.record(db, "auth.locked", user_id=user.id, ip=ip)
            audit.record(db, "auth.login_failed", user_id=user.id, ip=ip, reason=reason)
            db.commit()

    checked = (user.password_hash, user.totp_enabled)
    if not security.verify_password(user.password_hash, password):
        fail("bad_password")
        raise AuthError("Λάθος όνομα χρήστη ή κωδικός")

    if remote and not user.totp_enabled:
        raise AuthError(REMOTE_NEEDS_TOTP)
    if user.totp_enabled:
        if not totp_code:
            raise TotpRequiredError("Χρειάζεται ο κωδικός 2FA")
        try:
            _use_totp(db, user, totp_code)
        except AuthError:
            fail("bad_totp")
            raise

    token = security.new_session_token()
    ttl = timedelta(days=s.remember_me_days) if remember else timedelta(hours=s.session_ttl_hours)
    with _account_lock:
        db.commit()
        db.refresh(user)
        if (user.password_hash, user.totp_enabled) != checked:
            raise AuthError("Ο κωδικός ή το 2FA άλλαξε μόλις τώρα. Δοκίμασε ξανά.")
        user.failed_logins = 0
        user.locked_until = None
        user.last_login_at = now
        db.add(
            UserSession(
                user_id=user.id,
                token_hash=security.hash_token(token),
                expires_at=now + ttl,
                ip=ip,
                user_agent=(user_agent or "")[:255],
            )
        )
        audit.record(db, "auth.login", user_id=user.id, ip=ip, remember=remember)
        db.commit()
    return LoginResult(user=user, token=token, max_age_s=int(ttl.total_seconds()))


def resolve_session(db: Session, token: str) -> User | None:
    now = utcnow()
    sess = db.scalar(
        select(UserSession).where(UserSession.token_hash == security.hash_token(token))
    )
    if sess is None or sess.revoked_at is not None or sess.expires_at <= now:
        return None
    # Touch at most once a minute to avoid a write per request.
    if (now - sess.last_seen_at) > timedelta(minutes=1):
        sess.last_seen_at = now
        db.commit()
    return sess.user


def logout(db: Session, token: str, ip: str | None = None) -> None:
    sess = db.scalar(
        select(UserSession).where(UserSession.token_hash == security.hash_token(token))
    )
    if sess and sess.revoked_at is None:
        sess.revoked_at = utcnow()
        audit.record(db, "auth.logout", user_id=sess.user_id, ip=ip)
        db.commit()


def revoke_all_sessions(db: Session, user: User, except_token: str | None = None) -> int:
    keep = security.hash_token(except_token) if except_token else None
    n = 0
    for sess in user.sessions:
        if sess.revoked_at is None and sess.token_hash != keep:
            sess.revoked_at = utcnow()
            n += 1
    return n


def change_password(db: Session, user: User, current: str, new: str, token: str) -> None:
    if not security.verify_password(user.password_hash, current):
        raise AuthError("Ο τρέχων κωδικός είναι λάθος")
    security.validate_password_strength(new)
    hashed = security.hash_password(new)
    with _account_lock:
        db.commit()
        db.refresh(user)  # with the sessions that opened in the meantime
        db.expire(user, ["sessions"])
        user.password_hash = hashed
        revoked = revoke_all_sessions(db, user, except_token=token)
        audit.record(db, "auth.password_changed", user_id=user.id, other_sessions_revoked=revoked)
        db.commit()


def totp_begin(db: Session, user: User) -> str:
    """Generate a new (not yet enabled) TOTP secret. Returns the otpauth:// URI."""
    if user.totp_enabled:
        raise AuthError("Το 2FA είναι ήδη ενεργό")
    secret = security.new_totp_secret()
    user.totp_secret = secret
    db.commit()
    return security.totp_uri(secret, user.username)


def _use_totp(db: Session, user: User, code: str) -> None:
    """Accept a 2FA code once (RFC 6238 5.2): one that was seen being typed cannot be used again.

    The last accepted 30-second step is a setting, not a column: a migration would stop backups of
    the previous version from being restored."""
    with _totp_lock:
        step = security.totp_step(user.totp_secret, code) if user.totp_secret else None
        if step is None:
            raise AuthError("Λάθος κωδικός 2FA")
        key = f"auth.totp_step:{user.id}"
        db.commit()  # see what another request stored a moment ago
        last = db.scalar(select(AppSetting.value).where(AppSetting.key == key))
        if isinstance(last, int) and step <= last:
            raise AuthError("Αυτός ο κωδικός 2FA χρησιμοποιήθηκε ήδη· περίμενε τον επόμενο")
        set_setting(db, key, step)
        db.commit()


def totp_confirm(db: Session, user: User, code: str) -> None:
    if user.totp_enabled:  # otherwise a stolen session could try codes here until one fits
        raise AuthError("Το 2FA είναι ήδη ενεργό")
    # Does not use the code up: whoever is here has just been shown the secret itself.
    if not user.totp_secret or security.totp_step(user.totp_secret, code) is None:
        raise AuthError("Λάθος κωδικός 2FA")
    user.totp_enabled = True
    audit.record(db, "auth.totp_enabled", user_id=user.id)
    db.commit()


def confirm_owner(db: Session, user: User, password: str, code: str, *, here: bool = False) -> None:
    """The password and a fresh 2FA code, asked again before something that opens a door.

    One answer for both, so a guesser never learns that the password alone was right. `here`: the action is
    refused to every other device, so the owner at the computer is told which of the two to type again."""
    wrong = AuthError("Λάθος κωδικός πρόσβασης ή κωδικός 2FA (κάθε κωδικός 2FA ισχύει μία φορά)")
    if not user.totp_enabled:
        raise AuthError("Άνοιξε πρώτα το 2FA στη σελίδα Ασφάλεια")
    if not security.verify_password(user.password_hash, password):
        said = AuthError("Λάθος κωδικός πρόσβασης στο GoldSeeker. Τα 6 ψηφία δεν ελέγχθηκαν ακόμη.")
        raise said if here else wrong
    try:
        _use_totp(db, user, code)
    except AuthError as e:
        raise (AuthError(f"Ο κωδικός πρόσβασης είναι σωστός. {e}.") if here else wrong) from None


def revoke_session(db: Session, user: User, session_id: int) -> bool:
    for sess in user.sessions:
        if sess.id == session_id and sess.revoked_at is None:
            sess.revoked_at = utcnow()
            return True
    return False


def revoke_other_devices(user: User) -> int:
    """Every session that did not start on this computer."""
    n = 0
    for sess in user.sessions:
        if sess.revoked_at is None and sess.ip not in (None, "127.0.0.1", "::1"):
            sess.revoked_at = utcnow()
            n += 1
    return n


def totp_disable(db: Session, user: User, password: str, code: str) -> None:
    confirm_owner(db, user, password, code)
    user.totp_enabled = False
    user.totp_secret = None
    audit.record(db, "auth.totp_disabled", user_id=user.id)
    db.commit()
