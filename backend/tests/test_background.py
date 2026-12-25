# ruff: noqa: E501
"""The desktop app's background engine: choices, stopping, single instance, messages by the clock."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import background, desktop
from app.core import files
from app.core.db import utcnow
from app.models import User
from app.services import notifications, reminders

NOON = datetime(2026, 7, 1, 9, 0, tzinfo=UTC)
NIGHT = datetime(2026, 7, 1, 23, 0, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[background.Engine]:
    background.current = background.Engine(tmp_path)
    try:
        yield background.current
    finally:
        background.current = None


def test_server_install_has_no_background_mode(owner_client: TestClient) -> None:
    assert owner_client.get("/api/desktop").json() == {
        "supported": False, "background": False, "autostart": False, "autostart_blocked": False,
        "autostart_available": False, "system": background.system_name()}
    assert owner_client.put("/api/desktop", json={"autostart": True}).status_code == 404
    assert owner_client.post("/api/desktop/quit").status_code == 404
    assert owner_client.post("/api/desktop/stop").status_code == 404


def test_owner_choices(owner_client: TestClient, engine: background.Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    assert owner_client.get("/api/desktop").json()["autostart"] is False  # a source checkout has no start-up entry
    monkeypatch.setattr(background, "autostart_available", lambda: True)
    state = owner_client.get("/api/desktop").json()
    assert state["supported"] and state["background"] and state["autostart"]
    assert owner_client.put("/api/desktop", json={"autostart": False}).json()["autostart"] is False
    state = owner_client.put("/api/desktop", json={"background": False, "autostart": True}).json()
    assert state["background"] is False and state["autostart"] is False  # nothing to start by itself
    assert background.read_config(engine.data_dir) == {"background": False, "autostart": True, "told": False}
    assert not engine.stopping.is_set()


def test_quit_needs_the_owner(client: TestClient, engine: background.Engine) -> None:
    assert client.get("/api/desktop").status_code == 401
    assert client.post("/api/desktop/quit").status_code == 401
    assert client.put("/api/desktop", json={"background": False}).status_code == 401
    assert not engine.stopping.is_set()


def test_owner_quits(owner_client: TestClient, engine: background.Engine) -> None:
    assert owner_client.post("/api/desktop/quit").json() == {"ok": True}
    assert engine.stopping.is_set()


def test_stop_needs_the_token_from_the_data_folder(client: TestClient, engine: background.Engine) -> None:
    for headers in ({}, {background.CONTROL_HEADER: "wrong"}, {background.CONTROL_HEADER: ""}):
        assert client.post("/api/desktop/stop", headers=headers).status_code == 403
    assert not engine.stopping.is_set()
    engine.announce(8765, "1.2.3")
    control = background.read_control(engine.data_dir)
    assert control is not None and control["version"] == "1.2.3"
    if sys.platform != "win32":
        assert (engine.data_dir / background.CONTROL_FILE).stat().st_mode & 0o077 == 0
    assert client.post("/api/desktop/stop", headers={background.CONTROL_HEADER: control["token"]}).status_code == 200
    assert engine.stopping.is_set()
    engine.retract()
    assert background.read_control(engine.data_dir) is None


def test_damaged_files_mean_defaults(tmp_path: Path) -> None:
    for text in ("", "[]", '{"background": "no", "autostart": 0}', "{"):
        (tmp_path / background.CONFIG_FILE).write_text(text)
        assert background.read_config(tmp_path) == background.DEFAULTS
        (tmp_path / background.CONTROL_FILE).write_text(text)
        assert background.read_control(tmp_path) is None


def test_only_one_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = background.FileLock(tmp_path / background.ENGINE_LOCK)
    assert lock.acquire() and not background.lock_is_free(tmp_path / background.ENGINE_LOCK)
    monkeypatch.setattr(desktop, "migrate", lambda _: pytest.fail("a second engine touched the database"))
    assert desktop.run_engine(tmp_path, 1) == 0
    assert background.stop_engine(tmp_path, timeout_s=0.5) is False  # running, but not reachable
    lock.release()
    assert background.lock_is_free(tmp_path / background.ENGINE_LOCK)


@pytest.mark.parametrize("like_mac", [False, True])
def test_stop_waits_for_the_process_not_only_for_the_lock(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, like_mac: bool) -> None:
    if like_mac:
        if sys.platform == "win32":
            pytest.skip("not on Windows")
        monkeypatch.delattr(os, "pidfd_open", raising=False)
    code = (
        "import sys, time; from pathlib import Path; from app import background as b\n"
        "lock = b.FileLock(Path(sys.argv[1]) / b.ENGINE_LOCK); lock.acquire(); print('up', flush=True)\n"
        "sys.stdin.readline(); lock.release(); time.sleep(1.5)"
    )
    p = subprocess.Popen(  # noqa: S603 - this same Python
        [sys.executable, "-c", code, str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert p.stdin and p.stdout and p.stdout.readline().strip() == b"up"
    (tmp_path / background.CONTROL_FILE).write_text(json.dumps({"pid": p.pid, "port": 1, "token": "t", "version": "0"}))

    def ask(_: object) -> bool:
        p.stdin.write(b"\n")
        p.stdin.flush()
        return True

    monkeypatch.setattr(background, "_ask_to_stop", ask)
    assert background.stop_engine(tmp_path, timeout_s=20)
    assert p.wait(timeout=0.5) == 0  # already over
    assert background.watch_exit(None)() and background.watch_exit(p.pid)()


def test_quit_without_an_engine(tmp_path: Path) -> None:
    assert background.quit_all(tmp_path / "missing") == 0
    (tmp_path / background.CONTROL_FILE).write_text(json.dumps({"port": 1, "token": "old", "version": "0"}))
    assert background.quit_all(tmp_path) == 0  # left over after a crash: nothing to stop


def test_window_of_a_new_version_replaces_the_old_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / background.CONTROL_FILE).write_text(json.dumps({"port": 1, "token": "t", "version": "0.0.1"}))
    calls: list[str] = []
    monkeypatch.setattr(background, "stop_engine", lambda d: calls.append("stop") or True)
    monkeypatch.setattr(desktop, "port_in_use", lambda _: False)

    class Started:
        def poll(self) -> None:
            return None

    monkeypatch.setattr(background, "start_engine", lambda d: calls.append("start") or Started())
    monkeypatch.setattr(desktop, "is_goldseeker", lambda _: True)
    monkeypatch.setattr(desktop.webbrowser, "open", lambda url: calls.append(url))
    assert desktop.run_window(tmp_path, 8765, "http://x/", None) == 0
    assert calls == ["stop", "start", "http://127.0.0.1:8765/"]


def test_an_antivirus_that_holds_the_program_does_not_stop_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The window was let through, a second start of the same file was "access denied" (0.35.1 closed with an error)."""
    asked: list[Path] = []

    def denied(d: Path) -> None:
        asked.append(d)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(background, "start_engine", denied)
    monkeypatch.setattr(desktop, "port_in_use", lambda _: False)
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    monkeypatch.setattr(desktop, "_start_engine", lambda d, _s=desktop._start_engine: _s(d, 0.05))
    here: list[str] = []
    monkeypatch.setattr(desktop, "run_here", lambda d, port, w, note="": here.append(note) or 0)
    assert desktop.run_window(tmp_path, 8765, "http://x/", object()) == 0
    assert len(asked) > 1 and len(here) == 1 and "antivirus" in here[0]


