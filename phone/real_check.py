"""What the real address serves is what was built: every file of files.json, with its SHA-256 and a kind that a browser takes."""
import concurrent.futures
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request

AT, WANT = sys.argv[1].rstrip("/") + "/", sys.argv[2]


def get(path: str):
    for left in (4, 3, 2, 1, 0):
        try:
            r = urllib.request.Request(AT + path, headers={"User-Agent": "Mozilla/5.0 (page check)"})
            with urllib.request.urlopen(r, timeout=60) as a:
                return a.status, a.headers, a.read()
        except urllib.error.HTTPError as e:
            if not left or e.code == 404:
                return e.code, e.headers, b""
        except OSError as e:
            if not left:
                return 0, {}, str(e).encode()
        time.sleep(3)


start = time.monotonic()
while True:
    code, head, body = get(f"files.json?t={int(time.time())}")
    now = json.loads(body)["version"] if code == 200 else None
    if now == WANT or time.monotonic() - start > 900:
        break
    print("not yet:", code, now, flush=True)
    time.sleep(20)
print("files.json", code, now, "wanted", WANT, f"after {time.monotonic() - start:.0f}s")
if now != WANT:
    sys.exit("not the page that was built")
files = json.loads(body)["files"]
bad, kinds = [], {}
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    for name, (code, head, body) in zip(files, pool.map(get, files)):
        if code != 200 or hashlib.sha256(body).hexdigest() != files[name]["hash"]:
            bad.append(f"{name}: {code}, {len(body)} bytes")
        kinds.setdefault(name.rsplit(".", 1)[-1], set()).add(head.get("content-type"))
print(len(files), "files,", len(bad), "wrong", bad[:10])
for k, v in sorted(kinds.items()):
    print(" ", k, v)
for path in ("", "devices", "sw.js", "login", "does-not-exist"):
    code, head, body = get(path)
    print(f"/{path}", code, head.get("content-type"), head.get("cache-control"), len(body))
sys.exit(1 if bad else 0)
