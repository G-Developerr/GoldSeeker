# ruff: noqa: E501
"""Access from the owner's phone and tablet: closed by default, and only for the owner's own devices."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pyotp
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.services import remote

from .conftest import CSRF, OWNER

HOST = "my-pc.tail1234.ts.net"
LOGIN = "someone@example.com"
PORT = 8765

FAKE = '''
import json, sys
from pathlib import Path
home = Path(sys.argv[1]); args = sys.argv[2:]
status = json.loads((home / "status.json").read_text())
serve_file = home / "serve.json"
serve = json.loads(serve_file.read_text())
with (home / "calls").open("a") as f: f.write(" ".join(args) + "\\n")
host = status["Self"]["DNSName"].rstrip(".")
if args[:2] == ["status", "--json"]:
    print(json.dumps(status))
elif args == ["serve", "status", "--json"]:
    print(json.dumps(serve or None))
elif args[:2] == ["serve", "--bg"]:
    mode = (home / "mode").read_text()
    if mode == "approve":
        print("\\nServe is not enabled on your tailnet.\\nTo enable, visit:\\n\\n         https://login.tailscale.com/f/serve?node=abc\\n")
        sys.exit(0)
    if mode == "denied":
        print("sending serve config: Access denied: serve config denied"); sys.exit(1)
    port = args[2].split("=")[1]
    serve.setdefault("TCP", {})[port] = {"HTTPS": True}
    serve.setdefault("Web", {})[f"{host}:{port}"] = {"Handlers": {"/": {"Proxy": args[3]}}}
    serve_file.write_text(json.dumps(serve))
elif args[0] == "serve" and args[-1] == "off":
    port = args[1].split("=")[1]
    serve["TCP"].pop(port); serve["Web"].pop(f"{host}:{port}")
    serve_file.write_text(json.dumps(serve))
else:
    sys.exit(2)
'''


class Fake:
    """A stand-in for the Tailscale program, which answers like the real one (its public source)."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.set_status()
        self.set_serve({})
        self.mode("ok")
        (home / "fake.py").write_text(FAKE)

    def set_status(self, **changes: object) -> None:
        value = {
            "BackendState": "Running", "CertDomains": [HOST],
            "Self": {"DNSName": f"{HOST}.", "UserID": 7, "OS": "windows"},
            "User": {"7": {"LoginName": LOGIN}, "8": {"LoginName": "friend@example.com"}},
            "Peer": {
                "a": {"HostName": "phone", "OS": "iOS", "UserID": 7, "Online": True},
                "b": {"HostName": "laptop", "OS": "macOS", "UserID": 7, "Online": True},
                "c": {"HostName": "friend-phone", "OS": "android", "UserID": 8, "Online": True},
            }, **changes}
        (self.home / "status.json").write_text(json.dumps(value))

    def set_serve(self, value: dict) -> None:
        (self.home / "serve.json").write_text(json.dumps(value))

    def serve(self) -> dict:
        return json.loads((self.home / "serve.json").read_text())

    def mode(self, value: str) -> None:
        (self.home / "mode").write_text(value)


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    home = tmp_path / "tailscale"
    home.mkdir()
    f = Fake(home)
    real = remote.subprocess.Popen
    monkeypatch.setattr(remote, "find_cli", lambda: "tailscale")
    monkeypatch.setattr(remote.subprocess, "Popen",
                        lambda cmd, **kw: real([sys.executable, str(home / "fake.py"), str(home), *cmd[1:]], **kw))
    return f