def test_it_starts_as_soon_as_the_antivirus_lets_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answers: list[object] = [PermissionError(), PermissionError(), "engine"]

    def start(_: Path) -> object:
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(background, "start_engine", start)
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    assert desktop._start_engine(tmp_path) == "engine"


@pytest.fixture
def silent_program() -> Iterator[int]:
    """Something that has the port and never answers: another program, or a GoldSeeker that is stuck."""
    with socket.create_server(("127.0.0.1", 0), backlog=50) as s:
        yield s.getsockname()[1]


def test_a_port_of_another_program_is_left_to_it(silent_program: int) -> None:
    assert not desktop._settles_as_goldseeker(silent_program, 0.1)
    port = desktop.free_port(silent_program)
    assert silent_program < port < silent_program + desktop.PORTS_TO_TRY


def test_no_port_at_all_says_what_to_do(silent_program: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "PORTS_TO_TRY", 1)
    with pytest.raises(desktop.StartError, match="επανεκκίνηση"):
        desktop.free_port(silent_program)


def test_a_busy_goldseeker_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [False, False, True]
    monkeypatch.setattr(desktop, "port_in_use", lambda _: True)
    monkeypatch.setattr(desktop, "is_goldseeker", lambda _: answers.pop(0))
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    assert desktop._settles_as_goldseeker(8765, 30)


