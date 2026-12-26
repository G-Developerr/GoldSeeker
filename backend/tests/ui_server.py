# ruff: noqa: E501
"""The real app for the screen tests: made-up market, made-up owner, no network, a data folder that is thrown away.

    python tests/ui_server.py 8799     (from backend/, after the desktop build of frontend/)

Every outgoing request of the app ends in `_market`, so the screens are tried with the same figures each time
and nothing leaves the computer.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
DATA = Path(tempfile.mkdtemp(prefix="gs-ui-"))
os.environ["GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED"] = "false"
os.environ["GOLDSEEKER_BACKUP_DIR"] = str(DATA / "backups")

from app import desktop  # noqa: E402

desktop.configure_environment(DATA, PORT, desktop.web_dir())

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from tests.market_fakes import Coin, FakeMarket, default_coins  # noqa: E402

OWNER = {"username": "owner", "password": "Correct-Horse-9-Battery"}
RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>
<item><title>Solana outage under investigation</title><link>https://news.example/sol</link></item>
<item><title>Bitcoin ETF inflows continue</title><link>https://news.example/btc</link></item>
</channel></rss>"""

TOKEN = "0x" + "a" * 40
SECOND = RSS.replace(b"Bitcoin ETF inflows continue", b"Solana validators confirm outage, investigation under way").replace(b"Solana outage under investigation", b"Bank reportedly in talks to buy a custody firm").replace(b"news.example", b"second.example")
HACK = {"date": int(time.time()) - 200 * 86400, "name": "Bridge of the test", "amount": 2e8, "returnedFunds": None,
        "classification": "Access Control", "targetType": "Chain", "defillamaId": "7"}  # fmt: skip
LLAMA: dict[str, object] = {
    "/lite/protocols2": {"protocols": [{"defillamaId": "7", "name": "Sol", "geckoId": "sol", "tvl": 5e9, "tvlPrevWeek": 4.9e9, "tvlPrevMonth": 4e9}]},
    "/v2/chains": [], "/hacks": [HACK],
}  # fmt: skip
FAKE = FakeMarket([*default_coins(), *(Coin(f"C{i:02}", "pullback" if i % 3 else "uptrend") for i in range(30)), Coin("RUNR", change_24h=19.0)])


ORDER_ID = "00000000-0000-4000-8000-000000000001"
ODD_ID = "11111111-0000-4000-8000-0000000000dd"
ORDER_AT = int(time.time() * 1000) - 2 * 86_400_000


def _exchange(request: httpx.Request) -> httpx.Response:
    """Revolut X as its documentation describes it: one purchase, one order without its fee and one balance."""
    path = request.url.path.removeprefix("/api/1.0")
    if path == "/balances":
        return httpx.Response(200, json=[{"currency": "ADA", "available": "40", "reserved": "0", "total": "40"}])
    order = {"id": ORDER_ID, "client_order_id": ORDER_ID, "symbol": "ADA/EUR", "side": "buy", "type": "limit", "quantity": "40", "filled_quantity": "40",
             "leaves_quantity": "0", "filled_amount": "20", "average_fill_price": "0.5", "status": "filled", "created_date": ORDER_AT, "updated_date": ORDER_AT,
             "filled_date": ORDER_AT}  # fmt: skip
    odd = order | {"id": ODD_ID, "symbol": "DOT/EUR", "filled_quantity": "3", "filled_amount": "12", "average_fill_price": "4"}
    if path == "/orders/active":
        return httpx.Response(200, json={"data": [], "metadata": {"timestamp": 1}})
    if path == "/orders/historical":
        inside = int(request.url.params["start_date"]) <= ORDER_AT < int(request.url.params["end_date"])
        return httpx.Response(200, json={"data": [order, odd] if inside else [], "metadata": {"timestamp": 1}})
    if path == f"/orders/{ORDER_ID}":
        return httpx.Response(200, json={"data": order | {"total_fee": "0.02", "fee_currency": "EUR"}})
    if path == f"/orders/{ODD_ID}":
        return httpx.Response(200, json={"data": odd})
    return httpx.Response(404, json={"message": "not found"})


