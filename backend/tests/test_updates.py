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

from app import background, parts
from app.api.updates import get_repo_factory
from app.core.db import utcnow
from app.models import Notification, ProviderSecret, User
from app.providers.updates_repo import NeedsKey, UpdatesError, UpdatesRepo, read_manifest
from app.services import jobs, updates
from tests.conftest import CSRF

TOKEN = "github_pat_" + "A1b2C3d4E5" * 5
FILE = b"MZ" + bytes(range(256)) * 4000
PARTS = b"PK" + bytes(range(256)) * 300
BASE = "b" * 64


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
        if name == f"GoldSeeker-App-{self.manifest.get('app', {}).get('version')}.zip":
            return httpx.Response(200, content=PARTS)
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
    assert read_manifest(json.dumps(good).encode()).setup.notes == ("α",)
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
    assert updates.tick(db, now + timedelta(minutes=8), factory=shelf.make) is jobs.SKIPPED
    assert updates.tick(db, now + timedelta(hours=7), factory=shelf.make) is True
    said = db.query(Notification).filter(Notification.dedup_key == "new_version:99.0.0").all()
    assert len(said) == 1 and said[0].link == "/health#upgrade"
    assert updates.work.stage == "idle" and not (installed / "updates").exists()  # nothing came by itself
    shelf.status = 500
    assert updates.tick(db, now + timedelta(hours=14), factory=shelf.make) is False
    assert updates.tick(db, now + timedelta(hours=14, minutes=6), factory=shelf.make) is False  # sooner after no answer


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


# ---------------------------------------------------------------- inside the app


def _app(**change: Any) -> dict[str, Any]:
    return {"app": {"version": "99.0.1", "sha256": hashlib.sha256(PARTS).hexdigest(), "size": len(PARTS), "notes": ["Μέσα"], "base": BASE} | change}


