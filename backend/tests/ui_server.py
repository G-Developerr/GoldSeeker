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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
DATA = Path(tempfile.mkdtemp(prefix="gs-ui-"))
os.environ["GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED"] = "false"
os.environ["GOLDSEEKER_BACKUP_DIR"] = str(DATA / "backups")

from app import desktop  # noqa: E402

desktop.configure_environment(DATA, PORT, desktop.web_dir())

import httpx  # noqa: E402

from tests.market_fakes import Coin, FakeMarket, default_coins  # noqa: E402

OWNER = {"username": "owner", "password": "Correct-Horse-9-Battery"}
RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>
<item><title>Solana outage under investigation</title><link>https://news.example/sol</link></item>
<item><title>Bitcoin ETF inflows continue</title><link>https://news.example/btc</link></item>
</channel></rss>"""

HACK = {"date": int(time.time()) - 200 * 86400, "name": "Bridge of the test", "amount": 2e8, "returnedFunds": None,
        "classification": "Access Control", "targetType": "Chain", "defillamaId": "7"}  # fmt: skip
LLAMA: dict[str, object] = {
    "/lite/protocols2": {"protocols": [{"defillamaId": "7", "name": "Sol", "geckoId": "sol", "tvl": 5e9, "tvlPrevWeek": 4.9e9, "tvlPrevMonth": 4e9}]},
    "/v2/chains": [], "/hacks": [HACK],
}  # fmt: skip
FAKE = FakeMarket([*default_coins(), *(Coin(f"C{i:02}", "pullback" if i % 3 else "uptrend") for i in range(30))])


def _market(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host.endswith("llama.fi"):
        return httpx.Response(200, json=LLAMA.get(request.url.path, {"protocols": []}))
    if host in ("www.coindesk.com", "cointelegraph.com", "decrypt.co", "blog.ethereum.org"):
        return httpx.Response(200, content=RSS)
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


def main() -> None:
    import uvicorn
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app

    desktop.migrate(get_settings().database_url)
    with TestClient(create_app(), base_url=f"http://127.0.0.1:{PORT}", headers={"X-GoldSeeker-CSRF": "1"}) as c:
        _seed(c.request)
    print(f"Screens for the tests: http://127.0.0.1:{PORT} ({DATA})", flush=True)
    uvicorn.run(create_app(), host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