def _market(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host.endswith("llama.fi"):
        return httpx.Response(200, json=LLAMA.get(request.url.path, {"protocols": []}))
    if host in ("www.coindesk.com", "cointelegraph.com", "decrypt.co", "blog.ethereum.org"):
        return httpx.Response(200, content=SECOND if host == "decrypt.co" else RSS)
    if host == "api.ethplorer.io":
        return httpx.Response(200, json={"ETH": {"rawBalance": "1500000000000000000"}, "tokens": [
            {"tokenInfo": {"address": TOKEN, "decimals": "6"}, "rawBalance": "250000000"},
            {"tokenInfo": {"address": "0x" + "f" * 40, "decimals": "18"}, "rawBalance": "9" + "0" * 24}]})  # fmt: skip
    if host == "api.coingecko.com" and request.url.path.endswith("/coins/list"):
        return httpx.Response(200, json=[{"id": "c01", "platforms": {"ethereum": TOKEN}}])
    if host == "revx.revolut.com":
        return _exchange(request)
    return FAKE.handler(request)


def _no_network(_: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
    request.read()
    return _market(request)


httpx.HTTPTransport.handle_request = _no_network  # type: ignore[method-assign]


def _seed(send: Callable[..., httpx.Response]) -> None:
    from app.core.db import utcnow
    from app.core.timeutil import month_key, month_start_utc

    def ok(method: str, path: str, body: object = None) -> dict:
        r = send(method, path, json=body)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text[:300]}"
        return r.json()

    ok("POST", "/api/auth/setup", OWNER)
    draft = ok("PUT", "/api/finance/profile/draft", {
        "income": [{"label": "Δουλειά", "monthly_amount": "2000"}],
        "expenses": [{"label": "Σπίτι", "category": "housing", "monthly_amount": "600", "essential": True},
                     {"label": "Φαγητό", "category": "food", "monthly_amount": "200", "essential": True}],
        "liabilities": [], "available_cash": "3000", "emergency_savings": "50000", "existing_investments": "0",
        "crypto_holdings_value": "0", "objectives": {},
    })  # fmt: skip
    approval = {"version": draft["version"], "content_hash": draft["content_hash"]}
    ok("POST", "/api/finance/profile/approve", approval)
    now = utcnow()
    ok("POST", "/api/portfolio/transactions", {
        "kind": "buy", "symbol": "SOL", "coingecko_id": "sol", "quantity": "1", "price_eur": "90", "fee_eur": "0",
        "executed_at": (now - timedelta(days=3)).isoformat(),
    })  # fmt: skip
    ok("POST", "/api/research/run")
    ok("POST", "/api/watchlist", {"coingecko_id": "eth"})
    month = now
    for paid in ("780.40", "845"):  # the last two whole months
        month = month_start_utc(month_key(month)) - timedelta(days=1)
        ok("PUT", f"/api/finance/months/{month_key(month)}", {
            "income": "2000", "expenses": [{"label": "Σπίτι", "category": "housing", "amount": "600"},
                                            {"label": "Φαγητό", "category": "food", "amount": f"{float(paid) - 600:.2f}"}],
        })  # fmt: skip


def _race() -> dict[str, object]:
    from datetime import date

    from app.services import race

    days = [date.today() - timedelta(days=130 - i) for i in range(130)]
    points = [{"day": d.isoformat(), "slow": round(i * 0.05, 2), "rule": round(i * 0.09 - 4 + 3 * (i % 17) / 17, 2), "open": round(i * 0.07 - 5 + 4 * (i % 23) / 23, 2), "btc": round(12 * (i % 60) / 60 - 5, 2)} for i, d in enumerate(days)]
    trades = [{"symbol": "SOL", "entry": days[90].isoformat(), "exit": None, "score": 71, "return_pct": 4.2, "reason": None},
              {"symbol": "ADA", "entry": days[20].isoformat(), "exit": days[31].isoformat(), "score": 68, "return_pct": -9.4, "reason": "Stop"}]  # fmt: skip
    return {"race": {
        "version": race.VERSION, "start": days[0].isoformat(), "end": days[-1].isoformat(), "days": 130, "points": points,
        "slow": {"return_pct": 6.45, "drawdown_pct": 1.2, "trades": 14, "held": {"BTC": 9.3, "ETH": 4.1}, "invested_pct": 16.0},
        "rule": {"return_pct": 9.4, "drawdown_pct": 7.7, "trades": 1, "open": 1, "btc_above": True, "coins": 37},
        "open": {"return_pct": 6.1, "drawdown_pct": 9.8, "trades": 2, "open": 1, "coins": 37},
        "btc": {"return_pct": -3.2, "drawdown_pct": 17.0}, "rule_trades": trades, "open_trades": [*trades, {"symbol": "PEPE", "entry": days[12].isoformat(), "exit": days[19].isoformat(), "score": 77, "return_pct": 6.3, "reason": "Κινούμενο stop"}], "missing": ["KSM"],
    }}  # fmt: skip


def _truth(db: Session) -> dict[str, object]:
    """Four signals: one that won, one that lost, one still open and one nobody could measure."""
    from app.core.db import utcnow
    from app.models import ResearchCycle, SignalLedgerEntry

    cycle = db.query(ResearchCycle).first()
    assert cycle is not None
    known: dict[str, object] = {}
    results = {
        "SOL": {"state": "closed", "return_pct": 18.4, "btc_pct": 6.1, "worst_pct": -4.0, "best_pct": 27.9, "days": 33.0, "why": "trail"},
        "ADA": {"state": "closed", "return_pct": -9.7, "btc_pct": 1.2, "worst_pct": -9.4, "best_pct": 2.2, "days": 6.0, "why": "stop"},
        "ETH": {"state": "open", "return_pct": 3.3, "btc_pct": 2.0, "worst_pct": -2.0, "best_pct": 5.0, "days": 4.0, "why": None},
        "XRP": {"state": "unknown", "why": "candles_missing"},
    }
    for i, (symbol, r) in enumerate(results.items()):
        s = SignalLedgerEntry(cycle_id=cycle.id, created_at=utcnow() - timedelta(days=40 - i * 9), symbol=symbol, coingecko_id=symbol.lower(), status="POTENTIAL OPPORTUNITY",
                              price_eur_at_publication=100.0, price_retrieved_at=utcnow(), technical_score=70, thesis={}, engine_version="t")  # fmt: skip
        db.add(s)
        db.flush()
        known[str(s.id)] = r
    return {"truth": known}


def _by_itself(db: Session) -> None:
    """The stops of what was bought, and the pilot that turned one signal into a virtual position."""
    from sqlalchemy import select

    from app.core.db import utcnow
    from app.models import User
    from app.services import autopaper, guard, paper

    user = db.scalars(select(User)).one()
    src, close = paper.default_prices()
    guard.refresh(db, [user], src)
    paper.open_account(db, user, Decimal(1000), src)
    autopaper.switch(db, user, True, utcnow() - timedelta(hours=1))
    autopaper.run(db, user, src)
    close()


def _pictures() -> None:
    """The larger picture as if it had just been read: asking for it takes minutes on purpose."""
    from sqlalchemy import select

    from app.core.db import session_factory, utcnow
    from app.models import AssetAssessment, MarketPicture
    from app.services import landscape

    def network(name: str, coin: str | None, tvl: float, *change: float | None) -> dict[str, object]:
        t, v, f = change
        return {"name": name, "coin_id": coin, "tvl_usd": tvl, "tvl_7d_pct": 1.2, "tvl_30d_pct": t, "volume_30d_usd": tvl * 1.4 if v is not None else None,
                "volume_30d_pct": v, "fees_30d_usd": tvl / 90 if f is not None else None, "fees_30d_pct": f, "trend": landscape._trend(*change),
                "history": [tvl * (1 - (90 - i) / 900 * (1 if (t or 0) > 0 else -1)) for i in range(90)]}  # fmt: skip

    def sector(i: int, key: str) -> dict[str, object]:
        week = 9.5 - i * 1.4
        return {"key": key, "coins": 40 - i, "cap_eur": 9e10 / (i + 1), "change_24h_pct": week / 5, "change_7d_pct": week, "change_30d_pct": -week * 2,
                "median_7d_pct": week, "rising_7d": max(1, 30 - i * 2), "counted_7d": 40 - i,
                "best": [{"id": "sol", "symbol": "SOL", "change_30d_pct": 21.4}, {"id": "zz", "symbol": "ZZ", "change_30d_pct": 9.0}]}  # fmt: skip

    ratio = [0.030 + 0.00002 * i for i in range(180)]
    with session_factory()() as db:
        sol = db.scalars(select(AssetAssessment).where(AssetAssessment.coingecko_id == "sol")).first()
        mark = landscape.price_usd(db, sol) if sol else None
        data = {
            "networks": [network("Ethereum", "eth", 3.2e10, 8.0, 12.0, 6.1), network("Solana", "sol", 4e9, -14.0, -22.7, -31.1),
                         network("Base", "eth", 3.9e9, 6.0, -3.0, 2.0), network("Tron", None, 3.8e9, None, 4.0, None)],
            "sectors": [sector(i, k) for i, k in enumerate(list(landscape.SECTORS)[:-1])],
            "eth_btc": {"ratio": ratio[-1], "above_ema200": True, "change_7d_pct": 0.4, "change_30d_pct": 1.8, "change_90d_pct": -5.5,
                        "low_1y": 0.0258, "high_1y": 0.0352, "history": ratio},
            "futures": {"SOL": {"kraken": {"mark_usd": mark, "funding_8h_pct": 0.041, "open_usd": 8.1e7},
                                "binance": {"mark_usd": mark, "funding_8h_pct": 0.035, "open_usd": None}}} if mark else {},
        }  # fmt: skip
        data |= _race() | _truth(db)
        for key, value in data.items():
            db.add(MarketPicture(key=key, data=value, retrieved_at=utcnow(), attempted_at=utcnow()))
        db.commit()
    with session_factory()() as db:
        _by_itself(db)


def prepare() -> FastAPI:
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app
    from app.providers import revolut_x
    from app.services import monthly_plan

    monthly_plan.COINS = (("BTC", "btc"), ("ETH", "eth"))  # the made-up market's own ids
    revolut_x.PER_SECOND, revolut_x.PER_MINUTE = 1000.0, 10**6  # nobody to be polite to here
    desktop.migrate(get_settings().database_url)
    with TestClient(create_app(), base_url=f"http://127.0.0.1:{PORT}", headers={"X-GoldSeeker-CSRF": "1"}) as c:
        _seed(c.request)
    _pictures()
    return create_app()


def main() -> None:
    import uvicorn

    app = prepare()
    print(f"Screens for the tests: http://127.0.0.1:{PORT} ({DATA})", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
