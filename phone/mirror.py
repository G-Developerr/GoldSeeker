"""Public pages that do not answer a phone's browser directly, copied as they are for GoldSeeker on the iPhone.

Runs in the free GitHub Actions of the public page's repository. Only public, impersonal data: the same list for
everybody, no key, nothing of the owner. A source that does not answer keeps its older copy with its older time, and
the phone does not use it once it is too old.

    python mirror.py <folder>
"""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

NEWS, PRICES, LISTS = 24, 6, 72  # hours that a copy is worth something
SOURCES = {
    "https://www.coindesk.com/arc/outboundfeeds/rss/": NEWS,
    "https://cointelegraph.com/rss": NEWS,
    "https://decrypt.co/feed": NEWS,
    "https://blog.ethereum.org/en/feed.xml": NEWS,
    "https://futures.kraken.com/derivatives/api/v3/tickers": PRICES,
    "https://fapi.binance.com/fapi/v1/premiumIndex": PRICES,
    "https://fapi.binance.com/fapi/v1/fundingInfo": PRICES,
    "https://revx.revolut.com/api/1.0/public/tickers?region=EEA": LISTS,
}
MOST = 5_000_000


def read(url: str) -> tuple[bytes, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; public-mirror)", "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=40) as r:
        body = r.read(MOST + 1)
        if r.status != 200 or not body or len(body) > MOST:
            raise OSError(f"{r.status}, {len(body)} bytes")
        return body, r.headers.get("content-type", "application/octet-stream")


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    index = folder / "index.json"
    files = json.loads(index.read_text("utf-8"))["files"] if index.is_file() else {}
    files = {url: f for url, f in files.items() if url in SOURCES and (folder / f["file"]).is_file()}
    for url, hours in SOURCES.items():
        name = hashlib.sha256(url.encode()).hexdigest()[:16]
        try:
            body, kind = read(url)
        except Exception as e:  # noqa: BLE001 - one source must not stop the others
            print(f"{url}: {type(e).__name__} {e}")
            continue
        (folder / name).write_bytes(body)
        files[url] = {"file": name, "at": datetime.now(UTC).isoformat(timespec="seconds"), "hours": hours, "type": kind}
        print(f"{url}: {len(body)}")
    index.write_text(json.dumps({"files": files}, indent=1), "utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
