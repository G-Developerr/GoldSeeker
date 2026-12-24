# ruff: noqa: E501
"""The owner's phone and tablet: the same app, opened through the owner's own Tailscale network.

Off until the owner turns it on, on this computer, with password and 2FA code. Nothing here opens a
port: the server keeps listening on 127.0.0.1 only. `tailscale serve` (a separate, free program the
owner installs) receives the encrypted connection of the owner's other devices, gives the page a real
HTTPS certificate and hands the request to 127.0.0.1.

A request that comes through a proxy is let in only when all of these hold:
  - the owner has turned access on,
  - it was made to this computer's own Tailscale name, over HTTPS,
  - Tailscale says that the device is signed in with the same Tailscale account as this computer,
  - it did not come from the open internet (Tailscale Funnel).
Then the usual login follows, with 2FA required. Everything else gets a refusal.

The choice belongs to this computer, so it lives in the data folder and not in the database: a backup
restored on another computer does not open anything there. Only a hash of the account name is kept.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import qrcode
import qrcode.image.svg

from app.background import clean_environment
from app.core.files import take_place

log = logging.getLogger("goldseeker.remote")

REMOTE_FILE = "remote.json"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
# Any of these means that the request did not come straight from a program on this computer.
PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "via",
                 "tailscale-user-login", "tailscale-funnel-request", "tailscale-headers-info")
HTTPS_PORTS = (443, 8443)  # the second one only when another program already has the first
MOBILE = {"ios": "iPhone / iPad", "android": "Android"}


class RemoteError(Exception):
    """Shown to the owner as it is (Greek). `link` is a Tailscale page where the next step is done."""

    def __init__(self, message: str, link: str | None = None) -> None:
        super().__init__(message)
        self.link = link


class Refused(Exception):
    """The request is not let in. The reason goes to the log, never the headers themselves."""


def _hash(login: str) -> str:
    return hashlib.sha256(login.strip().lower().encode()).hexdigest()


def _host_name(host: str) -> str:
    """The name without the port."""
    host = host.strip().lower()
    if host.startswith("["):
        return host.split("]")[0] + "]"
    return host.split(":")[0]


# --- the Tailscale program ---------------------------------------------------------------------


def find_cli() -> str | None:
    """Fixed places first: a program of that name in some other folder must not be picked up."""
    if sys.platform == "win32":
        base = os.environ.get("ProgramFiles", r"C:\Program Files")
        places = [Path(base) / "Tailscale" / "tailscale.exe"]
    elif sys.platform == "darwin":
        places = [Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale"),
                  Path("/usr/local/bin/tailscale"), Path("/opt/homebrew/bin/tailscale")]
    else:
        places = [Path("/usr/bin/tailscale"), Path("/usr/sbin/tailscale"), Path("/usr/local/bin/tailscale")]
    for p in places:
        if p.is_file():
            return str(p)
    return None if sys.platform == "win32" else shutil.which("tailscale")


@dataclass
class Result:
    code: int | None  # None: still waiting for the owner when the time was up
    text: str


def run_cli(args: list[str], timeout_s: float = 15) -> Result:
    cli = find_cli()
    if cli is None:
        raise RemoteError("Δεν βρήκα το Tailscale σε αυτόν τον υπολογιστή.", "https://tailscale.com/download")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed program, our own arguments
            # The variable: on macOS the app itself is also its command-line tool.
            [cli, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**clean_environment(), "TAILSCALE_BE_CLI": "1"}, creationflags=flags)
    except OSError as e:
        raise RemoteError("Το Tailscale δεν ξεκίνησε. Άνοιξέ το και δοκίμασε ξανά.") from e
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        code: int | None = proc.returncode
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        code = None
    return Result(code, out.decode("utf-8", "replace"))


def _json(args: list[str]) -> dict[str, Any]:
    r = run_cli(args)
    start = r.text.find("{")
    try:
        value = json.loads(r.text[start:]) if start >= 0 else None
    except ValueError:
        value = None
    if r.code == 0 and value is None and r.text.strip() in ("", "null"):
        return {}
    if not isinstance(value, dict):
        raise RemoteError("Το Tailscale δεν απαντά. Άνοιξέ το και δες ότι είναι συνδεδεμένο.")
    return value


@dataclass
class Tailnet:
    """What this computer's Tailscale says about itself."""

    state: str
    host: str
    login: str
    https: bool
    devices: list[dict[str, Any]]


def read_tailnet() -> Tailnet:
    st = _json(["status", "--json"])
    me = st.get("Self") or {}
    users = st.get("User") or {}
    uid = me.get("UserID")
    login = str((users.get(str(uid)) or {}).get("LoginName") or "")
    host = str(me.get("DNSName") or "").rstrip(".").lower()
    devices = [
        {"name": str(p.get("HostName") or p.get("DNSName") or "—")[:60],
         "kind": MOBILE.get(str(p.get("OS")).lower(), str(p.get("OS") or "άγνωστο")),
         "mobile": str(p.get("OS")).lower() in MOBILE,
         "online": bool(p.get("Online"))}
        for p in (st.get("Peer") or {}).values() if p.get("UserID") == uid
    ]
    devices.sort(key=lambda d: (not d["mobile"], not d["online"], d["name"]))
    return Tailnet(state=str(st.get("BackendState") or "NoState"), host=host, login=login,
                   https=bool(st.get("CertDomains")), devices=devices[:20])