@pytest.fixture
def app_client(tmp_path: Path, fake: Fake, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("GOLDSEEKER_DESKTOP_DATA_DIR", str(data))
    monkeypatch.setenv("GOLDSEEKER_DESKTOP_PORT", str(PORT))
    get_settings.cache_clear()
    from app.main import create_app

    with TestClient(create_app(), base_url=f"http://127.0.0.1:{PORT}", client=("127.0.0.1", 50000)) as c:
        c.headers.update(CSRF)
        assert c.post("/api/auth/setup", json=OWNER).status_code == 200
        yield c
    get_settings.cache_clear()


def phone_headers(**changes: str) -> dict[str, str]:
    h = {**CSRF, "Host": HOST, "X-Forwarded-For": "100.64.0.9", "X-Forwarded-Host": HOST, "X-Forwarded-Proto": "https",
         "Tailscale-User-Login": LOGIN, "User-Agent": "Mozilla/5.0 (iPhone)"}
    return {k: v for k, v in {**h, **changes}.items() if v}


def enable_totp(c: TestClient, monkeypatch: pytest.MonkeyPatch) -> pyotp.TOTP:
    uri = c.post("/api/auth/totp/begin").json()["otpauth_uri"]
    totp = pyotp.parse_uri(uri)
    assert isinstance(totp, pyotp.TOTP)
    assert c.post("/api/auth/totp/confirm", json={"code": totp.now()}).status_code == 200
    return totp


def turn_on(c: TestClient, totp: pyotp.TOTP):  # type: ignore[no-untyped-def]
    return c.post("/api/remote/on", json={"password": OWNER["password"], "code": totp.now()})


def forget_used_code(c: TestClient) -> None:
    """Each 2FA code works once; tests do not wait half a minute for the next."""
    from sqlalchemy import delete

    from app.core.db import session_factory
    from app.models import AppSetting

    with session_factory()() as db:
        db.execute(delete(AppSetting).where(AppSetting.key.like("auth.totp_step:%")))
        db.commit()


def test_closed_until_the_owner_opens_it(app_client: TestClient) -> None:
    s = app_client.get("/api/remote").json()
    assert s["supported"] and s["installed"] and s["ready"] and not s["enabled"] and s["url"] is None
    for path in ("/api/health", "/api/auth/status", "/api/auth/me"):
        assert app_client.get(path, headers=phone_headers()).status_code == 403
    assert app_client.post("/api/auth/login", json=OWNER, headers=phone_headers()).status_code == 403


def test_another_site_cannot_point_its_name_here(app_client: TestClient) -> None:
    assert app_client.get("/api/health", headers={"Host": "evil.example"}).status_code == 403
    assert app_client.get("/api/health", headers={"Host": HOST}).status_code == 403
    assert app_client.get("/api/health", headers={"Host": f"localhost:{PORT}"}).status_code == 200
    # Straight to 127.0.0.1 but through some tunnel: not a program on this computer.
    assert app_client.get("/api/health", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403


def test_needs_two_factor_password_and_code(app_client: TestClient, fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    r = app_client.post("/api/remote/on", json={"password": OWNER["password"], "code": "123456"})
    assert r.status_code == 400 and "2FA" in r.json()["detail"]
    totp = enable_totp(app_client, monkeypatch)
    r = app_client.post("/api/remote/on", json={"password": "wrong", "code": totp.now()})
    assert r.status_code == 400 and r.json()["detail"].startswith("Λάθος κωδικός πρόσβασης")  # only this computer is told which
    r = app_client.post("/api/remote/on", json={"password": OWNER["password"], "code": "000000"})
    assert r.status_code == 400 and r.json()["detail"] == "Ο κωδικός πρόσβασης είναι σωστός. Λάθος κωδικός 2FA."
    assert fake.serve() == {}
    r = turn_on(app_client, totp)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["enabled"] and s["working"] and s["url"] == f"https://{HOST}/" and "<svg" in s["qr_svg"]
    assert [d["name"] for d in s["devices"]] == ["phone", "laptop"]  # not the other person's
    assert fake.serve()["Web"][f"{HOST}:443"]["Handlers"]["/"]["Proxy"] == f"http://127.0.0.1:{PORT}"


def test_the_phone_signs_in_and_works(app_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    totp = enable_totp(app_client, monkeypatch)
    assert turn_on(app_client, totp).status_code == 200
    phone = TestClient(app_client.app, base_url=f"https://{HOST}", headers=phone_headers())
    assert phone.get("/api/auth/me").status_code == 401
    r = phone.post("/api/auth/login", json=OWNER)
    assert r.status_code == 401 and r.json()["detail"]["code"] == "totp_required"
    forget_used_code(app_client)
    r = phone.post("/api/auth/login", json={**OWNER, "totp_code": totp.now(), "remember": True})
    assert r.status_code == 200 and r.json()["remote"] is True
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    assert app_client.get("/api/auth/me").json()["remote"] is False
    assert phone.get("/api/remote").json()["remote"] is True
    row = next(s for s in app_client.get("/api/auth/sessions").json() if s["ip"] == "100.64.0.9")
    # What makes no sense, or would lock the phone out, stays on the computer.
    assert phone.post("/api/auth/setup", json=OWNER).status_code == 403
    assert phone.post("/api/remote/on", json={"password": "x", "code": "1"}).status_code == 403
    assert phone.post("/api/desktop/quit").status_code == 403
    # A lost phone is signed out by itself; the computer stays signed in.
    assert app_client.post(f"/api/auth/sessions/{row['id']}/revoke").status_code == 200
    assert app_client.post(f"/api/auth/sessions/{row['id']}/revoke").status_code == 404
    assert phone.get("/api/auth/me").status_code == 401
    assert app_client.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("bad", [
    {"Tailscale-User-Login": "friend@example.com"},
    {"Tailscale-User-Login": ""},
    {"Tailscale-Funnel-Request": "?1"},
    {"X-Forwarded-Proto": "http"},
    {"X-Forwarded-For": ""},
    {"X-Forwarded-For": "<script>"},
    {"Host": "127.0.0.1:8765"},
    {"Host": "other.tail1234.ts.net"},
])
def test_everyone_else_is_refused(app_client: TestClient, monkeypatch: pytest.MonkeyPatch, bad: dict[str, str]) -> None:
    assert turn_on(app_client, enable_totp(app_client, monkeypatch)).status_code == 200
    assert app_client.get("/api/health", headers=phone_headers()).status_code == 200
    assert app_client.get("/api/health", headers=phone_headers(**bad)).status_code == 403


def test_turning_off_closes_at_once(app_client: TestClient, fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    totp = enable_totp(app_client, monkeypatch)
    assert turn_on(app_client, totp).status_code == 200
    forget_used_code(app_client)
    phone = TestClient(app_client.app, base_url=f"https://{HOST}", headers=phone_headers())
    assert phone.post("/api/auth/login", json={**OWNER, "totp_code": totp.now()}).status_code == 200
    # 2FA cannot be removed while other devices may enter.
    forget_used_code(app_client)
    r = app_client.post("/api/auth/totp/disable", json={"password": OWNER["password"], "code": totp.now()})
    assert r.status_code == 409
    r = app_client.post("/api/remote/off").json()
    assert r == {"ok": True, "tailscale_told": True, "saved": True, "sessions_revoked": 1}
    assert phone.get("/api/auth/me").status_code == 403
    assert fake.serve() == {"TCP": {}, "Web": {}}
    assert app_client.get("/api/auth/me").status_code == 200


def test_turning_off_works_without_tailscale(app_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert turn_on(app_client, enable_totp(app_client, monkeypatch)).status_code == 200
    monkeypatch.setattr(remote, "find_cli", lambda: None)
    assert app_client.post("/api/remote/off").json()["tailscale_told"] is False
    assert app_client.get("/api/health", headers=phone_headers()).status_code == 403


def test_what_tailscale_still_needs(app_client: TestClient, fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    def problem() -> tuple[str, str | None]:
        s = app_client.get("/api/remote").json()
        assert not s["ready"]
        return s["problem"], s["link"]

    fake.set_status(BackendState="NeedsLogin")
    assert "σύνδεση" in problem()[0]
    fake.set_status(BackendState="Stopped")
    assert "παύση" in problem()[0]
    fake.set_status(CertDomains=None)
    assert problem()[1] == "https://login.tailscale.com/admin/dns"
    totp = enable_totp(app_client, monkeypatch)
    r = turn_on(app_client, totp)
    assert r.status_code == 409 and r.json()["detail"]["link"] == "https://login.tailscale.com/admin/dns"
    fake.set_status()
    for mode, text, link in (("approve", "έγκριση", "https://login.tailscale.com/f/serve?node=abc"), ("denied", "--operator", None)):
        fake.mode(mode)
        forget_used_code(app_client)
        d = turn_on(app_client, totp).json()["detail"]
        assert text in d["message"] and d["link"] == link
    assert app_client.get("/api/remote").json()["enabled"] is False
    monkeypatch.setattr(remote, "find_cli", lambda: None)
    s = app_client.get("/api/remote").json()
    assert not s["installed"] and s["link"] == "https://tailscale.com/download"


def test_other_programs_and_funnel_are_respected(tmp_path: Path, fake: Fake) -> None:
    other = {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}}
    fake.set_serve(other)
    r = remote.Remote(tmp_path, PORT)
    assert r.turn_on().url == f"https://{HOST}:8443/"
    assert fake.serve()["Web"][f"{HOST}:443"] == other["Web"][f"{HOST}:443"]
    assert r.turn_off().told and f"{HOST}:443" in fake.serve()["Web"]
    fake.set_serve({**other, "TCP": {"443": {"HTTPS": True}, "8443": {"TCPForward": "127.0.0.1:22"}}})
    with pytest.raises(remote.RemoteError):
        r.turn_on()
    fake.set_serve({"AllowFunnel": {f"{HOST}:443": True}})
    with pytest.raises(remote.RemoteError, match="Funnel"):
        r.turn_on()
    assert r.access is None


def test_another_port_of_the_app_leaves_nothing_behind(tmp_path: Path, fake: Fake) -> None:
    remote.Remote(tmp_path, PORT).turn_on()
    moved = remote.Remote(tmp_path, 9000)
    assert not moved.status()["working"]
    assert moved.turn_on().url == f"https://{HOST}/"  # the address the phone knows
    assert list(fake.serve()["Web"]) == [f"{HOST}:443"] and moved.status()["working"]
    again = remote.Remote(tmp_path, PORT)
    assert again.turn_off() == (True, True) and fake.serve()["Web"] == {}


def test_a_full_disk_does_not_keep_the_door_open(app_client: TestClient, fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    totp = enable_totp(app_client, monkeypatch)
    real = remote.os.open

    def full(path: object, *a: object) -> int:
        if "remote" in str(path):
            raise PermissionError("busy")
        return real(path, *a)  # type: ignore[arg-type]

    monkeypatch.setattr(remote.os, "open", full)
    r = turn_on(app_client, totp)
    assert r.status_code == 409 and "δίσκο" in r.json()["detail"]["message"] and fake.serve()["Web"] == {}
    monkeypatch.setattr(remote.os, "open", real)
    forget_used_code(app_client)
    assert turn_on(app_client, totp).status_code == 200
    monkeypatch.setattr(remote.os, "open", full)
    monkeypatch.setattr(remote.Path, "unlink", lambda *a, **k: full("remote"))
    r = app_client.post("/api/remote/off")
    assert r.status_code == 200 and r.json()["saved"] is False and r.json()["tailscale_told"] is True
    assert app_client.get("/api/remote", headers=phone_headers()).status_code == 403


def test_the_choice_survives_a_restart_and_notices_changes(tmp_path: Path, fake: Fake) -> None:
    r = remote.Remote(tmp_path, PORT)
    r.turn_on()
    text = (tmp_path / remote.REMOTE_FILE).read_text()
    assert LOGIN not in text
    again = remote.Remote(tmp_path, PORT)
    assert again.access == r.access and again.status()["working"]
    fake.set_serve({})
    assert not again.status()["working"] and again.status()["problem"]
    fake.set_status(User={"7": {"LoginName": "new@example.com"}})
    assert not again.status()["working"]
    (tmp_path / remote.REMOTE_FILE).write_text("{broken")
    assert remote.Remote(tmp_path, PORT).access is None


def test_server_install_has_no_remote_page(owner_client: TestClient) -> None:
    assert owner_client.get("/api/remote").json()["supported"] is False
    assert owner_client.post("/api/remote/off").status_code == 404
