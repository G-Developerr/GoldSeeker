# ruff: noqa: E501
"""Watching a wallet by its public address: what it holds, never what it can spend.

- Only public addresses. Anything that looks like a private key or a recovery phrase is refused, not stored, not
  logged and not repeated in the answer.
- The address and the balances are encrypted at rest and never go to an AI provider. Reading a balance tells a public
  service which address is asked about: the owner is told so and agrees before it is saved.
- A token counts only by its contract, as CoinGecko lists it. A token with a famous name and an unknown contract is
  counted as unknown: anyone can send one to any address.
- A transfer into a wallet is not a purchase: nothing here changes the portfolio, a cost or a limit.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetAssessment, MarketPicture, ResearchCycle, User, Wallet
from app.providers.base import ProviderError
from app.providers.coingecko import CoinGecko
from app.providers.explorers import EXPLORERS, Explorer
from app.services import live_prices, portfolio

log = logging.getLogger("goldseeker.wallets")

MAX_WALLETS = 10
CHECK_EVERY = timedelta(hours=6)
CONTRACTS_FRESH = timedelta(days=7)
NETWORKS = {  # network -> (Greek/own name, coin of the network, its CoinGecko id)
    "bitcoin": ("Bitcoin", "BTC", "bitcoin"),
    "ethereum": ("Ethereum", "ETH", "ethereum"),
    "solana": ("Solana", "SOL", "solana"),
}
SERVICE = {"bitcoin": "mempool.space", "ethereum": "ethplorer.io", "solana": "solana.com"}
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
REFUSED_EL = (
    "Αυτό μοιάζει με ιδιωτικό κλειδί ή φράση ανάκτησης, όχι με δημόσια διεύθυνση. Δεν αποθηκεύτηκε. Μην το γράφεις "
    "ποτέ σε καμία εφαρμογή ή σελίδα: όποιος το έχει, παίρνει τα χρήματα."
)
BAD_EL = "Δεν είναι έγκυρη δημόσια διεύθυνση Bitcoin, Ethereum ή Solana."


class WalletError(ValueError):
    """Shown to the owner (Greek). Never holds what was typed."""


def _b58(text: str) -> bytes | None:
    n = 0
    for ch in text:
        i = B58.find(ch)
        if i < 0:
            return None
        n = n * 58 + i
    return b"\0" * (len(text) - len(text.lstrip("1"))) + n.to_bytes((n.bit_length() + 7) // 8, "big")


def _checked(raw: bytes | None) -> bytes | None:
    """Base58Check: the payload when its last four bytes prove it was typed right."""
    if raw is None or len(raw) < 5:
        return None
    body, check = raw[:-4], raw[-4:]
    return body if hashlib.sha256(hashlib.sha256(body).digest()).digest()[:4] == check else None


BECH = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _segwit(text: str) -> bool:
    low = text.lower()
    if text not in (low, text.upper()) or not low.startswith("bc1") or not 14 <= len(low) <= 74 or any(c not in BECH for c in low[3:]):
        return False
    data = [BECH.index(c) for c in low[3:]]
    chk = 1
    for v in [3, 3, 0, 2, 3, *data]:  # "bc", expanded
        top, chk = chk >> 25, (chk & 0x1FFFFFF) << 5 ^ v
        for i, g in enumerate((0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)):
            chk ^= g if top >> i & 1 else 0
    return chk == (1 if data[0] == 0 else 0x2BC830A3)


def looks_secret(text: str) -> bool:
    t = text.strip()
    if len(re.findall(r"[^\W\d_]{2,}", t)) >= 6:  # words: a recovery phrase
        return True
    bare = t.removeprefix("0x")
    if re.fullmatch(r"[0-9a-fA-F]{64}|[0-9a-fA-F]{128}", bare) or re.match(r"[xyzXYZtuv]prv", t) or t.startswith("["):
        return True
    raw = _b58(t) if t and len(t) < 200 else None
    if raw is not None and (len(raw) == 64 or ((body := _checked(raw)) is not None and body[0] == 0x80)):
        return True  # a Solana key pair, or a Bitcoin key (WIF)
    return False


def secret_in(text: str) -> bool:
    """A key or a recovery phrase inside ordinary writing. The words of a phrase are plain English of 3 to 8 letters:
    twelve in a row, without the small words every sentence has, are taken for one, numbered or not."""
    links = re.findall(r"https?://\S+", text)  # the title inside an article's link is no phrase; a key in it still counts
    text = " ".join([re.sub(r"https?://\S+", " | ", text), *(p for u in links for p in re.split(r"[/?=&#._\-]+", u) if len(p) > 40)])
    run = 0
    for w in re.findall(r"[^\W\d_]+", text.lower()):
        run = run + 1 if re.fullmatch(r"[a-z]{3,8}", w) and w not in ("the", "and", "for", "are", "was", "has") else 0
        if run == 12:
            return True
    return any(len(w) > 40 and looks_secret(w) for w in re.split(r"[\s,;:\"'«»()]+", text))


def network_of(address: str) -> str | None:
    if re.fullmatch(r"0x[0-9a-fA-F]{40}", address):
        return "ethereum"
    if _segwit(address):
        return "bitcoin"
    raw = _b58(address) if 25 <= len(address) <= 44 else None
    body = _checked(raw)
    if body is not None and len(body) == 21 and body[0] in (0x00, 0x05):
        return "bitcoin"
    return "solana" if raw is not None and len(raw) == 32 else None


def _short(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}"


def _mine(db: Session, user: User) -> list[Wallet]:
    return list(db.scalars(select(Wallet).where(Wallet.user_id == user.id).order_by(Wallet.id)).all())


def add(db: Session, user: User, address: str, label: str, agreed: bool) -> Wallet:
    address, label = address.strip(), label.strip()
    if looks_secret(address) or looks_secret(label):
        raise WalletError(REFUSED_EL)
    label = label[:60]  # only after the check: a cut key would pass it
    network = network_of(address)
    if network is None:
        raise WalletError(BAD_EL)
    if not agreed:
        raise WalletError("Πρώτα επιβεβαίωσε ότι δέχεσαι να σταλεί η διεύθυνση στη δημόσια υπηρεσία του δικτύου.")
    address = address.lower() if network == "ethereum" or address.lower().startswith("bc1") else address
    have = _mine(db, user)
    if any(w.data["address"] == address for w in have):
        raise WalletError("Αυτή η διεύθυνση υπάρχει ήδη.")
    if len(have) >= MAX_WALLETS:
        raise WalletError(f"Μέχρι {MAX_WALLETS} διευθύνσεις.")
    w = Wallet(user_id=user.id, network=network, data={"address": address, "label": label or f"{NETWORKS[network][0]} {len(have) + 1}"})
    db.add(w)
    db.commit()
    return w


def get(db: Session, user: User, wallet_id: int) -> Wallet:
    w = db.get(Wallet, wallet_id)
    if w is None or w.user_id != user.id:
        raise LookupError("Δεν υπάρχει αυτό το πορτοφόλι")
    return w


# ---------------------------------------------------------------- reading balances

ExplorerFactory = Callable[[str], Explorer]
GeckoFactory = Callable[[], CoinGecko]


def default_explorer(network: str) -> Explorer:
    from app.providers.registry import record_status

    return EXPLORERS[network](on_status=record_status)


def default_gecko() -> CoinGecko:
    from app.core.config import get_settings
    from app.providers.registry import record_status

    return CoinGecko(api_key=get_settings().coingecko_api_key or None, on_status=record_status)


CONTRACTS = "contracts"  # row of market_pictures


def contracts(db: Session, factory: GeckoFactory = default_gecko) -> dict[str, dict[str, str]] | None:
    """Network -> contract -> coin id. None when it was never read: then no token is recognised."""
    row, now = db.get(MarketPicture, CONTRACTS), utcnow()
    fresh = row is not None and row.retrieved_at is not None and now - row.retrieved_at < CONTRACTS_FRESH
    if not fresh and (row is None or not row.error or now - row.attempted_at > timedelta(hours=1)):
        g = factory()
        row = row or MarketPicture(key=CONTRACTS)
        row.attempted_at = now
        try:
            every = g.contracts()
            row.data = {"ethereum": {a.lower(): i for a, i in every.get("ethereum", {}).items()}, "solana": every.get("solana", {})}
            row.retrieved_at, row.error = now, None
        except ProviderError as e:
            row.error = type(e).__name__
        finally:
            g.close()
        db.add(row)
        db.commit()
    return row.data if row else None


_checking = threading.Lock()


def _moved(old: dict[str, str], now: dict[str, str]) -> bool:
    """Anything that left, or came in. A staked coin that grows by itself (less than 0,1 % between two readings) did neither."""
    for coin in old.keys() | now.keys():
        a, b = Decimal(old.get(coin, "0")), Decimal(now.get(coin, "0"))
        if b < a or b > a * Decimal("1.001"):
            return True
    return False


def check(db: Session, w: Wallet, explorer: ExplorerFactory = default_explorer, gecko: GeckoFactory = default_gecko) -> bool:
    """Reads the balances. True when a known coin's quantity changed since the last reading."""
    with _checking:
        now, old = utcnow(), dict(w.data)
        p = explorer(w.network)
        try:
            h = p.holdings(old["address"])
        except ProviderError as e:
            w.data = {**old, "tried_at": now.isoformat(), "error": type(e).__name__}
            db.commit()
            return False
        finally:
            p.close()
        known = (contracts(db, gecko) or {}).get(w.network) if h.tokens else {}
        coins = {NETWORKS[w.network][2]: h.native}
        unknown = 0
        for contract, q in h.tokens.items():
            if coin := (known or {}).get(contract):
                coins[coin] = coins.get(coin, Decimal(0)) + q
            else:
                unknown += 1
        now_held = {k: f"{q.normalize():f}" for k, q in coins.items() if q > 0}
        # Compared by contract: a token that CoinGecko names for the first time today was there yesterday too.
        raw = {"": f"{h.native.normalize():f}", **{c: f"{q.normalize():f}" for c, q in h.tokens.items() if q > 0}}
        before = old.get("raw")
        if before is not None:
            seen = {"", *(known or {})}
            changed = _moved({c: q for c, q in before.items() if c in seen}, {c: q for c, q in raw.items() if c in seen})
            if known is None:  # their names are not here now: the tokens are compared next time, with what they were
                raw = {**{c: q for c, q in before.items() if c}, "": raw[""]}
        else:
            changed = "coins" in old and not old.get("unlisted") and _moved(old["coins"], now_held)
        w.data = {
            "raw": raw,
            **{k: old[k] for k in ("address", "label")}, "coins": now_held, "unknown": unknown, "unlisted": bool(h.tokens) and known is None,
            "checked_at": now.isoformat(), "tried_at": now.isoformat(), "error": None,
            "changed_at": now.isoformat() if changed else old.get("changed_at"),
        }  # fmt: skip
        db.commit()
        return changed