def _root_target(serve: dict[str, Any], host: str, https_port: int) -> str | None:
    """What this computer's Tailscale serves at https://host:port/ ("" when it is something other than a proxy)."""
    web = (serve.get("Web") or {}).get(f"{host}:{https_port}")
    if web is None:
        return "" if str(https_port) in (serve.get("TCP") or {}) else None
    handlers = web.get("Handlers") or {}
    if set(handlers) != {"/"}:
        return ""
    return str(handlers["/"].get("Proxy") or "")


def _is_public(serve: dict[str, Any], host: str, https_port: int) -> bool:
    return bool((serve.get("AllowFunnel") or {}).get(f"{host}:{https_port}"))


# --- the owner's choice ------------------------------------------------------------------------


@dataclass(frozen=True)
class Access:
    host: str
    https_port: int
    account: str  # hash
    target: str  # where Tailscale was told to send the devices; differs from today's after a change of port

    @property
    def url(self) -> str:
        return f"https://{self.host}/" if self.https_port == 443 else f"https://{self.host}:{self.https_port}/"


class Closed(NamedTuple):
    told: bool  # Tailscale stopped serving it too
    saved: bool  # False: the choice did not reach the disk, so a restart would open access again


class Remote:
    def __init__(self, data_dir: Path, port: int) -> None:
        self.path = data_dir / REMOTE_FILE
        self.port = port
        self._lock = threading.Lock()
        self.access = self._read()

    @property
    def target(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _read(self) -> Access | None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if d["enabled"] is not True:
                return None
            return Access(str(d["host"]), int(d["https_port"]), str(d["account"]), str(d.get("target") or self.target))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _save(self, access: Access | None) -> None:
        value: dict[str, Any] = {"enabled": False}
        if access is not None:
            value = {"enabled": True, "host": access.host, "https_port": access.https_port, "account": access.account,
                     "target": access.target}
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f)
        take_place(tmp, self.path)
        self.access = access

    def admit(self, headers: Mapping[str, str]) -> str | None:
        """None for a program on this computer, else the address of the owner's other device.

        Raises `Refused` for everything else, also for a page elsewhere that points its own name at
        this computer (DNS rebinding)."""
        name = _host_name(headers.get("host", ""))
        if not any(h in headers for h in PROXY_HEADERS):
            if name in LOCAL_HOSTS:
                return None
            raise Refused("unknown host name")
        access = self.access
        if access is None:
            raise Refused("access from other devices is off")
        if "tailscale-funnel-request" in headers:
            raise Refused("came from the open internet")
        if name != access.host:
            raise Refused("another host name")
        if headers.get("x-forwarded-proto") != "https":
            raise Refused("not over https")
        if _hash(headers.get("tailscale-user-login", "")) != access.account:
            raise Refused("another Tailscale account, or none")
        ip = headers.get("x-forwarded-for", "").strip()
        if not re.fullmatch(r"[0-9a-fA-F.:]{3,45}", ip):
            raise Refused("no device address")
        return ip

    def turn_on(self) -> Access:
        """Called after the owner's password and 2FA code have been checked."""
        with self._lock:
            net = read_tailnet()
            problem = _problem(net)
            if problem:
                raise RemoteError(*problem)
            serve = _json(["serve", "status", "--json"])
            now = self.access
            ours = {None, self.target, now.target if now else None}
            # The address that the phone already knows comes first.
            ports = sorted(HTTPS_PORTS, key=lambda p: now is None or p != now.https_port)
            free = [p for p in ports if _root_target(serve, net.host, p) in ours]
            if not free:
                raise RemoteError("Το Tailscale εξυπηρετεί ήδη άλλα προγράμματα σε αυτόν τον υπολογιστή (θύρες 443 και 8443). "
                                  "Δεν τα πειράζω· ελευθέρωσε μία και δοκίμασε ξανά.")
            https_port = free[0]
            if _is_public(serve, net.host, https_port):
                raise RemoteError("Το Tailscale έχει ανοιχτό το Funnel για αυτόν τον υπολογιστή, δηλαδή πρόσβαση από όλο το "
                                  "διαδίκτυο. Κλείσε πρώτα το Funnel.")
            r = run_cli(["serve", "--bg", f"--https={https_port}", self.target], timeout_s=25)
            serve = _json(["serve", "status", "--json"])
            if _root_target(serve, net.host, https_port) != self.target:
                raise _serve_problem(r)
            if _is_public(serve, net.host, https_port):
                run_cli(["serve", f"--https={https_port}", "off"])
                raise RemoteError("Το Tailscale θα άνοιγε την εφαρμογή σε όλο το διαδίκτυο, οπότε το σταμάτησα. Κλείσε το Funnel.")
            access = Access(net.host, https_port, _hash(net.login), self.target)
            try:
                self._save(access)
            except OSError as e:
                run_cli(["serve", f"--https={https_port}", "off"])
                raise RemoteError("Δεν μπόρεσα να αποθηκεύσω την επιλογή σου στον δίσκο, οπότε η πρόσβαση έμεινε κλειστή. "
                                  "Δες αν υπάρχει ελεύθερος χώρος και δοκίμασε ξανά.") from e
            log.info("Access from the owner's other devices is on")
            return access

    def turn_off(self) -> Closed:
        """Closed here first, so it is closed even if Tailscale or the disk does not answer."""
        with self._lock:
            access, self.access = self.access, None
            saved = True
            try:
                self._save(None)
            except OSError:
                log.warning("The choice could not be saved", exc_info=True)
                try:
                    self.path.unlink(missing_ok=True)  # without the file access is off
                except OSError:
                    saved = False
            log.info("Access from the owner's other devices is off")
            return Closed(access is None or self._untell(access), saved)

    def _untell(self, access: Access) -> bool:
        """Tailscale stops sending the devices here. True when it did, or had nothing of ours."""
        with contextlib.suppress(RemoteError):
            serve = _json(["serve", "status", "--json"])
            if _root_target(serve, access.host, access.https_port) != access.target:
                return True
            return run_cli(["serve", f"--https={access.https_port}", "off"]).code == 0
        return False

    def status(self) -> dict[str, Any]:
        access = self.access
        out: dict[str, Any] = {
            "supported": True, "enabled": access is not None, "url": access.url if access else None,
            "installed": find_cli() is not None, "ready": False, "working": False, "problem": None, "link": None,
            "devices": [],
        }
        if not out["installed"]:
            out["problem"] = "Δεν βρήκα το Tailscale σε αυτόν τον υπολογιστή."
            out["link"] = "https://tailscale.com/download"
            return out
        try:
            net = read_tailnet()
            out["devices"] = net.devices
            problem = _problem(net)
            if problem:
                out["problem"], out["link"] = problem
                return out
            out["ready"] = True
            if access is None:
                return out
            serve = _json(["serve", "status", "--json"])
            if access.host != net.host or access.account != _hash(net.login):
                out["problem"] = "Άλλαξε το όνομα του υπολογιστή ή ο λογαριασμός στο Tailscale. Κλείσε την πρόσβαση και άνοιξέ την ξανά."
            elif _is_public(serve, access.host, access.https_port):
                out["problem"] = "Στο Tailscale είναι ανοιχτό το Funnel. Ό,τι έρχεται από εκεί το αρνούμαι, αλλά κλείσε το."
            elif _root_target(serve, access.host, access.https_port) != self.target:
                out["problem"] = "Το Tailscale δεν στέλνει πια τις συσκευές σου εδώ. Κλείσε την πρόσβαση και άνοιξέ την ξανά."
            else:
                out["working"] = True
        except RemoteError as e:
            out["problem"], out["link"] = str(e), e.link
        return out


