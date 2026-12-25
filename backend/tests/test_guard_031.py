# ruff: noqa: E501
"""0.31: what an independent review of the guard, the pilot and the start of the app found."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import desktop
from app.core.db import utcnow
from app.models import Notification, PortfolioTransaction, User
from app.providers.base import ProviderUnavailable
from app.providers.binance import Candle
from app.providers.coingecko import MarketRow
from app.services import automation, autopaper, digest, guard, notifications, paper, portfolio, research
from app.services.venues import seed_venues
from tests.test_benchmark import lately as real
from tests.test_digest import scan
from tests.test_evolution_029 import waves
from tests.test_guard_030 import DAY, NOW, _bought, _kept, _price, _sent, days, opened
from tests.test_phase5 import Fakes
from tests.test_phase6 import FakePrices, _user


def test_a_leftover_does_not_tie_a_new_purchase_to_the_old_one(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 40, "1", "100")
    real(db, u, "sell", 30, "0.999999", "60")
    assert guard.opened(portfolio.transactions(db, u)) == []
    real(db, u, "buy", 5, "1", "70")
    assert [o.price_eur for o in guard.opened(portfolio.transactions(db, u))] == [70]


def test_a_coin_that_lost_everything_is_still_a_position(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 40, "1", "100")
    real(db, u, "buy", 5, "1", "0.0001")
    assert [o.price_eur for o in guard.opened(portfolio.transactions(db, u))] == [100]


def test_stablecoins_have_no_stop_and_do_not_fall(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 5, "1000", "0.9", "tether", "USDT")
    assert guard.opened(portfolio.transactions(db, u)) == []
    c = guard.view(db, u)["coins"][0]
    assert c["state"] == "stable" and c["beta"] == 0


def test_a_kept_coin_gets_a_new_stop_when_the_price_comes_back() -> None:
    closes = [100.0] * 40 + [101, 102, 80, 81, 82, 120, 121, 122, 123]
    s = guard.follow(opened(8, 100), days([float(c) for c in closes]), 95.0, NOW)
    assert s is not None and s.broken_at is None and s.start == "again" and s.leg is not None
    assert s.since == opened(8, 100).at and s.entry_eur == 100 and s.stop_eur < 120
    # One day over the old level right after the fall is not enough.
    s = guard.follow(opened(4, 100), days([100.0] * 40 + [101, 102, 80, 120.0, 90.0]), 95.0, NOW)
    assert s is not None and s.broken_at is not None


def test_a_price_that_is_not_known_is_not_over_the_stop(db: Session) -> None:
    u = _bought(db)
    _kept(u)
    assert guard.view(db, u)["coins"][0]["state"] == "stale"


def test_a_stop_belongs_to_one_purchase(db: Session) -> None:
    u = _bought(db)
    _kept(u)
    _price(db, 92.0)
    assert guard.view(db, u)["coins"][0]["state"] == "broken"
    real(db, u, "sell", 0.02, "1", "110")
    real(db, u, "buy", 0.01, "1", "92")
    assert guard.view(db, u)["coins"][0]["state"] == "unknown"  # until its own stop is worked out
    assert automation.check_guard(db, u, Fakes(), utcnow()) == 0


def test_no_answer_is_not_a_check_that_worked(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _bought(db)

    class Silent(FakePrices):
        def candles(self, *_: object) -> list[Candle]:
            return []  # what paper.BinancePrices gives when the network is down

    with pytest.raises(ProviderUnavailable):
        automation.run_guard(db, NOW, lambda: (Silent({"EURUSDT": 1.0}, waves), lambda: None), Fakes())
    good = lambda: (FakePrices({"EURUSDT": 1.0}, waves), lambda: None)  # noqa: E731
    assert automation.run_guard(db, NOW + timedelta(minutes=11), good, Fakes()) == 1


def test_a_new_purchase_does_not_wait_for_the_next_hour(db: Session) -> None:
    u = _bought(db)
    good = lambda: (FakePrices({"EURUSDT": 1.0}, waves), lambda: None)  # noqa: E731
    assert automation.run_guard(db, NOW, good, Fakes()) == 1
    later = NOW + timedelta(minutes=5)
    assert automation.run_guard(db, later, good, Fakes()) is automation.jobs.SKIPPED
    real(db, u, "sell", 4, "1", "110")
    real(db, u, "buy", 3, "1", "100")
    assert automation.run_guard(db, later, good, Fakes()) == 1
    assert automation.run_guard(db, later, good, Fakes()) is automation.jobs.SKIPPED


def _trade(db: Session, u: User, kind: str, symbol: str, ago: float, qty: str, price: str, **more: object) -> None:
    at = NOW - DAY * ago
    db.add(PortfolioTransaction(user_id=u.id, kind=kind, symbol=symbol, coingecko_id=symbol.lower(), executed_at=at, data={"quantity": qty, "price_eur": price, "fee_eur": "0", **more}))
    db.commit()


def test_a_fee_or_a_stablecoin_spent_is_not_a_losing_sale(db: Session) -> None:
    u = _user(db)
    _trade(db, u, "buy", "BNB", 60, "1", "600")
    _trade(db, u, "buy", "USDT", 60, "1000", "0.95")
    for ago in (3, 2, 1):
        _trade(db, u, "buy", "SOL", ago, "1", "100", exchanged=True)
        _trade(db, u, "sell", "USDT", ago, "110", "0.9")
        _trade(db, u, "sell", "BNB", ago, "0.0002", "500")
    txs = portfolio.transactions(db, u)
    assert guard.streak(portfolio.replay(txs), txs)[0] == 0 and guard.pause_until(txs, NOW) is None
    for ago in (0.9, 0.5, 0.2):  # a real sale at a loss still counts
        _trade(db, u, "sell", "BNB" if ago == 0.5 else "SOL", ago, "0.5", "50")
    txs = portfolio.transactions(db, u)
    assert guard.streak(portfolio.replay(txs), txs)[0] >= 2


def test_an_unknown_price_does_not_hide_the_loss_that_is_known(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_venues(db)
    u = _bought(db)
    _price(db, 50.0)
    real(db, u, "buy", 3, "1", "1", "unknown-coin", "ZZZ")
    monkeypatch.setattr(guard.sizing, "monthly_loss_left", lambda _: Decimal("10"))
    real_ctx = guard.sizing.build_context

    def with_limits(d: Session, user: User) -> object:
        ctx = real_ctx(d, user)
        ctx.summary = type("S", (), {"limits": type("L", (), {"drawdown_freeze_pct": Decimal("0.1")})()})()
        return ctx

    monkeypatch.setattr(guard.sizing, "build_context", with_limits)
    at = guard.view(db, u)["at_stops"]
    assert at["loss_eur"] is None and not at["known"] and at["over"] is True


def test_after_a_broken_stop_the_deeper_level_is_still_told(db: Session) -> None:
    u = _user(db)
    scan(db, 1, {"SOL": {"price_eur": 100.0, "technical": {"invalidation_eur": 80.0, "price": 100.0}}})
    scan(db, 0, {"SOL": {"price_eur": 70.0, "technical": {"invalidation_eur": 60.0, "price": 70.0}}})
    real(db, u, "buy", 20, "1", "110", "sol", "SOL")
    at = guard.opened(portfolio.transactions(db, u))[0].at
    s = guard.Stop("sol", "SOL", at, 110.0, 95.0, "atr", 95.0, None, None, utcnow())
    guard._kept[(u.id, "sol")] = s
    automation.check_holdings(db, u, Fakes())
    assert _sent(db, "holding") == []  # its own stop is higher and still to be told
    guard._kept[(u.id, "sol")] = guard.replace(s, broken_at=utcnow() - 5 * DAY)
    automation.check_holdings(db, u, Fakes())
    assert len(_sent(db, "holding")) == 1


def test_an_old_break_is_a_reminder_and_not_an_alarm(db: Session) -> None:
    u = _user(db)
    scan(db, 0, {"SOL": {"price_eur": 90.0}})
    real(db, u, "buy", 20, "1", "100", "sol", "SOL")
    at = guard.opened(portfolio.transactions(db, u))[0].at
    for back, level in ((1, "urgent"), (9, "important")):
        guard._kept[(u.id, "sol")] = guard.Stop("sol", "SOL", at, 100.0, 95.0, "atr", 95.0, None, utcnow() - back * DAY, utcnow())
        assert next(t for t in digest.build(db, u)["top"] if "stop" in t["title"])["level"] == level


def test_what_a_purchase_was_told_is_not_forgotten(db: Session) -> None:
    u = _user(db)
    old = utcnow() - 400 * DAY
    for key in ("guard:safe:solana:202601010000", "opp:solana:x"):
        db.add(Notification(user_id=u.id, kind="holding", dedup_key=key, title="t", body="b", created_at=old, read_at=old))
    db.commit()
    notifications.prune(db)
    assert [n.dedup_key for n in db.scalars(select(Notification))] == ["guard:safe:solana:202601010000"]


def test_the_pilot_counts_the_least_fee() -> None:
    put = autopaper.amount(Decimal(100), Decimal(100), Decimal(100), Decimal(90), Decimal(0), Decimal("0.2"))
    assert put == Decimal("6.00")  # 0.6 € at the stop and twice 0.2 €: 1 % of the account
    assert autopaper.amount(Decimal(100), Decimal(100), Decimal(100), Decimal(90), Decimal(0), Decimal(1)) == 0


def test_the_wrong_key_is_found_in_a_fresh_process(tmp_path: Path) -> None:
    """The app starts in a process that has loaded nothing else: there the list of tables used to be empty."""
    code = f"""
