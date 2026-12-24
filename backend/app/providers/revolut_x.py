# ruff: noqa: E501  (Greek messages)
"""The owner's own Revolut X account, read only.

The exchange signs nothing here: this client can send GET to five addresses and nothing else. There is no code in the
app that places, changes or cancels an order, so even a key with more rights could not be used for that.
Format from Revolut's own documentation (github.com/revolut-engineering/revolut-x-api, and developer.revolut.com, read on 2026-12-24).
Answers are third-party data: numbers are checked, texts are never followed.
"""

from __future__ import annotations

import base64
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
)

HOST = "https://revx.revolut.com"
ROOT = "/api/1.0"
UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
READABLE = re.compile(rf"/balances|/orders/active|/orders/historical|/orders/{UUID}|/orders/fills/{UUID}")
KEY_RE = re.compile(r"[A-Za-z0-9]{64}")
WEEK_MS = 7 * 86_400_000
PAGE = 1000
MOST_PAGES = 50
MAX_BYTES = 8_000_000
PER_SECOND = 8.0  # their limits: 100 a second and 1000 a minute, where a list of orders costs one for each day it covers
PER_MINUTE = 900
LONGEST_WAIT = 60.0


class RevolutXError(Exception):
    """Greek, safe to show."""


class RevolutXUnavailable(RevolutXError):
    """No answer now; the key may be fine."""


class RevolutXMissing(RevolutXUnavailable):
    """There is no such order there."""


class RevolutXRefused(RevolutXError):
    """The key does not work."""


def new_pair() -> tuple[str, str]:
    """(private, public) as PEM text. The private one never leaves this computer."""
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
    public = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    return private, public


class Pace:
    """Keeps every request of the app inside the exchange's limits, whichever button or job sent it."""

    def __init__(self) -> None:
        self.next = 0.0
        self.spent: list[tuple[float, int]] = []  # (when, how much) of the last minute

    def wait(self, cost: int, sleep: Callable[[float], None]) -> None:
        now = time.monotonic()
        self.spent = [x for x in self.spent if now - x[0] < 60]
        at, left = max(now, self.next), sum(c for _, c in self.spent)
        for when, c in self.spent:
            if left + cost <= PER_MINUTE:
                break
            left -= c
            at = max(at, when + 60)
        if at > now:
            sleep(at - now)
        self.next = at + 1 / PER_SECOND
        self.spent.append((at, cost))


_pace = Pace()


