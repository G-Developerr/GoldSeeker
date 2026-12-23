# ruff: noqa: E501
"""External notification channels: the phone itself (services/push.py), Telegram and email. All are free and use the owner's own bot
or mailbox, so they are not paid providers (Rule #1 does not apply: nothing is ever billed).

Credentials are stored encrypted (`ProviderSecret`) and are never returned by the API.
Messages say what happened and point to the app; they never contain amounts from the financial
profile or the portfolio.
"""

from __future__ import annotations

import json
import re
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Protocol

import httpx
from sqlalchemy.orm import Session

from app.models import ProviderSecret
from app.providers.base import HttpProvider

USER_AGENT = HttpProvider.user_agent

TELEGRAM_KEY = "notify_telegram"
EMAIL_KEY = "notify_email"
CHANNELS = ("push", "telegram", "email")
TIMEOUT = 15.0
FOOTER = "— GoldSeeker · άνοιξε την εφαρμογή για λεπτομέρειες"

TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,60}$")
CHAT_RE = re.compile(r"^-?\d{3,20}$|^@[A-Za-z0-9_]{5,64}$")
EMAIL_RE = re.compile(r"^[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,190}$")


class ChannelError(RuntimeError):
    """Greek, safe to show: never contains a credential."""


class Channel(Protocol):
    def send(self, subject: str, text: str) -> None: ...


@dataclass(frozen=True)
class TelegramConfig:
    bot_token: str
    chat_id: str


@dataclass(frozen=True)
class EmailConfig:
    host: str
    port: int
    security: str  # starttls | ssl
    username: str
    password: str
    from_addr: str
    to_addr: str


# ---- stored configuration ----------------------------------------------------------------------

def _load(db: Session, key: str) -> dict[str, Any] | None:
    row = db.get(ProviderSecret, key)
    if row is None:
        return None
    try:
        data = json.loads(row.secret)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _save(db: Session, key: str, data: dict[str, Any]) -> None:
    row = db.get(ProviderSecret, key)
    raw = json.dumps(data)
    if row is None:
        db.add(ProviderSecret(provider_key=key, secret=raw))
    else:
        row.secret = raw


def _delete(db: Session, key: str) -> None:
    row = db.get(ProviderSecret, key)
    if row is not None:
        db.delete(row)


def telegram_config(db: Session) -> TelegramConfig | None:
    d = _load(db, TELEGRAM_KEY)
    try:
        return TelegramConfig(**d) if d else None
    except TypeError:
        return None


def email_config(db: Session) -> EmailConfig | None:
    d = _load(db, EMAIL_KEY)
    try:
        return EmailConfig(**d) if d else None
    except TypeError:
        return None


def validate_telegram(cfg: TelegramConfig) -> None:
    if not TOKEN_RE.match(cfg.bot_token):
        raise ChannelError("Το token του bot δεν μοιάζει σωστό (μορφή 123456:ABC… από τον @BotFather)")
    if not CHAT_RE.match(cfg.chat_id):
        raise ChannelError("Το chat id πρέπει να είναι αριθμός (π.χ. 123456789) ή @όνομα_καναλιού")


def validate_email(cfg: EmailConfig) -> None:
    if not HOST_RE.match(cfg.host):
        raise ChannelError("Ο διακομιστής SMTP δεν είναι σωστός")
    if not 1 <= cfg.port <= 65535:
        raise ChannelError("Η θύρα πρέπει να είναι από 1 έως 65535")
    if cfg.security not in ("starttls", "ssl"):
        raise ChannelError("Η ασφάλεια πρέπει να είναι STARTTLS ή SSL")
    for addr in (cfg.from_addr, cfg.to_addr):
        if not EMAIL_RE.match(addr):
            raise ChannelError(f"Μη έγκυρη διεύθυνση email: {addr[:80]}")
    if not cfg.username or not cfg.password:
        raise ChannelError("Χρειάζονται όνομα χρήστη και κωδικός (για Gmail: κωδικός εφαρμογής)")


def save_telegram(db: Session, cfg: TelegramConfig) -> None:
    validate_telegram(cfg)
    _save(db, TELEGRAM_KEY, cfg.__dict__)


def save_email(db: Session, cfg: EmailConfig) -> None:
    validate_email(cfg)
    _save(db, EMAIL_KEY, cfg.__dict__)