import sys
from pathlib import Path
from app import desktop
from app.core.crypto import generate_key
d = Path({str(tmp_path)!r})
desktop.configure_environment(d, 1, d)
from app.core.config import get_settings
desktop.migrate(get_settings().database_url)
"""
    seed = code + """
from app.core.db import session_factory, utcnow
from app.models import PortfolioTransaction, User
s = session_factory()()
u = User(username="tester", password_hash="x", role="owner")
s.add(u); s.flush()
s.add(PortfolioTransaction(user_id=u.id, kind="buy", symbol="SOL", coingecko_id="solana", executed_at=utcnow(), data={"quantity": "1"}))
s.commit()
"""
    root = Path(__file__).parents[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GOLDSEEKER_")}
    run = lambda c: subprocess.run([sys.executable, "-c", c], cwd=root, capture_output=True, text=True, timeout=100, env=env)  # noqa: E731, S603
    first = run(seed)
    assert first.returncode == 0, first.stderr[-800:]
    assert run(code).returncode == 0
    key = next(p for p in tmp_path.iterdir() if p.name == desktop.KEY_FILE)
    from app.core.crypto import generate_key

    key.write_text(generate_key() + "\n", encoding="utf-8")
    again = run(code)
    assert again.returncode != 0 and "KeyFileError" in again.stderr


def test_the_market_moved_as_its_coins_did() -> None:
    def row(cap: float, change: float | None) -> MarketRow:
        return MarketRow("x", "X", "X", 1.0, cap, 1.0, change, None, None, None, None, None, None, None, None)

    assert research.market_move([row(100, 25.0)] * 50) == 25.0
    assert research.market_move([row(300, 0.0)] * 25 + [row(100, -50.0)] * 25) == -20.0
    assert research.market_move([row(100, 5.0)] * 20 + [row(100, None)] * 100) is None  # too few to speak for the market


def test_the_real_price_source_hides_a_failure_as_nothing() -> None:
    """Why `refresh` treats an empty answer as a failure."""
    from app.providers.base import ProviderError

    class Down:
        def klines(self, *_: object, **__: object) -> list[Candle]:
            raise ProviderError("down")

        def __getattr__(self, _: str) -> object:
            return self.klines

    assert paper.BinancePrices(Down()).candles("SOLUSDT", "1d", NOW - 3 * DAY, NOW) == []  # type: ignore[arg-type]