def test_the_window_follows_the_engine_to_another_port(
        tmp_path: Path, silent_program: int, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.system import APP_VERSION

    class Started:
        def poll(self) -> None:
            return None

    def start(d: Path) -> Started:
        (d / background.CONTROL_FILE).write_text(json.dumps({"port": 4242, "token": "t", "version": APP_VERSION}))
        return Started()

    monkeypatch.setattr(desktop, "_settles_as_goldseeker", lambda p, s: False)
    monkeypatch.setattr(desktop, "is_goldseeker", lambda p: p == 4242)
    monkeypatch.setattr(background, "start_engine", start)
    monkeypatch.setattr(background, "end_stuck_engine", lambda d: pytest.fail("nothing of ours was running"))
    opened: list[tuple[str, int]] = []
    monkeypatch.setattr(desktop, "open_window", lambda w, url, d, engine_port: opened.append((url, engine_port)))
    assert desktop.run_window(tmp_path, silent_program, "http://x/", object()) == 0
    assert opened == [("http://127.0.0.1:4242/", 4242)]


@pytest.mark.parametrize("ends", [True, False])
def test_an_engine_that_is_stuck_is_replaced(
        tmp_path: Path, silent_program: int, monkeypatch: pytest.MonkeyPatch, ends: bool) -> None:
    """It holds its lock and its port and answers nothing (0.36.0: «Η θύρα 8765 χρησιμοποιείται»)."""
    stuck = background.FileLock(tmp_path / background.ENGINE_LOCK)
    assert stuck.acquire()
    calls: list[str] = []

    def end(d: Path) -> bool:
        calls.append("end")
        if ends:
            stuck.release()
        return ends

    class Started:
        def poll(self) -> None:
            return None

    monkeypatch.setattr(desktop, "_settles_as_goldseeker", lambda p, s: False)
    monkeypatch.setattr(desktop, "is_goldseeker", lambda p: "start" in calls)
    monkeypatch.setattr(background, "end_stuck_engine", end)
    monkeypatch.setattr(background, "start_engine", lambda d: calls.append("start") or Started())
    monkeypatch.setattr(desktop, "open_window", lambda *a, **k: calls.append("window"))
    if ends:
        assert desktop.run_window(tmp_path, silent_program, "http://x/", object()) == 0
        assert calls == ["end", "start", "window"]
    else:
        with pytest.raises(desktop.StartError, match="έχει κολλήσει"):
            desktop.run_window(tmp_path, silent_program, "http://x/", object())
        stuck.release()


def test_a_window_that_never_appeared_does_not_block_the_icon(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.system import APP_VERSION

    lock = _open_window(tmp_path, APP_VERSION)
    monkeypatch.setattr(background, "focus_window", lambda d: False)
    monkeypatch.setattr(background, "end_stuck_engine", lambda d: lock.release() or True)
    mine = background.FileLock(tmp_path / background.WINDOW_LOCK)
    assert not desktop._show_open_window(tmp_path, mine, patience_s=0) and mine.held
    mine.release()


def test_a_file_that_is_read_for_a_moment_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows: control.json could not be replaced while the window read it, and the engine ended with
    a PermissionError."""
    monkeypatch.setattr(files.time, "sleep", lambda s: None)
    answers: list[object] = [PermissionError(), PermissionError(), 7]

    def do() -> object:
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    assert files.patiently(do) == 7

    def never() -> None:
        raise PermissionError

    with pytest.raises(PermissionError):
        files.patiently(never)


def test_closed_while_it_was_opening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The window used to wait 90 seconds, unseen, for an engine that had already closed."""
    class Ended:
        def poll(self) -> int:
            return 0

    monkeypatch.setattr(desktop, "_settles_as_goldseeker", lambda p, s: False)
    monkeypatch.setattr(desktop, "port_in_use", lambda p: False)
    monkeypatch.setattr(desktop, "is_goldseeker", lambda p: False)
    monkeypatch.setattr(background, "start_engine", lambda d: Ended())
    monkeypatch.setattr(desktop, "open_window", lambda *a, **k: pytest.fail("a window onto nothing"))
    assert desktop.run_window(tmp_path, 8765, "http://x/", object()) == 0


def test_only_the_installed_app_ends_programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(background.subprocess, "run", lambda *a, **k: pytest.fail("a program was ended"))
    assert background.end_stuck_engine(tmp_path)  # nothing holds the lock


def _open_window(tmp_path: Path, version: str) -> background.FileLock:
    lock = background.FileLock(tmp_path / background.WINDOW_LOCK)
    assert lock.acquire()
    (tmp_path / background.CONTROL_FILE).write_text(json.dumps({"port": 1, "token": "t", "version": version}))
    return lock


def test_an_open_window_of_an_older_version_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _open_window(tmp_path, "0.27.0")
    monkeypatch.setattr(background, "focus_window", lambda d: pytest.fail("the old version was shown"))
    monkeypatch.setattr(background, "quit_all", lambda d: lock.release() or 0)
    monkeypatch.setattr(background, "stop_engine", lambda d: True)
    monkeypatch.setattr(desktop, "port_in_use", lambda _: True)
    monkeypatch.setattr(desktop, "is_goldseeker", lambda _: True)
    opened: list[str] = []
    monkeypatch.setattr(desktop, "open_window", lambda w, url, *a, **k: opened.append(url))
    assert desktop.run_window(tmp_path, 8765, "http://x/", object()) == 0
    assert opened == ["http://x/"]


def test_an_older_window_that_does_not_close_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = _open_window(tmp_path, "0.9.0")
    monkeypatch.setattr(background, "quit_all", lambda d: 1)
    with pytest.raises(desktop.StartError, match="παλιότερη έκδοση"):
        desktop.run_window(tmp_path, 8765, "http://x/", object())
    lock.release()


@pytest.mark.parametrize("newer", [False, True])
def test_an_open_window_of_this_or_a_newer_version_is_shown(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newer: bool) -> None:
    from app.api.system import APP_VERSION

    lock = _open_window(tmp_path, "999.0.0" if newer else APP_VERSION)
    shown: list[Path] = []
    monkeypatch.setattr(background, "focus_window", lambda d: shown.append(d) or True)
    monkeypatch.setattr(background, "quit_all", lambda d: pytest.fail("it was closed"))
    assert desktop.run_window(tmp_path, 8765, "http://x/", object()) == 0
    assert shown == [tmp_path]
    lock.release()


def test_closing_the_window_stops_the_engine_only_when_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stops: list[Path] = []
    monkeypatch.setattr(background, "stop_engine", lambda d: stops.append(d) or True)
    monkeypatch.setattr(desktop, "port_in_use", lambda _: True)
    monkeypatch.setattr(desktop, "is_goldseeker", lambda _: True)
    monkeypatch.setattr(desktop, "open_window", lambda *a, **k: None)
    assert desktop.run_window(tmp_path, 8765, "http://x/", object()) == 0
    assert stops == []
    background.write_config(tmp_path, background=False)
    # The first window's lock was released when its process ended; here it is the same process.
    monkeypatch.setattr(background.FileLock, "acquire", lambda self: True)
    assert desktop.run_window(tmp_path, 8765, "http://x/", object()) == 0
    assert stops == [tmp_path]


def test_the_window_finds_the_engine_on_its_own_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.system import APP_VERSION

    (tmp_path / background.CONTROL_FILE).write_text(json.dumps({"port": 8765, "token": "t", "version": APP_VERSION}))
    opened: list[str] = []
    monkeypatch.setattr(desktop, "is_goldseeker", lambda p: p == 8765)
    monkeypatch.setattr(desktop, "port_in_use", lambda p: p == 8765)
    monkeypatch.setattr(background, "start_engine", lambda d: pytest.fail("a second engine"))
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
    assert desktop.run_window(tmp_path, 9000, "http://127.0.0.1:9000/", None) == 0
    assert opened == ["http://127.0.0.1:8765/"]


def test_linux_always_gets_the_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    background.write_config(tmp_path, background=False)
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop, "_load_webview", lambda: None)
    monkeypatch.setattr(background, "supported", lambda: True)
    monkeypatch.setattr(desktop, "run_window", lambda *a: 42)
    monkeypatch.setattr(desktop.sys, "argv", ["goldseeker"])
    monkeypatch.delenv("GOLDSEEKER_NO_BROWSER", raising=False)
    assert desktop._run(tmp_path) == 42


def test_the_startup_entry_is_left_alone_outside_the_installed_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GOLDSEEKER_AUTOSTART_NAME", raising=False)
    assert background._autostart_name() is None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps it in the registry")
@pytest.mark.parametrize("system", ["darwin", "linux"])
def test_starts_with_the_computer_on_mac_and_linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str) -> None:
    import plistlib

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("GOLDSEEKER_AUTOSTART_NAME", "GoldSeekerTest")
    monkeypatch.setattr(sys, "platform", system)
    program = '/opt/my "gold" 100%/$x/GoldSeeker'
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", program)
    on = {"background": True, "autostart": True}
    background.sync_autostart(on)
    path = background.startup_file("GoldSeekerTest")
    if system == "darwin":
        assert path.parent == tmp_path / "Library" / "LaunchAgents"
        entry = plistlib.loads(path.read_bytes())
        assert entry["ProgramArguments"] == [program, "--background"] and entry["RunAtLoad"] is True
    else:
        assert path.parent == tmp_path / "config" / "autostart"
        line = next(x for x in path.read_text().splitlines() if x.startswith("Exec="))
        assert line == r'''Exec="/opt/my \\"gold\\" 100%%/\\$x/GoldSeeker" "--background"'''
    background.sync_autostart({**on, "autostart": False})
    assert not path.exists()


