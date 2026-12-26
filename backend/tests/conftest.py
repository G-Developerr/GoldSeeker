from __future__ import annotations

import os

from app.core.crypto import generate_key

os.environ.setdefault("GOLDSEEKER_ENV", "test")
os.environ["GOLDSEEKER_ENCRYPTION_KEYS"] = generate_key()
os.environ.setdefault("GOLDSEEKER_DATABASE_URL", "sqlite://")
os.environ["GOLDSEEKER_COOKIE_SECURE"] = "false"
os.environ["GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED"] = "false"
os.environ["GOLDSEEKER_RESEARCH_ENRICH_AFTER_CYCLE"] = "false"  # no real network in tests
import tempfile  # noqa: E402

os.environ["GOLDSEEKER_BACKUP_DIR"] = tempfile.mkdtemp(prefix="gs-test-backups-")

from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.api.deps import auth_rate_limit, secret_rate_limit  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.crypto import reset_cipher  # noqa: E402
from app.core.db import Base, configure_engine, session_factory  # noqa: E402
from app.services import automation, events, guard, live_prices, pulse, revolut_link  # noqa: E402
from tests.phone_sides import hub, make, pair, pc  # noqa: E402, F401 - the two devices of the phone's tests

OWNER = {"username": "owner", "password": "Correct-Horse-9-Battery"}
CSRF = {"X-GoldSeeker-CSRF": "1"}


@pytest.fixture(autouse=True)
def _no_events(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real calendar would make tests pass or fail by the day they run. A calendar test asks for it."""
    monkeypatch.setattr(events, "scheduled", lambda year: [])


@pytest.fixture(autouse=True)
def _fresh_db() -> Iterator[None]:
    get_settings.cache_clear()
    reset_cipher()
    engine = configure_engine(get_settings().database_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    auth_rate_limit.reset()
    secret_rate_limit.reset()
    live_prices.reset()
    pulse.reset()
    guard.reset()
    revolut_link.reset()
    automation._last_patience = None
    automation._last_prices = automation._last_pulse = automation._last_guard = None
    import shutil
    from pathlib import Path

    backup_dir = Path(os.environ["GOLDSEEKER_BACKUP_DIR"])
    shutil.rmtree(backup_dir, ignore_errors=True)  # each test starts without backup files
    backup_dir.mkdir()
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def db() -> Iterator[Session]:
    s = session_factory()()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app()) as c:
        c.headers.update(CSRF)
        yield c


@pytest.fixture
def owner_client(client: TestClient) -> TestClient:
    r = client.post("/api/auth/setup", json=OWNER)
    assert r.status_code == 200, r.text
    return client
