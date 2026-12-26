# ruff: noqa: E501
"""The program that runs inside the phone (phone/) is made of the computer's own code: what must agree between them."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.db import Base
from app.main import create_app
from app.services.phone_app import allowed
from app.services.phone_data import KINDS, LEFT_OUT

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "phone"))

# Keys, passwords, money with others, the computer itself, and work too long for a phone: only on the computer.
# A new write route must be put here or in phone_app.ALLOWED, on purpose.
ON_COMPUTER = {
    "/api/agent/claude-key", "/api/agent/settings", "/api/auth/login", "/api/auth/logout", "/api/auth/password", "/api/auth/sessions/revoke-others",
    "/api/auth/sessions/{session_id}/revoke", "/api/auth/setup", "/api/auth/totp/begin", "/api/auth/totp/confirm", "/api/auth/totp/disable", "/api/desktop",
    "/api/desktop/quit", "/api/improvements/refresh", "/api/improvements/token",
    "/api/improvements/{request_id}/sent", "/api/learning/backtests", "/api/notifications/channels/email", "/api/notifications/channels/telegram",
    "/api/notifications/channels/{channel}", "/api/notifications/channels/{channel}/test", "/api/phone/answer", "/api/phone/off", "/api/phone/on",
    "/api/phone/sync", "/api/privacy/delete-financial-data", "/api/push/devices", "/api/push/devices/{device_id}", "/api/remote/off", "/api/remote/on",
    "/api/revolut-x", "/api/revolut-x/accept", "/api/revolut-x/auto", "/api/revolut-x/ignore", "/api/revolut-x/key", "/api/revolut-x/read", "/api/revolut-x/start",
    "/api/spend/budgets", "/api/spend/budgets/{provider_key}", "/api/spend/requests/{request_id}/decision", "/api/system/backups", "/api/system/backups/config",
    "/api/system/backups/drill", "/api/system/backups/restore", "/api/system/backups/upload", "/api/system/recovery-key", "/api/system/selftest",
    "/api/updates/check", "/api/updates/install", "/api/updates/key",
}  # fmt: skip


def test_every_write_is_placed_on_purpose() -> None:
    blocked = set()
    for path, methods in create_app().openapi()["paths"].items():
        for method in methods:
            if method not in ("get", "head") and not allowed(method.upper(), re.sub(r"\{[^}]+\}", "1", path)):
                blocked.add(path)
    assert blocked == ON_COMPUTER


# Written by the app itself on each device: scans, prices, results, Rule #1. What the owner writes is in phone_data.KINDS.
# A new table must be put here, in KINDS or in LEFT_OUT, on purpose: otherwise what the owner writes in it on the phone is
# lost when the computer's next copy arrives.
BY_ITSELF = {
    "asset_assessments", "asset_fundamentals", "asset_price_history", "asset_sparklines", "backtest_runs", "daily_reports", "market_pictures", "news_items",
    "paper_snapshots", "portfolio_snapshots", "provider_budgets", "provider_status", "research_cycles", "signal_ledger", "signal_outcomes", "spend_ledger",
    "spend_requests", "supply_snapshots", "users", "weekly_reviews",
}  # fmt: skip


def test_every_table_is_placed_on_purpose() -> None:
    assert set(Base.metadata.tables) == BY_ITSELF | set(KINDS) | LEFT_OUT
    assert not BY_ITSELF & set(KINDS) and not BY_ITSELF & LEFT_OUT and not set(KINDS) & LEFT_OUT


def test_spending_and_keys_never_open_on_a_phone(owner_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "emscripten")
    r = owner_client.post("/api/spend/budgets", json={"provider_key": "anthropic", "monthly_limit_eur": "5"})
    assert r.status_code == 403 and "μόνο στον υπολογιστή" in r.json()["detail"]


def test_the_public_copy_has_what_the_app_reads() -> None:
    import mirror

    from app.providers import futures, listings, rss

    feeds = {f.base_url + f.path for f in rss.FEEDS}
    assert feeds <= set(mirror.SOURCES)
    read = "".join(Path(m.__file__).read_text("utf-8") for m in (futures, listings))
    for url in set(mirror.SOURCES) - feeds:
        assert url.split("//")[1].split("/")[0] in read
        assert url.split("?")[0].rsplit("/", 1)[1] in read


def test_both_engines_load_the_same_packages() -> None:
    import build

    listed = re.search(r"const PACKAGES = \[([^\]]+)\]", (ROOT / "phone" / "worker.js").read_text("utf-8"))
    assert listed and re.findall(r'"([\w-]+)"', listed[1]) == build.PACKAGES


def test_only_the_program_goes_in() -> None:
    import io
    import zipfile

    import build

    names = zipfile.ZipFile(io.BytesIO(build.program())).namelist()
    assert "src/app/main.py" in names and "lib/pyotp/__init__.py" in names
    assert not [n for n in names if re.search(r"\.(env|db|key|pem|gsbk|sqlite3?)$|tests?/", n)]
