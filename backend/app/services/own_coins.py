"""The coins that are the owner's own business: bought, in a watched wallet, on paper, on the watchlist.

Every scan analyses them in full, whatever their size or volume (services/research.py), and the daily
digest starts with them. Which coins they are is read from this computer; how much of each never leaves
this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User, Wallet, WatchlistItem
from app.services import paper, portfolio

MAX_ANALYSED = 60  # two requests each for candles: about a minute of a scan at most
KINDS = ("real", "wallet", "paper", "watch")


@dataclass
class OwnCoin:
    coingecko_id: str | None  # None: bought under a name no scan has met yet
    symbol: str
    name: str
    kinds: list[str] = field(default_factory=list)


def of_user(db: Session, user: User) -> list[OwnCoin]:
    """Bought first (most money first), then wallets, paper positions and the watchlist."""
    found: dict[str, OwnCoin] = {}

    def add(coin: str | None, symbol: str, name: str, kind: str) -> None:
        got = found.setdefault(coin or f"?{symbol}", OwnCoin(coin, symbol, name))
        if kind not in got.kinds:
            got.kinds.append(kind)

    def held(positions: list[portfolio.Position], kind: str) -> None:
        for p in sorted(positions, key=lambda p: -p.cost):
            if p.quantity > 0:
                add(p.coingecko_id, p.symbol, p.symbol, kind)

    held(list(portfolio.replay(portfolio.transactions(db, user)).positions.values()), "real")
    for w in db.scalars(select(Wallet).where(Wallet.user_id == user.id).order_by(Wallet.id)):
        for coin in w.data.get("coins") or {}:
            add(coin, coin, coin, "wallet")
    acc = paper.active_account(db, user)
    if acc is not None:
        rp = portfolio.replay([paper._tx(t) for t in paper.trades(db, acc)])  # noqa: SLF001
        held(list(rp.positions.values()), "paper")
    for it in db.scalars(
        select(WatchlistItem).where(WatchlistItem.user_id == user.id).order_by(WatchlistItem.created_at)
    ):
        add(it.coingecko_id, it.symbol, it.name, "watch")
        if found[it.coingecko_id].name in (it.symbol, it.coingecko_id):
            found[it.coingecko_id].symbol, found[it.coingecko_id].name = it.symbol, it.name
    return sorted(found.values(), key=lambda c: min(KINDS.index(k) for k in c.kinds))


def to_analyse(db: Session) -> list[str]:
    """CoinGecko ids for the next scan, the most important first."""
    ids: dict[str, None] = {}
    for user in db.scalars(select(User).where(User.role == "owner").order_by(User.id)):
        for c in of_user(db, user):
            if c.coingecko_id:
                ids.setdefault(c.coingecko_id)
    return list(ids)[:MAX_ANALYSED]