class RevolutX:
    def __init__(self, api_key: str, private_pem: str, transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        key = load_pem_private_key(private_pem.encode(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise RevolutXRefused("Το κλειδί αυτού του υπολογιστή δεν διαβάζεται. Κάνε τη σύνδεση από την αρχή.")
        self._sign, self._key, self._sleep = key, api_key, sleep
        self._pace = _pace if transport is None else Pace()
        # Redirects are not followed: the signature goes to this host only.
        self.http = httpx.Client(base_url=HOST, timeout=20, transport=transport, follow_redirects=False, headers={"User-Agent": "GoldSeeker", "Accept": "application/json"})

    def close(self) -> None:
        self.http.close()

    def _get(self, path: str, params: dict[str, Any] | None = None, cost: int = 1) -> Any:
        if READABLE.fullmatch(path) is None:
            raise RevolutXError("Η εφαρμογή διαβάζει μόνο υπόλοιπα και εντολές")
        query = urlencode(params or {}, safe=",")
        url = httpx.URL(f"{HOST}{ROOT}{path}{'?' + query if query else ''}")
        sent_query = url.query.decode()  # exactly what travels is what is signed
        for attempt in range(4):
            self._pace.wait(cost, self._sleep)
            stamp = str(int(time.time() * 1000))
            signature = base64.b64encode(self._sign.sign(f"{stamp}GET{ROOT}{path}{sent_query}".encode())).decode()
            try:
                r = self.http.get(url, headers={"X-Revx-API-Key": self._key, "X-Revx-Timestamp": stamp, "X-Revx-Signature": signature})
            except httpx.HTTPError as e:
                if attempt == 3:
                    raise RevolutXUnavailable("Το Revolut X δεν απάντησε. Έλεγξε τη σύνδεση και δοκίμασε ξανά.") from e
                self._sleep(2.0**attempt)
                continue
            if r.status_code == 200:
                if len(r.content) > MAX_BYTES:
                    raise RevolutXUnavailable("Το Revolut X έδωσε απάντηση που δεν διαβάζεται.")
                try:
                    return r.json()
                except ValueError as e:
                    raise RevolutXUnavailable("Το Revolut X έδωσε απάντηση που δεν διαβάζεται.") from e
            if r.status_code in (429,) or r.status_code >= 500:
                if attempt == 3:
                    raise RevolutXUnavailable("Το Revolut X είναι απασχολημένο τώρα. Δοκίμασε ξανά σε λίγο.")
                asked = r.headers.get("Retry-After", "")  # in milliseconds, says their documentation
                self._sleep(min(LONGEST_WAIT, max(2.0**attempt, int(asked) / 1000 if asked.isascii() and asked.isdigit() and len(asked) < 9 else 0.0)))
                continue
            if r.status_code == 401:
                raise RevolutXRefused("Το Revolut X δεν δέχτηκε το κλειδί. Ίσως σβήστηκε, έληξε ή επιτρέπεται μόνο από άλλη διεύθυνση IP.")
            if r.status_code == 403:
                raise RevolutXRefused("Το κλειδί δεν έχει δικαίωμα ανάγνωσης.")
            if r.status_code == 409:
                raise RevolutXUnavailable("Το Revolut X λέει ότι το ρολόι του υπολογιστή πάει λάθος. Διόρθωσε την ώρα και δοκίμασε ξανά.")
            if r.status_code == 404:
                raise RevolutXMissing("Το Revolut X δεν βρίσκει αυτή την εντολή.")
            raise RevolutXUnavailable(f"Το Revolut X δεν έδωσε απάντηση (σφάλμα {r.status_code}).")
        raise AssertionError("unreachable")

    def balances(self) -> list[dict[str, Any]]:
        d = self._get("/balances")
        if not isinstance(d, list) or not all(isinstance(x, dict) for x in d):
            raise RevolutXUnavailable("Το Revolut X έδωσε υπόλοιπα που δεν διαβάζονται.")
        return d

    def orders(self, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
        """Finished orders between two moments, asked week by week as the exchange wants."""
        out: dict[str, dict[str, Any]] = {}
        while start_ms < end_ms:
            stop = min(start_ms + WEEK_MS, end_ms)
            days = -(-(stop - start_ms) // 86_400_000)
            for o in self._pages("/orders/historical", {"start_date": start_ms, "end_date": stop, "limit": PAGE}, days):
                out.setdefault(o["id"], o)
            start_ms = stop
        return list(out.values())

    def active(self) -> list[dict[str, Any]]:
        """Orders that still wait at the exchange. Read only to know which ones to look at again when they are done."""
        return self._pages("/orders/active", {"limit": 100}, 1)

    def _pages(self, path: str, params: dict[str, Any], cost: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for _ in range(MOST_PAGES):
            d = self._get(path, params, cost)
            rows = d.get("data") if isinstance(d, dict) else None
            if not isinstance(rows, list):
                raise RevolutXUnavailable("Το Revolut X έδωσε εντολές που δεν διαβάζονται.")
            out += [o for o in rows if isinstance(o, dict) and isinstance(o.get("id"), str)]
            cursor = (d.get("metadata") or {}).get("next_cursor") if isinstance(d.get("metadata"), dict) else None
            if not cursor or not rows:
                return out
            params = {**params, "cursor": str(cursor)}
        # A list that never ends must not look like a whole one.
        raise RevolutXUnavailable("Το Revolut X έδωσε πάρα πολλές εντολές για μία εβδομάδα.")

    def last_fill(self, order_id: str) -> int | None:
        """When the last part of an order was really traded, in milliseconds."""
        d = self._get(f"/orders/fills/{order_id}")
        rows = d.get("data") if isinstance(d, dict) else None
        at = [r["tdt"] for r in rows if isinstance(r, dict) and type(r.get("tdt")) is int] if isinstance(rows, list) else []
        return max(at, default=None)

    def order(self, order_id: str) -> dict[str, Any]:
        d = self._get(f"/orders/{order_id}")
        o = d.get("data") if isinstance(d, dict) else None
        if not isinstance(o, dict) or o.get("id") != order_id:
            raise RevolutXUnavailable("Το Revolut X έδωσε εντολή που δεν διαβάζεται.")
        return o