@pytest.fixture
def inside(installed: Path, shelf: Shelf, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The built app, with the steps of app/parts.py written down instead of done."""
    did: list[str] = []
    monkeypatch.setattr(updates, "can_install", lambda: False)  # a Mac, Linux or the plain folder
    monkeypatch.setattr(updates, "LET_THE_PAGE_KNOW_S", 0)
    monkeypatch.setattr(parts, "program", lambda: {"base": BASE, "version": "0.1.0"})
    monkeypatch.setattr(parts, "unpack", lambda f, d, v: did.append(f"unpack {v} {f.read_bytes() == PARTS}") or d / v)
    monkeypatch.setattr(parts, "check", lambda f, d: did.append(f"check {updates.work.stage}"))
    monkeypatch.setattr(parts, "activate", lambda d, v, f, s: did.append(f"activate {v} {s == hashlib.sha256(PARTS).hexdigest()}"))
    shelf.manifest = _app()
    return did


def test_only_the_parts_come_and_nothing_closes(owner_client: TestClient, shelf: Shelf, inside: list[str], db: Session) -> None:
    v = owner_client.post("/api/updates/check", headers=CSRF).json()
    assert v["new"] == {"version": "99.0.1", "size": len(PARTS), "notes": ["Μέσα"]} and v["in_app"] and v["can_install"]
    assert _press(db, shelf) == []  # no installer
    assert inside == ["unpack 99.0.1 True", "check checking", "activate 99.0.1 True"]
    engine = background.current
    assert engine and engine.again and engine.stopping.is_set() and updates.work.stage == "restarting"
    assert not any(r.url.path.endswith(".exe") for r in shelf.seen)


def test_a_version_that_fails_its_check_changes_nothing(owner_client: TestClient, shelf: Shelf, inside: list[str], db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    def check(*_: object) -> None:
        raise parts.PartsError("δεν άνοιξε σωστά")

    monkeypatch.setattr(parts, "check", check)
    updates.look(db, shelf.make)
    _press(db, shelf)
    assert background.current and not background.current.stopping.is_set() and inside == ["unpack 99.0.1 True"]
    assert updates.work.view()["stage"] == "failed" and updates.work.error == "δεν άνοιξε σωστά"
    monkeypatch.setattr(parts, "check", lambda *_: (_ for _ in ()).throw(OSError("full")))
    _press(db, shelf)
    assert "χώρος" in str(updates.work.error)


@pytest.mark.parametrize("change", [{"base": "c" * 64}, {"base": None}, {"sha256": "x"}, {"size": 0}, {"version": "../1"}])
def test_for_another_program_the_installer_is_needed(owner_client: TestClient, shelf: Shelf, inside: list[str], change: dict[str, Any]) -> None:
    shelf.manifest = _app(**change)
    v = owner_client.post("/api/updates/check", headers=CSRF).json()
    assert v["new"]["version"] == "99.0.0" and not v["in_app"] and not v["can_install"]
    assert owner_client.post("/api/updates/install", headers=CSRF).status_code == 409


def test_a_version_that_was_given_up_is_not_offered_again(owner_client: TestClient, shelf: Shelf, inside: list[str], db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parts, "refused", lambda _d: "99.0.1")
    v = owner_client.post("/api/updates/check", headers=CSRF).json()
    assert v["new"] is None and v["refused"] == "99.0.1" and "δεν άνοιξε σωστά" in v["error"]
    assert owner_client.post("/api/updates/install", headers=CSRF).status_code == 409
    assert updates.tick(db, factory=shelf.make) is True
    assert not db.query(Notification).filter(Notification.dedup_key.like("new_version:%")).count()


def test_what_an_older_version_had_kept_is_left_aside(owner_client: TestClient, shelf: Shelf, inside: list[str], db: Session) -> None:
    from app.services import app_settings

    app_settings.set_setting(db, updates.KEY, {"latest": {"version": "99.0.0", "file": "x", "sha256": "a", "size": 1, "notes": []}, "at": None})
    db.commit()
    assert owner_client.get("/api/updates").json()["new"] is None


def test_only_this_computer_may_stand_in_for_github(monkeypatch: pytest.MonkeyPatch) -> None:
    for given, used in (("http://127.0.0.1:8796", "http://127.0.0.1:8796"), ("https://evil.example", "https://api.github.com"),
                        ("http://127.0.0.1:80@evil.example", "https://api.github.com"), ("http://127.0.0.1.evil.example:80", "https://api.github.com")):
        monkeypatch.setenv("GOLDSEEKER_UPDATES_API", given)
        repo = UpdatesRepo("a/b")
        assert str(repo.http.base_url).rstrip("/") == used
        repo.close()


def test_the_page_says_what_just_went_in(owner_client: TestClient, shelf: Shelf, inside: list[str], db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    updates.look(db, shelf.make)
    assert owner_client.get("/api/updates").json()["just_in"] is None
    monkeypatch.setattr(parts, "just_in", lambda _d, _v: True)
    assert owner_client.get("/api/updates").json()["just_in"]["notes"] == []  # those belong to another version
    monkeypatch.setattr(updates, "running", lambda: "99.0.1")
    v = owner_client.get("/api/updates").json()
    assert v["just_in"] == {"version": "99.0.1", "notes": ["Μέσα"]}


def test_a_version_that_is_being_tested_is_said_and_never_offered(owner_client: TestClient, shelf: Shelf, inside: list[str], db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "running", lambda: "99.0.1")
    now = utcnow()

    def seen(version: Any, since: Any) -> dict[str, Any]:
        shelf.manifest = _app() | {"coming": {"version": version, "since": since}}
        return owner_client.post("/api/updates/check", headers=CSRF).json()

    v = seen("99.0.2", now.isoformat())
    assert v["coming"] == "99.0.2" and v["new"] is None and v["checked_at"]
    assert "99.0.2 δοκιμάζεται" in owner_client.post("/api/agent/chat", json={"message": "έχω την τελευταία έκδοση;"}, headers=CSRF).json()["answer"]["content"]
    assert seen("99.0.1", now.isoformat())["coming"] is None  # it is this one
    assert seen("99.0.2", (now - timedelta(days=1)).isoformat())["coming"] is None  # never came out
    for version, since in (("<b>", now.isoformat()), ("99.0.2", "soon"), ("99.0.2", "2026-12-25T10:00:00"), (5, None)):
        assert seen(version, since)["coming"] is None