def _problem(net: Tailnet) -> tuple[str, str | None] | None:
    """What the owner still has to do in Tailscale, in the order it has to be done."""
    if net.state in ("NeedsLogin", "NoState"):
        return "Το Tailscale δεν είναι συνδεδεμένο. Άνοιξέ το και κάνε σύνδεση.", None
    if net.state == "NeedsMachineAuth":
        return "Αυτός ο υπολογιστής περιμένει έγκριση στο Tailscale.", "https://login.tailscale.com/admin/machines"
    if net.state != "Running":
        return "Το Tailscale είναι σε παύση. Άνοιξέ το και πάτα σύνδεση.", None
    if not net.host or not net.login:
        return "Το Tailscale δεν δίνει όνομα σε αυτόν τον υπολογιστή. Άνοιξε το MagicDNS.", "https://login.tailscale.com/admin/dns"
    if not net.https:
        return ("Λείπει ένα βήμα στο Tailscale: στη σελίδα DNS άνοιξε το MagicDNS και τα HTTPS Certificates.",
                "https://login.tailscale.com/admin/dns")
    return None


def _serve_problem(r: Result) -> RemoteError:
    link = re.search(r"https://login\.tailscale\.com/[^\s\"'<>]+", r.text)
    if link:
        return RemoteError("Το Tailscale ζητά μία έγκριση στον λογαριασμό σου. Άνοιξε τον σύνδεσμο, δέξου και δοκίμασε ξανά.",
                           link.group(0))
    if re.search(r"access denied|operator|permission", r.text, re.IGNORECASE):
        return RemoteError("Το Tailscale δεν αφήνει αυτόν τον χρήστη να το ρυθμίσει. Σε Linux τρέξε μία φορά: "
                           "sudo tailscale set --operator=$USER")
    log.warning("tailscale serve did not apply (exit code %s)", r.code)
    return RemoteError("Το Tailscale δεν δέχτηκε τη ρύθμιση. Κάνε το ενημέρωση και δοκίμασε ξανά.")


def qr_svg(url: str) -> str:
    buf = io.BytesIO()
    qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    return buf.getvalue().decode()
