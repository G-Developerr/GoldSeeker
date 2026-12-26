"""Opens the page of the phone (phone/build.py) in Safari of Apple's own iPhone simulator, on a Mac with Xcode.

    python3 phone/ios_test.py <folder of the page> [<folder for pictures>] [--internet]

Without the owner's data: an empty app («Δοκιμή χωρίς σύνδεση»). It checks that the whole program comes down and opens,
that every page of the menu answers, that something written is still there after the page is closed and the host is
gone (as without internet), and, with --internet, that GitHub hears the key of a pairing (a made-up one, so it says no)
and that a scan asks the real sources. Only the standard library.
"""

from __future__ import annotations

import base64
import contextlib
import http.server
import json
import math
import re
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

BASE = "/GoldSeeker-iPhone/"
PORT, DRIVER = 8798, 4723
KINDS = {".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".webmanifest": "application/manifest+json"}
lines: list[str] = []
began = time.monotonic()


def say(text: str) -> None:
    lines.append(f"{time.monotonic() - began:6.1f}s {text}")
    print(lines[-1], flush=True)


# ------------------------------------------------------------------ the free host


class Host(http.server.SimpleHTTPRequestHandler):
    """As GitHub Pages does it: `/devices` is `devices.html`, what does not exist is `404.html`."""

    protocol_version = "HTTP/1.1"
    site: Path

    def do_GET(self) -> None:
        path, code = urlsplit(self.path).path.removeprefix(BASE), 200
        f = next((x for x in (self.site / (path or "index.html"), self.site / f"{path}.html") if x.is_file()), None)
        if f is None:
            f, code = self.site / "404.html", 404
        body = f.read_bytes()
        self.send_response(code)
        self.send_header("content-type", KINDS.get(f.suffix) or self.guess_type(f.name))
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        pass


# ------------------------------------------------------------------ the iPhone


def driver() -> subprocess.Popen:
    p = subprocess.Popen(["safaridriver", "-p", str(DRIVER)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(90):
        if p.poll() is not None:
            raise RuntimeError(f"safaridriver stopped: {p.stdout.read() if p.stdout else ''}")
        with contextlib.suppress(OSError), urllib.request.urlopen(f"http://127.0.0.1:{DRIVER}/status", timeout=20):
            return p
        time.sleep(1)
    p.terminate()
    raise RuntimeError("safaridriver does not answer")


def memory() -> str:
    """The most memory a page's process has had: what iOS counts when it decides to stop an app."""
    most = 0.0
    for pid in subprocess.run(["pgrep", "-f", "CoreSimulator.*WebContent"], check=False, capture_output=True, text=True).stdout.split():
        out = subprocess.run(["sudo", "-n", "footprint", pid], check=False, capture_output=True, text=True).stdout
        for n, unit in re.findall(r"phys_footprint(?:_peak)?: ([\d.]+) (KB|MB|GB)", out):
            most = max(most, float(n) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[unit])
    return f"at most {most:.0f} MB of memory" if most else "memory unknown"


def xcrun(*args: str, timeout: int = 600) -> str:
    return subprocess.run(["xcrun", "simctl", *args], check=True, capture_output=True, text=True, timeout=timeout).stdout


def an_iphone() -> tuple[str, str]:
    """The newest iPhone of the newest system on this Mac."""
    found = []
    for system, devices in json.loads(xcrun("list", "devices", "available", "-j"))["devices"].items():
        if ".iOS-" in system:
            version = tuple(int(x) for x in system.rsplit("iOS-", 1)[1].split("-"))
            found += [(version, d["name"], d["udid"]) for d in devices if d["name"].startswith("iPhone")]
    version, name, udid = max(found)
    return udid, f"{name}, iOS {'.'.join(map(str, version))}"


def photo(code: str) -> str:
    """A picture (PNG) of the squares of a code, eight points each, with white around them."""
    bits = base64.b64decode(code)
    n, k, edge, rows = math.isqrt(len(bits) * 8), 8, 4, []
    for y in range(-edge, n + edge):
        dark = (0 <= y < n and 0 <= x < n and bits[(y * n + x) >> 3] & (128 >> ((y * n + x) & 7)) for x in range(-edge, n + edge))
        rows += [b"\0" + b"".join((b"\x00" if d else b"\xff") * k for d in dark)] * k

    def part(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    side = (n + 2 * edge) * k
    parts = (part(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0)), part(b"IDAT", zlib.compress(b"".join(rows))), part(b"IEND", b""))
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"".join(parts)).decode()


class Safari:
    def __init__(self, udid: str) -> None:
        self.at = ""
        want = {"browserName": "Safari", "platformName": "iOS", "safari:useSimulator": True, "safari:deviceUDID": udid}
        self.at = f"/session/{self.ask('POST', '/session', {'capabilities': {'alwaysMatch': want}})['sessionId']}"
        self.ask("POST", "/timeouts", {"script": 120_000, "pageLoad": 120_000})

    def ask(self, method: str, path: str, body: dict | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        r = urllib.request.Request(f"http://127.0.0.1:{DRIVER}{self.at}{path}", data, {"content-type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(r, timeout=400) as a:
                return json.loads(a.read())["value"]
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{path}: {e.read().decode(errors='replace')[:600]}") from None

    def run(self, script: str, *args: Any) -> Any:
        return self.ask("POST", "/execute/sync", {"script": script, "args": list(args)})

    def go(self, url: str) -> None:
        self.ask("POST", "/url", {"url": url})

    def text(self) -> str:
        return self.run("return document.body ? document.body.innerText : ''") or ""

    def until(self, what: str, seconds: int = 60, not_these: tuple[str, ...] = ()) -> float:
        start = time.monotonic()
        while time.monotonic() - start < seconds:
            text = self.text()
            if what in text:
                return time.monotonic() - start
            if wrong := [x for x in not_these if x in text]:
                raise RuntimeError(f"«{wrong[0]}» instead of «{what}»: {self.run(PROBLEM)}\n{text[-900:]}")
            time.sleep(0.5)
        raise RuntimeError(f"no «{what}» in {seconds}s:\n{self.text()[-900:]}")

    def press(self, name: str) -> None:
        if not self.run("const b = [...document.querySelectorAll('button,a')].find((b) => b.innerText.trim() === arguments[0]); b?.click(); return !!b", name):
            raise RuntimeError(f"no button «{name}»:\n{self.text()[-900:]}")

    def show(self, code: str) -> None:
        """The code of a pairing, as a photo of it."""
        s = """const bytes = Uint8Array.from(atob(arguments[0]), (c) => c.charCodeAt(0)), files = new DataTransfer();
            files.items.add(new File([bytes], 'code.png', { type: 'image/png' }));
            const input = document.querySelector('input[type=file]'); input.files = files.files;
            input.dispatchEvent(new Event('change', { bubbles: true }))"""
        self.run(s, photo(code))

    def write(self, where: str, text: str) -> None:
        """As a person types it: React sees the change only through the element's own setter."""
        s = """const i = document.querySelector(arguments[0]); if (!i) return false;
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, arguments[1]);
            i.dispatchEvent(new Event('input', { bubbles: true })); return true"""
        if not self.run(s, where, text):
            raise RuntimeError(f"nowhere to write: {where}")


# {"goldseeker":1,"repo":"G-Developerr/GoldSeeker-Data","token":"github_pat_…","key":"AAAA…"}: made up, opens nothing.
CODE = (
    "/goRjkS/wWxZClfQbo1ZPjRrt1sk7Ksl26PPv3FC7BZtcQuRB/qqqqqq/gBBPFbBAPvAu+Tq1Rj3oGnulSaPtU6YcPsiYA3QJTz7ZXpxuGzMCSr4"
    "QWOKcNbU3R5rIgtIolr/HWT5/5OceBsnLDm5+G9sf4kwlK8DWGM9axI9F6lpQSfTnMGj/ia/oOv/0cm8ZoMQyoCyrh6snHepGkrEc/nw+sC/YDti"
    "06gKHn1lZXe7vIqJOvIqIC1gy03ky3MaiUnJimv1/nOZKiCxCE0QOqv8DQETzqIUrI/WsRJmkhcz8nkHp+UwzqkaB7xHb47i5XdzSSLi8K/uSf6A"
    "R6sY5MQ/tZCszKpwTWBHUPErr+Q+c9/t1UkZvGZG6+GLF+TRBRZkXMJp/o14lIoTgA=="
)
NOTE = "να δω πώς πάει η δοκιμή"
PROBLEM = "document.querySelectorAll('details').forEach((d) => (d.open = true)); return document.querySelector('pre')?.innerText ?? ''"
FAILED = ("Το GoldSeeker δεν άνοιξε",)
LINK = "const a = document.querySelector(`a[href='${arguments[0]}']`); a?.click(); return !!a"
PAGES = ("portfolio", "watchlist", "finance", "market", "opportunities", "check", "journal", "notifications", "agent", "tax", "paper", "backtesting", "devices")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    Host.site, pictures = Path(args[0]).resolve(), Path(args[1]) if len(args) > 1 else None
    host = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Host)
    threading.Thread(target=host.serve_forever, daemon=True).start()

    udid, name = an_iphone()
    say(f"{name} starts")
    subprocess.run(["xcrun", "simctl", "boot", udid], check=False, capture_output=True)
    xcrun("bootstatus", udid, "-b")
    say("it is on")

    def picture(what: str) -> None:
        if pictures:
            pictures.mkdir(parents=True, exist_ok=True)
            xcrun("io", udid, "screenshot", str(pictures / f"{what}.png"))

    failed = None
    s = d = None
    try:
        d = driver()
        for left in (4, 3, 2, 1, 0):
            try:
                s = Safari(udid)
                break
            except (RuntimeError, OSError) as e:  # the simulator is still busy with its first minutes
                if not left:
                    raise
                say(f"once more: {str(e)[:200]}")
                d.terminate()  # and the Safari of the first try is still paired with it
                subprocess.run(["xcrun", "simctl", "terminate", udid, "com.apple.mobilesafari"], check=False, capture_output=True, timeout=120)
                time.sleep(30)
                d = driver()
        assert s
        say("Safari is open")
        s.go(f"http://localhost:{PORT}{BASE}")
        s.until("Προσθήκη στην οθόνη Αφετηρίας")
        say(s.run("return [navigator.userAgent, 'secure ' + isSecureContext, 'worker ' + !!navigator.serviceWorker, 'subtle ' + !!crypto.subtle, 'camera ' + !!navigator.mediaDevices].join(' · ')"))
        picture("1-install")
        s.run("localStorage.setItem('goldseeker:nav-folded', '[]')")  # every link of the menu is there
        s.press("Άνοιγμα εδώ, χωρίς εγκατάσταση")
        say(f"opened the first time in {s.until('Σύνδεση με τον υπολογιστή σου', 240, FAILED):.1f}s")
        say("kept on the phone: " + str(s.run("return !!navigator.serviceWorker?.controller")))
        say(memory())
        picture("2-pairing")
        if "--internet" in sys.argv:
            s.show(CODE)
            s.until("Το GitHub δεν δέχεται πια το κλειδί", 60, ("Δεν βρήκα τον κωδικό", "δεν έχει στείλει ακόμα αντίγραφο"))
            say("GitHub heard the key of the pairing")
            s.press("Σύνδεση από την αρχή")
            s.until("Σύνδεση με τον υπολογιστή σου")
        s.press("Δοκιμή χωρίς σύνδεση, με άδεια εφαρμογή")
        say(f"the app is here in {s.until('Ημερήσια Σύνοψη', 90, FAILED):.1f}s")
        time.sleep(3)
        picture("3-first-page")

        wrong = []
        for page in PAGES:
            start = time.monotonic()
            if not s.run(LINK, BASE + page):
                wrong.append(f"{page}: no link")
                continue
            while not s.run("return location.pathname.replace(/\\/$/, '') === arguments[0] && !!document.querySelector('main h1') && !document.querySelector('main .animate-spin')", BASE + page):
                if time.monotonic() - start > 40:
                    wrong.append(f"{page}: does not finish")
                    break
                time.sleep(0.2)
            took = time.monotonic() - start
            time.sleep(0.4)
            over = s.run("return document.documentElement.scrollWidth - document.documentElement.clientWidth")
            if over > 1:
                wrong.append(f"{page}: {over}px wider than the screen")
            if any(x in s.text() for x in ("undefined", "NaN", "[object Object]", "Κάτι δεν πήγε καλά", "δεν απάντησε. Κλείσε")):
                wrong.append(f"{page}: {s.text()[-300:]}")
            lines.append(f"        {page} {took:.1f}s")
        say("pages: " + ("; ".join(wrong) or "all fine"))
        picture("4-devices")

        s.run(LINK, BASE + "notifications")
        s.until("Υπενθυμίσεις")
        s.press("Νέα υπενθύμιση")
        s.write("#reminders form input", NOTE)
        s.press("Βάλε την υπενθύμιση")
        s.until(NOTE, 30)
        say("a reminder is written")

        if "--internet" in sys.argv:
            s.run(LINK, BASE + "devices")
            s.until("Έρευνα από το κινητό")
            s.press("Έρευνα τώρα")
            s.until("Ψάχνω την αγορά…", 20)
            say(f"a real scan took {s.until('Έρευνα τώρα', 900):.0f}s, " + ("but did not finish" if "δεν τελείωσε εδώ" in s.text() else "finished"))
            say(memory())
            picture("5-after-scan")
            s.run(LINK, BASE + "research")
            time.sleep(4)
            say("research: " + " | ".join(s.text().split("\n"))[-900:])
            s.run(LINK, BASE + "data-sources")
            time.sleep(4)
            say("sources: " + " | ".join(s.text().split("\n"))[-1500:])

        host.shutdown()
        host.server_close()
        s.go(f"http://localhost:{PORT}{BASE}")
        say(f"opened without the host in {s.until('Ημερήσια Σύνοψη', 120, FAILED):.1f}s")
        picture("6-without-internet")
        s.run(LINK, BASE + "notifications")
        s.until(NOTE, 30)
        say("and the reminder is still there")
        if wrong:
            failed = "; ".join(wrong)
    except Exception as e:  # noqa: BLE001 - the picture and the lines are what helps
        failed = str(e)
        picture("failed")
    finally:
        if s:
            with contextlib.suppress(Exception):  # it is over anyway
                s.ask("DELETE", "")
        if d:
            d.terminate()
    if failed:
        say(f"FAILED {failed}")
    if pictures:
        (pictures / "lines.txt").write_text("\n".join(lines), "utf-8")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
