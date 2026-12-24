# ruff: noqa: E501
"""«Ενημέρωση»: what is accepted as a newer version, what runs, and what never does."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import background
from app.api.updates import get_repo_factory
from app.core.db import utcnow
from app.models import Notification, ProviderSecret, User
from app.providers.updates_repo import NeedsKey, UpdatesError, UpdatesRepo, read_manifest
from app.services import jobs, updates
from tests.conftest import CSRF

TOKEN = "github_pat_" + "A1b2C3d4E5" * 5
FILE = b"MZ" + bytes(range(256)) * 4000


class Shelf:
    """The repository with the finished files."""

    def __init__(self) -> None:
        self.version, self.file, self.private = "99.0.0", FILE, False
        self.manifest: dict[str, Any] = {}
        self.seen: list[httpx.Request] = []
        self.status = 0

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.seen.append(r)
        if self.status:
            return httpx.Response(self.status, headers={"location": "https://elsewhere.example/x"})
        if self.private and r.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401 if "authorization" in r.headers else 404)
        name = r.url.path.removeprefix("/repos/G-Developerr/GoldSeeker-Updates/contents/")
        if name == "latest.json":
            m = {"version": self.version, "sha256": hashlib.sha256(FILE).hexdigest(), "size": len(FILE), "notes": ["Κάτι νέο"]}
            return httpx.Response(200, content=json.dumps(m | self.manifest))
        if name == f"GoldSeeker-Setup-{self.version}.exe":
            return httpx.Response(200, content=self.file)
        return httpx.Response(404)

    def make(self, token: str | None) -> UpdatesRepo:
        return UpdatesRepo("G-Developerr/GoldSeeker-Updates", token, httpx.MockTransport(self))


@pytest.fixture
def shelf(owner_client: TestClient) -> Shelf:
    s = Shelf()
    owner_client.app.dependency_overrides[get_repo_factory] = lambda: s.make  # type: ignore[attr-defined]
    return s


@pytest.fixture
def installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """As if the installer had put it on Windows."""
    monkeypatch.setattr(updates, "can_install", lambda: True)
    monkeypatch.setattr(updates, "work", updates.Work())
    monkeypatch.setattr(updates, "_next_look", None)
    background.current = background.Engine(tmp_path)
    try:
        yield tmp_path
    finally:
        background.current = None


def _owner(db: Session) -> User:
    return db.query(User).one()


def _press(db: Session, shelf: Shelf, code: int = 1) -> list[Path]:
    opened: list[Path] = []

    def opener(setup: Path, _: Path) -> int:
        assert updates.work.stage == "opening" and setup.read_bytes() == FILE
        opened.append(setup)
        return code

    updates.install(db, _owner(db), shelf.make, opener).join(20)
    return opened


def test_newer_is_a_number_not_a_word() -> None:
    assert updates.newer("0.36.0", "0.35.1") and updates.newer("0.100.0", "0.36.0") and updates.newer("1.0.0", "0.99.9")
    assert not updates.newer("0.36.0", "0.36.0") and not updates.newer("0.9.0", "0.36.0") and not updates.newer("x", "0.36.0")


@pytest.mark.parametrize("change", [{"version": "../1.0.0"}, {"version": "1.0"}, {"version": 1}, {"sha256": "zz"}, {"size": 0}, {"size": True},
                                    {"size": 10**10}, {"notes": "x"}])
def test_a_strange_catalogue_is_refused(change: dict[str, Any]) -> None:
    good = {"version": "1.0.0", "sha256": "a" * 64, "size": 5, "notes": ["α", 3, " "]}
    assert read_manifest(json.dumps(good).encode()).notes == ("α",)
    with pytest.raises(UpdatesError):
        read_manifest(json.dumps(good | change).encode())
    for raw in (b"", b"[]", b"null", b"\xff"):
        with pytest.raises(UpdatesError):
            read_manifest(raw)


def test_the_screen_knows_about_a_newer_version(owner_client: TestClient, shelf: Shelf, installed: Path) -> None:
    v = owner_client.get("/api/updates").json()
    assert v["new"] is None and v["checked_at"] is None and v["work"]["stage"] == "idle"
    v = owner_client.post("/api/updates/check", headers=CSRF).json()
    assert v["new"] == {"version": "99.0.0", "size": len(FILE), "notes": ["Κάτι νέο"]} and not v["needs_key"]
    shelf.version = v["current"]
    assert owner_client.post("/api/updates/check", headers=CSRF).json()["new"] is None
    shelf.version = "0.1.0"  # an old one is not an update
    assert owner_client.post("/api/updates/check", headers=CSRF).json()["new"] is None
    assert owner_client.post("/api/updates/install", headers=CSRF).status_code == 409


def test_private_needs_the_key_and_the_key_stays_here(owner_client: TestClient, shelf: Shelf, db: Session) -> None:
    shelf.private = True
    v = owner_client.post("/api/updates/check", headers=CSRF).json()
    assert v["needs_key"] and "κλειδί" in v["error"]
    assert owner_client.put("/api/updates/key", json={"token": "ghp_" + "a" * 40}, headers=CSRF).status_code == 400
    assert owner_client.put("/api/updates/key", json={"token": TOKEN + "x"}, headers=CSRF).status_code == 400
    assert db.get(ProviderSecret, updates.KEY) is None  # one that does not open it is not kept
    r = owner_client.put("/api/updates/key", json={"token": f" {TOKEN} "}, headers=CSRF)
    assert r.json()["has_key"] and not r.json()["needs_key"] and r.json()["new"]["version"] == "99.0.0" and TOKEN not in r.text
    assert {q.url.host for q in shelf.seen} == {"api.github.com"}
    assert not owner_client.delete("/api/updates/key", headers=CSRF).json()["has_key"]


def test_no_redirect_is_followed_with_the_key() -> None:
    s = Shelf()
    s.status = 302
    with pytest.raises(UpdatesError):
        s.make(TOKEN).latest()
    assert len(s.seen) == 1
    s.status = 404
    with pytest.raises(NeedsKey):
        s.make(TOKEN).latest()


def test_one_press_downloads_checks_and_opens(owner_client: TestClient, shelf: Shelf, installed: Path, db: Session) -> None:
    updates.look(db, shelf.make)
    (installed / "updates").mkdir()
    (installed / "updates" / "GoldSeeker-Setup-0.1.0.exe").write_bytes(b"old")
    opened = _press(db, shelf)
    assert [p.name for p in opened] == ["GoldSeeker-Setup-99.0.0.exe"]
    assert [p.name for p in (installed / "updates").iterdir()] == ["GoldSeeker-Setup-99.0.0.exe"]
    # The installer ended and this version is still here: nothing went in, and it can be asked again.
    assert updates.work.stage == "failed" and "δεν άλλαξε τίποτα" in (updates.work.error or "")
    asked = len(shelf.seen)
    assert _press(db, shelf) and len(shelf.seen) == asked  # already here and checked: not downloaded twice


@pytest.mark.parametrize("sent", [FILE[:-1], FILE + b"x", b"MZ" + bytes(len(FILE) - 2)])
def test_a_wrong_file_never_opens(owner_client: TestClient, shelf: Shelf, installed: Path, db: Session, sent: bytes) -> None:
    updates.look(db, shelf.make)
    shelf.file = sent
    assert _press(db, shelf) == []
    assert updates.work.stage == "failed" and list((installed / "updates").iterdir()) == []


def test_a_second_press_does_not_start_a_second_one(owner_client: TestClient, shelf: Shelf, installed: Path, db: Session) -> None:
    updates.look(db, shelf.make)
    assert updates.work.begin(1)
    with pytest.raises(updates.UpdateRefused, match="τρέχει ήδη"):
        updates.install(db, _owner(db), shelf.make, lambda *_: 0)


def test_only_where_the_installer_put_it(owner_client: TestClient, shelf: Shelf, db: Session) -> None:
    updates.look(db, shelf.make)
    assert sys.platform == "win32" or not updates.can_install()
    r = owner_client.post("/api/updates/install", headers=CSRF)
    assert r.status_code == 409 and "οδηγό" in r.json()["detail"]


def test_it_looks_by_itself_and_says_it_once(owner_client: TestClient, shelf: Shelf, installed: Path, db: Session) -> None:
    now = utcnow()
    assert updates.tick(db, now, factory=shelf.make) is True
    assert updates.tick(db, now + timedelta(minutes=50), factory=shelf.make) is jobs.SKIPPED
    assert updates.tick(db, now + timedelta(hours=7), factory=shelf.make) is True
    said = db.query(Notification).filter(Notification.dedup_key == "new_version:99.0.0").all()
    assert len(said) == 1 and said[0].link == "/health#upgrade"
    assert updates.work.stage == "idle" and not (installed / "updates").exists()  # nothing came by itself
    shelf.status = 500
    assert updates.tick(db, now + timedelta(hours=14), factory=shelf.make) is False
    assert updates.tick(db, now + timedelta(hours=14, minutes=31), factory=shelf.make) is False  # sooner after no answer


def test_without_the_desktop_app_nothing_is_asked(owner_client: TestClient, shelf: Shelf, db: Session) -> None:
    background.current = None
    assert updates.tick(db, factory=shelf.make) is jobs.SKIPPED and shelf.seen == []


def test_the_installer_does_not_get_what_the_app_set_for_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    given: dict[str, Any] = {}

    class Done:
        def __init__(self, command: list[str], **kw: Any) -> None:
            given.update(kw, command=command)

        def wait(self) -> int:
            return 0

    monkeypatch.setenv("GOLDSEEKER_ENCRYPTION_KEYS", "secret-of-this-run")
    monkeypatch.setattr(updates.subprocess, "Popen", Done)
    monkeypatch.setattr(updates.subprocess, "DETACHED_PROCESS", 8, raising=False)
    updates.open_installer(tmp_path / "GoldSeeker-Setup-9.0.0.exe", tmp_path)
    assert "secret-of-this-run" not in given["env"].values() and given["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert "/SILENT" in given["command"] and "/REOPEN=1" in given["command"]