def delete(db: Session, channel: str) -> None:
    _delete(db, {"telegram": TELEGRAM_KEY, "email": EMAIL_KEY, "push": "notify_push"}[channel])


def mask_email(addr: str) -> str:
    name, _, domain = addr.partition("@")
    return f"{name[:2]}…@{domain}" if domain else "…"


def public_state(db: Session) -> dict[str, Any]:
    """What the UI may show: whether each channel is set up, never a credential."""
    from app.services import push

    tg, em, phones = telegram_config(db), email_config(db), len(push.devices(db))
    return {
        "push": {"configured": phones > 0, "devices": phones},
        "telegram": {"configured": tg is not None, "chat": ("…" + tg.chat_id[-3:]) if tg else None},
        "email": {
            "configured": em is not None,
            "to": mask_email(em.to_addr) if em else None,
            "host": em.host if em else None,
        },
    }


# ---- senders -----------------------------------------------------------------------------------

class TelegramChannel:
    def __init__(self, cfg: TelegramConfig, client: httpx.Client | None = None) -> None:
        self.cfg = cfg
        self.client = client

    def send(self, subject: str, text: str) -> None:
        url = f"https://api.telegram.org/bot{self.cfg.bot_token}/sendMessage"
        payload = {
            "chat_id": self.cfg.chat_id,
            "text": f"{subject}\n\n{text}\n\n{FOOTER}"[:4000],
            "disable_web_page_preview": True,
        }
        try:
            if self.client is not None:
                r = self.client.post(url, json=payload, timeout=TIMEOUT)
            else:
                with httpx.Client(headers={"User-Agent": USER_AGENT}) as c:
                    r = c.post(url, json=payload, timeout=TIMEOUT)
        except httpx.HTTPError as e:
            raise ChannelError(f"Το Telegram δεν απάντησε ({type(e).__name__})") from None
        if r.status_code == 401:
            raise ChannelError("Το Telegram απέρριψε το token του bot")
        if r.status_code in (400, 403):
            raise ChannelError("Το Telegram απέρριψε το μήνυμα: στείλε πρώτα /start στο bot σου και έλεγξε το chat id")
        if r.status_code >= 300:
            raise ChannelError(f"Το Telegram απάντησε με σφάλμα {r.status_code}")


class EmailChannel:
    def __init__(self, cfg: EmailConfig, smtp_factory: Callable[..., Any] | None = None) -> None:
        self.cfg = cfg
        self.smtp_factory = smtp_factory

    def send(self, subject: str, text: str) -> None:
        c = self.cfg
        msg = EmailMessage()
        msg["Subject"] = f"GoldSeeker · {subject}"[:200]
        msg["From"] = c.from_addr
        msg["To"] = c.to_addr
        msg.set_content(f"{text}\n\n{FOOTER}")
        ctx = ssl.create_default_context()
        try:
            if self.smtp_factory is not None:
                server = self.smtp_factory(c.host, c.port)
            elif c.security == "ssl":
                server = smtplib.SMTP_SSL(c.host, c.port, timeout=TIMEOUT, context=ctx)
            else:
                server = smtplib.SMTP(c.host, c.port, timeout=TIMEOUT)
            with server:
                if c.security == "starttls" and self.smtp_factory is None:
                    server.starttls(context=ctx)
                server.login(c.username, c.password)
                server.send_message(msg)
        except smtplib.SMTPAuthenticationError:
            raise ChannelError("Ο διακομιστής email απέρριψε τον κωδικό (για Gmail χρειάζεται κωδικός εφαρμογής)") from None
        except UnicodeError:  # never echo it: the message would contain the password
            raise ChannelError("Ο κωδικός ή το όνομα χρήστη του email έχει χαρακτήρες που δεν στέλνονται (π.χ. ελληνικά γράμματα). "
                               "Για Gmail βάλε τον κωδικό εφαρμογής: μόνο λατινικά γράμματα.") from None
        except (smtplib.SMTPException, OSError) as e:
            raise ChannelError(f"Η αποστολή email απέτυχε ({type(e).__name__})") from None


ChannelFactory = Callable[[Session, str], Channel | None]


def default_factory(db: Session, channel: str) -> Channel | None:
    if channel == "telegram":
        tg = telegram_config(db)
        return TelegramChannel(tg) if tg else None
    if channel == "email":
        em = email_config(db)
        return EmailChannel(em) if em else None
    if channel == "push":
        from app.services import push

        return push.PushChannel(db) if push.devices(db) else None
    return None