def test_a_mac_app_that_was_not_moved_leaves_no_startup_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("GOLDSEEKER_AUTOSTART_NAME", "GOLDSEEKER_DATA_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/private/var/folders/x/AppTranslocation/1/d/GoldSeeker.app/Contents/MacOS/GoldSeeker")
    assert background._autostart_name() is None
    monkeypatch.setattr(sys, "executable", "/Applications/GoldSeeker.app/Contents/MacOS/GoldSeeker")
    assert background._autostart_name() == "GoldSeeker"


def test_messages_by_the_clock(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    u = User(username="o", password_hash="x", role="owner")
    db.add(u)
    db.commit()
    shown: list[str] = []

    def broken(_: str) -> None:
        raise OSError("no taskbar")

    monkeypatch.setattr(notifications, "on_new", [broken, shown.append])
    off = lambda db, c: None  # noqa: E731

    def tell(key: str, now: datetime, kind: str = "news", severity: str = "info") -> None:
        assert notifications.notify(db, u, kind, key, f"τίτλος {key}", "κείμενο", severity=severity, factory=off, now=now)

    tell("a", NOON)
    assert notifications.notify(db, u, "news", "a", "ξανά", "", factory=off, now=NOON + timedelta(hours=1)) is None
    tell("b", NIGHT, severity="critical")  # quiet hours
    tell("c", NOON, kind="learning")  # off by default
    assert shown == ["τίτλος a"]
    notifications.set_prefs(db, u, {"critical_during_quiet": True})
    tell("d", NIGHT, severity="critical")
    assert shown == ["τίτλος a", "τίτλος d"]


def test_an_open_window_keeps_the_messages_inside(tmp_path: Path) -> None:
    class Tray:
        def __init__(self) -> None:
            self.said: list[str] = []

        def message(self, title: str, text: str) -> bool:
            self.said.append(text)
            return True

    tray = Tray()
    lock = background.FileLock(tmp_path / background.WINDOW_LOCK)
    assert lock.acquire()
    desktop._tell_by_the_clock(tmp_path, tray, "με παράθυρο")  # type: ignore[arg-type]
    lock.release()
    desktop._tell_by_the_clock(tmp_path, tray, "χωρίς παράθυρο")  # type: ignore[arg-type]
    assert tray.said == ["χωρίς παράθυρο"]


def test_what_is_new_is_shown_inside_the_app(owner_client: TestClient, db: Session) -> None:
    c, u = owner_client, db.query(User).one()
    now, off = utcnow(), lambda db, c: None

    def tell(key: str, kind: str = "news", at: datetime = now) -> None:
        assert notifications.notify(db, u, kind, key, f"τίτλος {key}", "κείμενο", factory=off, now=at)

    tell("παλιό", at=now - timedelta(days=2))
    tell("κλειστό", kind="learning")  # the owner is not told about this kind
    assert c.get("/api/notifications/unread-count").json()["fresh"] == []
    soon = (now + timedelta(minutes=5)).isoformat()
    assert c.post("/api/reminders", json={"due_at": soon, "text": "να δω 3 stop"}).status_code == 200
    db.expire_all()
    reminders.run(db, now=now + timedelta(minutes=6), factory=off)
    fresh = c.get("/api/notifications/unread-count").json()["fresh"]
    assert [n["title"] for n in fresh] == ["να δω 3 stop"]  # the owner's own words, on the owner's screen
    kept = db.query(notifications.Notification).filter_by(kind="reminder").one()
    assert "stop" not in kept.title + kept.body  # and not in what may leave the app
    assert c.get("/api/notifications").json()["items"][0]["title"] == "να δω 3 stop"
    c.post(f"/api/notifications/{fresh[0]['id']}/read")
    assert c.get("/api/notifications/unread-count").json()["fresh"] == []


def test_commands_point_at_this_program(monkeypatch: pytest.MonkeyPatch) -> None:
    assert background.self_command("--background")[1:] == ["-m", "app.desktop", "--background"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert background.self_command("--quit") == [sys.executable, "--quit"]
    assert os.path.isabs(sys.executable)


def test_a_cycle_cut_by_closing_is_retried(db: Session) -> None:
    from app.main import create_app
    from app.models import ResearchCycle
    from app.services import scheduler

    c = ResearchCycle(trigger="scheduled", engine_version="t", status="running", heartbeat_at=utcnow() - timedelta(minutes=5))
    db.add(c)
    db.commit()
    with TestClient(create_app()):
        pass
    db.refresh(c)
    assert c.status == "failed" and c.finished_at == c.heartbeat_at and "έκλεισε" in (c.error or "")
    assert scheduler.next_run_at(db) == c.heartbeat_at + scheduler.RETRY_AFTER_FAILURE


@pytest.mark.parametrize("question", ["δουλεύεις όταν είναι κλειστή η εφαρμογή;", "αν κλείσω το παράθυρο συνεχίζεις;",
                                      "τρέχεις στο παρασκήνιο;", "douleueis me kleisto parathiro?"])
def test_the_assistant_knows(owner_client: TestClient, engine: background.Engine, question: str) -> None:
    def ask() -> str:
        return owner_client.post("/api/agent/chat", json={"message": question}).json()["answer"]["content"]

    assert ask().startswith("Ναι, δουλεύω και με κλειστό") and "αναστολή" in ask()
    background.write_config(engine.data_dir, background=False)
    assert ask().startswith("Τώρα όχι")
    background.current = None
    assert ask().startswith("Δουλεύω όσο τρέχει")