def due(w: Wallet, now: datetime) -> bool:
    tried = w.data.get("tried_at")
    return not tried or now - datetime.fromisoformat(tried) >= CHECK_EVERY


def view(db: Session, user: User) -> dict[str, Any]:
    rows = _mine(db, user)
    ids = {c for w in rows for c in w.data.get("coins") or {}}
    latest = select(func.max(ResearchCycle.id)).where(ResearchCycle.status.in_(("completed", "partial"))).scalar_subquery()
    found = {a.coingecko_id: a for a in db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == latest, AssetAssessment.coingecko_id.in_(ids))).all()} if ids else {}

    def price(coin: str) -> float | None:
        a = found.get(coin)
        live = live_prices.newest(coin, a.price_retrieved_at if a else None)
        return live.price_eur if live else a.price_eur if a else None

    own = {sym_id: (sym, name) for name, sym, sym_id in NETWORKS.values()}
    wallets, held, total, partial = [], {}, Decimal(0), False
    for w in rows:
        d = w.data
        coins = []
        for coin, text in (d.get("coins") or {}).items():
            q, p, a = Decimal(text), price(coin), found.get(coin)
            value = portfolio.money(q * Decimal(str(p))) if p is not None else None
            total, partial = total + (value or 0), partial or value is None
            held[coin] = held.get(coin, Decimal(0)) + q
            coins.append({
                "coingecko_id": coin, "symbol": a.symbol if a else own.get(coin, (coin, ""))[0], "name": a.name if a else own.get(coin, ("", coin))[1],
                "quantity": text, "price_eur": p, "value_eur": str(value) if value is not None else None, "has_page": a is not None,
            })  # fmt: skip
        coins.sort(key=lambda c: -Decimal(c["value_eur"] or -1))
        wallets.append({
            "id": w.id, "network": w.network, "network_name": NETWORKS[w.network][0], "service": SERVICE[w.network], "label": d["label"],
            "address": d["address"], "short": _short(d["address"]), "coins": coins, "unknown_tokens": d.get("unknown", 0), "unlisted": d.get("unlisted", False),
            "checked_at": d.get("checked_at"), "changed_at": d.get("changed_at"), "failed": bool(d.get("error")),
        })  # fmt: skip
    written = {p.coingecko_id: p.quantity for p in portfolio.replay(portfolio.transactions(db, user)).positions.values() if p.coingecko_id and p.quantity > 0}
    # A wallet may hold only part of the coins (the rest may be on the platform), so this is a remark, not an error.
    compare = [
        {"symbol": found[c].symbol if c in found else c, "in_wallets": f"{q.normalize():f}", "in_portfolio": f"{written.get(c, Decimal(0)).normalize():f}"}
        for c, q in held.items() if q > written.get(c, Decimal(0)) and price(c) is not None and (q - written.get(c, Decimal(0))) * Decimal(str(price(c))) >= 1
    ]  # fmt: skip
    return {"wallets": wallets, "total_eur": str(portfolio.money(total)) if rows else None, "partial": partial, "more_than_written": compare, "max": MAX_WALLETS}
