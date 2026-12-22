"""Desktop app: static dashboard serving and local setup helpers."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import desktop
from app.core.crypto import Cipher
from app.main import mount_frontend


@pytest.fixture
def web(tmp_path: Path) -> Path:
    root = tmp_path / "web"
    (root / "research").mkdir(parents=True)
    (root / "_next" / "static").mkdir(parents=True)
    (root / "index.html").write_text("<html>home</html>")
    (root / "research.html").write_text("<html>research</html>")
    (root / "research.txt").write_text("rsc payload")
    (root / "404.html").write_text("<html>not found</html>")
    (root / "_next" / "static" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("outside the web root")
    return root


@pytest.fixture
def web_client(web: Path) -> TestClient:
    app = FastAPI()

    @app.get("/api/ping")
    def ping() -> dict:
        return {"ok": True}

    mount_frontend(app, web)
    return TestClient(app)


def test_serves_pages_assets_and_payloads(web_client: TestClient) -> None:
    assert web_client.get("/").text == "<html>home</html>"
    assert web_client.get("/research").text == "<html>research</html>"
    assert web_client.get("/research/").text == "<html>research</html>"
    assert web_client.get("/research.txt").text == "rsc payload"
    assert web_client.get("/_next/static/app.js").status_code == 200
    assert web_client.head("/research").status_code == 200


def test_api_routes_win_and_unknown_api_is_json_404(web_client: TestClient) -> None:
    assert web_client.get("/api/ping").json() == {"ok": True}
    r = web_client.get("/api/nope")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_unknown_page_gets_404_page(web_client: TestClient) -> None:
    r = web_client.get("/no-such-page")
    assert r.status_code == 404 and "not found" in r.text


@pytest.mark.parametrize("path", ["/../secret.txt", "/..%2Fsecret.txt", "/research/../../secret.txt"])
def test_no_path_traversal(web_client: TestClient, path: str) -> None:
    r = web_client.get(path)
    assert "outside the web root" not in r.text


def test_missing_dashboard_build_fails_fast(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        mount_frontend(FastAPI(), tmp_path)


def test_key_is_created_once_and_reused(tmp_path: Path) -> None:
    key = desktop.ensure_key(tmp_path)
    assert Cipher.from_config(key)  # a valid 32-byte urlsafe key
    assert desktop.ensure_key(tmp_path) == key
    if sys.platform != "win32":
        assert (tmp_path / desktop.KEY_FILE).stat().st_mode & 0o077 == 0


def test_empty_key_file_is_an_error(tmp_path: Path) -> None:
    (tmp_path / desktop.KEY_FILE).write_text("")
    with pytest.raises(RuntimeError):
        desktop.ensure_key(tmp_path)


def test_data_dir_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GOLDSEEKER_DATA_DIR", str(tmp_path / "gs"))
    assert desktop.default_data_dir() == tmp_path / "gs"


def test_local_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for k in ("GOLDSEEKER_ENV", "GOLDSEEKER_DATABASE_URL", "GOLDSEEKER_COOKIE_SECURE",
              "GOLDSEEKER_CORS_ORIGINS", "GOLDSEEKER_FRONTEND_DIR", "GOLDSEEKER_ENCRYPTION_KEYS",
              "GOLDSEEKER_DESKTOP_DATA_DIR", "GOLDSEEKER_DESKTOP_PORT"):
        monkeypatch.setenv(k, "")  # restored (or removed) after the test
        monkeypatch.delenv(k)
    desktop.configure_environment(tmp_path, 8765, tmp_path / "web")
    assert os.environ["GOLDSEEKER_DATABASE_URL"].endswith("/goldseeker.db")
    assert os.environ["GOLDSEEKER_CORS_ORIGINS"] == "http://127.0.0.1:8765"
    assert os.environ["GOLDSEEKER_COOKIE_SECURE"] == "false"
    assert os.environ["GOLDSEEKER_ENCRYPTION_KEYS"] == (tmp_path / desktop.KEY_FILE).read_text().strip()


def test_migrations_build_a_fresh_database(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'gs.db').as_posix()}"
    desktop.migrate(url)
    desktop.migrate(url)  # idempotent on restart
    import sqlite3

    with sqlite3.connect(tmp_path / "gs.db") as con:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    assert {"users", "research_cycles", "signal_ledger"} <= tables
