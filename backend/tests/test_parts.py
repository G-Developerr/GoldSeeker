# ruff: noqa: E501
"""Updates inside the app: what is unpacked, which version opens, and how the one before it comes back."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import time
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app import background, desktop, parts, upgrade
from app.core.db import sqlite_url

GOOD = {"app/desktop.py": b"x = 1\n", "web/index.html": b"GoldSeeker", "alembic/env.py": b"", "icons/goldseeker.png": b"p"}
BASE = "b" * 64


def _zip(files: dict[str, bytes], path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


@pytest.fixture(scope="module")
def launcher() -> ModuleType:
    file = Path(__file__).resolve().parents[2] / "desktop" / "launcher.py"
    if not file.is_file():
        pytest.skip("only the backend is here")
    spec = importlib.util.spec_from_file_location("gs_launcher", file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _put(data: Path, version: str) -> Path:
    file = _zip(GOOD, data / "came.zip")
    folder = parts.unpack(file, data, version)
    parts.activate(data, version, file, hashlib.sha256(file.read_bytes()).hexdigest())
    return folder


@pytest.fixture
def program(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(parts, "program", lambda: {"base": BASE, "version": "0.37.0"})
    return {"base": BASE, "version": "0.37.0"}


def _as(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    monkeypatch.setattr(parts, "running_from", lambda: folder.resolve())


@pytest.mark.parametrize("name", ["../app/x.py", "app/../../x.py", "/app/x.py", "other/x.py", "x.py", "app\\..\\x.py", "C:/x.py", "app/a:b", "app/nul\x01"])
def test_a_strange_name_is_refused(tmp_path: Path, name: str) -> None:
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        for n, d in {**GOOD, name: b"x"}.items():
            z.writestr(n, d)
    (tmp_path / "a.zip").write_bytes(raw.getvalue())
    with pytest.raises(parts.PartsError):
        parts.unpack(tmp_path / "a.zip", tmp_path, "1.0.0")
    assert not (tmp_path / "app" / "1.0.0").exists() and not (tmp_path / "app" / "1.0.0.part").exists()


def test_half_a_version_never_gets_its_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for files in ({"app/desktop.py": b""}, {"web/index.html": b""}):
        with pytest.raises(parts.PartsError, match="ολόκληρο"):
            parts.unpack(_zip(files, tmp_path / "a.zip"), tmp_path, "1.0.0")
    (tmp_path / "a.zip").write_bytes(b"not a zip")
    with pytest.raises(parts.PartsError, match="διαβάζεται"):
        parts.unpack(tmp_path / "a.zip", tmp_path, "1.0.0")
    with pytest.raises(parts.PartsError, match="αριθμό"):
        parts.unpack(tmp_path / "a.zip", tmp_path, "../1")
    monkeypatch.setattr(parts, "MOST_BYTES", 5)
    with pytest.raises(parts.PartsError):
        parts.unpack(_zip(GOOD, tmp_path / "a.zip"), tmp_path, "1.0.0")
    assert not (tmp_path / "app" / "1.0.0").exists()


def test_a_folder_that_an_antivirus_reads_gets_its_name_later(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parts.time, "sleep", lambda _s: None)
    tried = []

    def do() -> None:
        tried.append(1)
        if len(tried) < 20:
            raise PermissionError

    parts._when_free(do)
    assert len(tried) == 20
    with pytest.raises(PermissionError):
        parts._when_free(lambda: (_ for _ in ()).throw(PermissionError()), patience_s=0)


def test_a_new_version_is_on_trial_until_it_opens(tmp_path: Path, launcher: ModuleType, program: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "app"
    assert launcher.choose(home, program, True) is None  # nothing came yet: the one inside the program
    one = _put(tmp_path, "0.37.1")
    assert launcher.choose(home, program, True) == one and parts.state(tmp_path)["tries"] == 1
    _as(monkeypatch, one)
    parts.mark_restart(tmp_path)
    assert parts.on_trial(tmp_path) and parts.restarting(tmp_path) is not None
    parts.confirm(tmp_path)
    assert not parts.on_trial(tmp_path) and parts.restarting(tmp_path) is None

    two = _put(tmp_path, "0.37.2")
    assert parts.state(tmp_path)["previous"] == "0.37.1"
    assert launcher.choose(home, program, False) == two and parts.state(tmp_path)["tries"] == 0  # a window does not count
    assert [launcher.choose(home, program, True) for _ in range(3)] == [two, two, one]
    now = parts.state(tmp_path)
    assert parts.refused(tmp_path) == "0.37.2" and now["confirmed"] and now["version"] == "0.37.1"
    assert parts.undo_since(tmp_path) is not None and parts.undo_since(tmp_path) is None  # asked once

    assert not parts.just_in(tmp_path, "0.37.1")  # it came back, it is not news

    three = _put(tmp_path, "0.37.3")
    assert not parts.just_in(tmp_path, "0.37.3")
    _as(monkeypatch, three)
    parts.confirm(tmp_path)
    assert parts.refused(tmp_path) is None
    assert parts.just_in(tmp_path, "0.37.3") and not parts.just_in(tmp_path, "0.37.4")
    monkeypatch.setattr(parts, "SAY_IT_S", 0)
    assert not parts.just_in(tmp_path, "0.37.3")
    assert sorted(p.name for p in home.iterdir()) == ["0.37.1", "0.37.1.zip", "0.37.3", "0.37.3.zip", "state.json"]


def test_a_newer_or_another_program_opens_its_own_version(tmp_path: Path, launcher: ModuleType, program: dict[str, Any]) -> None:
    _put(tmp_path, "0.37.1")
    assert launcher.choose(tmp_path / "app", {"base": BASE, "version": "0.37.1"}, True) is None
    assert launcher.choose(tmp_path / "app", {"base": "c" * 64, "version": "0.37.0"}, True) is None
    for raw in ("", "[]", "{", json.dumps({"version": "../../x", "base": BASE}), json.dumps({"version": 5, "base": BASE})):
        (tmp_path / "app" / "state.json").write_text(raw, encoding="utf-8")
        assert launcher.choose(tmp_path / "app", program, True) is None


def test_a_version_that_lost_a_file_is_made_again(tmp_path: Path, launcher: ModuleType, program: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _put(tmp_path, "0.37.1")
    _as(monkeypatch, folder)
    parts.confirm(tmp_path)
    (folder / "web" / "index.html").unlink()
    assert launcher.choose(tmp_path / "app", program, True) == folder
    assert (folder / "web" / "index.html").read_bytes() == b"GoldSeeker"
    shutil.rmtree(folder)
    (tmp_path / "app" / "0.37.1.zip").write_bytes(b"changed")  # not what came: it is not trusted
    assert launcher.choose(tmp_path / "app", program, True) is None and parts.refused(tmp_path) == "0.37.1"


def test_the_launcher_and_the_app_agree_on_the_folder(launcher: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GOLDSEEKER_DATA_DIR", raising=False)
    assert launcher.data_dir() == desktop.default_data_dir()
    monkeypatch.setenv("GOLDSEEKER_DATA_DIR", str(tmp_path))
    assert launcher.data_dir() == desktop.default_data_dir() == tmp_path


def test_a_version_that_does_not_pass_its_check_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = parts.unpack(_zip(GOOD, tmp_path / "a.zip"), tmp_path, "1.0.0")
    given: dict[str, Any] = {}

    class Done:
        returncode = 1

    def run(command: list[str], **kw: Any) -> Done:
        given.update(kw, command=command)
        return Done()

    monkeypatch.setenv("GOLDSEEKER_ENCRYPTION_KEYS", "secret-of-this-run")
    monkeypatch.setattr(parts.subprocess, "run", run)
    with pytest.raises(parts.PartsError, match="δεν την έβαλα"):
        parts.check(folder, tmp_path)
    assert not folder.exists() and given["command"][-2:] == ["--check", str(folder)]
    assert "secret-of-this-run" not in given["env"].values()


def test_the_database_goes_back_with_the_version(tmp_path: Path, program: dict[str, Any], launcher: ModuleType) -> None:
    file = tmp_path / desktop.DB_FILE
    cfg = desktop.alembic_config(sqlite_url(file))
    upgrade.upgrade(file, cfg)

    def run(sql: str) -> list[Any]:
        con = sqlite3.connect(file)
        try:
            rows = con.execute(sql).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    [(head,)] = run("SELECT version_num FROM alembic_version")
    run("CREATE TABLE mine (a)")
    run("INSERT INTO mine VALUES (7)")
    _put(tmp_path, "0.37.1")
    upgrade._keep_copy(file, head)
    run("UPDATE alembic_version SET version_num = 'from_the_future'")
    with pytest.raises(upgrade.StartError):  # not after a version that opened: that data may be new
        upgrade.upgrade(file, cfg)
    launcher.give_up(tmp_path / "app", parts.state(tmp_path))
    upgrade.upgrade(file, cfg)
    assert run("SELECT version_num FROM alembic_version") == [(head,)] and run("SELECT a FROM mine") == [(7,)]
    assert any("unfinished" in c.name for c in upgrade.copies(tmp_path))  # put aside, not thrown away


class Window:
    def __init__(self) -> None:
        self.titles: list[str] = []
        self.loaded: list[str] = []
        self.ran: list[str] = []

    def set_title(self, t: str) -> None:
        self.titles.append(t)

    def load_url(self, u: str) -> None:
        self.loaded.append(u)

    def run_js(self, s: str) -> None:
        self.ran.append(s)


@pytest.mark.parametrize("moved", [False, True])
def test_the_window_stays_while_the_version_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: bool) -> None:
    w, tick = Window(), 0
    port = 9001 if moved else 9000

    def in_use(_: int) -> bool:
        nonlocal tick
        tick += 1
        if tick == 3:
            parts.mark_restart(tmp_path)
        if tick == 20:
            (tmp_path / "app" / parts.MARK).unlink()
        return tick < 3 or 20 <= tick < 30

    monkeypatch.setattr(desktop, "port_in_use", in_use)
    monkeypatch.setattr(desktop, "is_goldseeker", lambda _p: True)
    monkeypatch.setattr(background, "read_control", lambda _d: {"version": "0.37.0", "port": 9000} if tick < 3 else None if tick < 20 else {"version": "0.37.1", "port": port})
    monkeypatch.setattr(background, "start_engine", lambda *_: pytest.fail("not needed"))
    desktop.follow_engine(w, tmp_path, 9000, "0.37.0", tick_s=0)
    assert tick == 32 and w.titles == ["GoldSeeker 0.37.1"]  # and closes only when the engine really stopped
    assert w.loaded == (["http://127.0.0.1:9001/"] if moved else []) and len(w.ran) == (0 if moved else 1)


def test_the_window_starts_the_engine_when_nobody_did(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Path] = []
    parts.mark_restart(tmp_path)
    mark = tmp_path / "app" / parts.MARK
    os.utime(mark, (time.time() - 100, time.time() - 100))

    def start(d: Path) -> None:
        started.append(d)
        mark.unlink()

    monkeypatch.setattr(desktop, "port_in_use", lambda _p: False)
    monkeypatch.setattr(background, "read_control", lambda _d: None)
    monkeypatch.setattr(background, "start_engine", start)
    desktop.follow_engine(Window(), tmp_path, 9000, "0.37.0", tick_s=0)
    assert started == [tmp_path]


def test_a_change_that_never_ends_does_not_keep_the_window(tmp_path: Path) -> None:
    parts.mark_restart(tmp_path)
    for off in (-parts.MARK_S - 1, 3600):  # the second: the clock was set back an hour
        at = time.time() + off
        os.utime(tmp_path / "app" / parts.MARK, (at, at))
        assert parts.restarting(tmp_path) is None


def test_the_new_version_is_tried_on_a_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real `--check`, on this source: the database and the key of the owner stay as they are."""
    from app.core import config, db

    for name in list(os.environ):
        if name.startswith("GOLDSEEKER_"):
            monkeypatch.delenv(name)
    web = tmp_path / "web"
    web.mkdir()
    for page in ("index.html", "login.html", "404.html"):
        (web / page).write_text("GoldSeeker", encoding="utf-8")
    monkeypatch.setattr(desktop, "web_dir", lambda: web)
    asked: list[str] = []

    async def answers(version: str) -> None:
        asked.append(f"{version} {os.environ['GOLDSEEKER_DATABASE_URL']} {os.environ['GOLDSEEKER_RESEARCH_SCHEDULER_ENABLED']}")

    monkeypatch.setattr(desktop, "_answers_inside", answers)  # the frozen app is asked for real in desktop/inapp_test.py
    monkeypatch.setattr(db, "get_engine", lambda: contextlib.nullcontext())  # not the engine of the tests
    desktop.ensure_key(tmp_path)
    file = tmp_path / desktop.DB_FILE
    upgrade.upgrade(file, desktop.alembic_config(sqlite_url(file)))
    before = file.read_bytes()
    try:
        assert desktop.try_out(tmp_path) == 0
    finally:
        for name in list(os.environ):
            if name.startswith("GOLDSEEKER_"):
                del os.environ[name]  # not with monkeypatch: it would put these back at the end
        config.get_settings.cache_clear()
    assert len(asked) == 1 and "trial" in asked[0] and asked[0].endswith("false")
    assert file.read_bytes() == before and not (tmp_path / "app" / "trial").exists()
