"""Official RSS feeds of crypto news sites (free, keyless).

Feeds are untrusted input: parsed with defusedxml (no entity expansion, no external entities),
HTML stripped from every text field, only https links kept, sizes capped. Headlines are shown to
the owner as links; they are never fed to an AI as instructions.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from defusedxml import ElementTree

from app.providers.base import HttpProvider, ProviderDataError

log = logging.getLogger("goldseeker.rss")


@dataclass(frozen=True)
class Feed:
    key: str
    label: str
    base_url: str
    path: str


FEEDS: tuple[Feed, ...] = (
    Feed("coindesk", "CoinDesk", "https://www.coindesk.com", "/arc/outboundfeeds/rss/"),
    Feed("cointelegraph", "Cointelegraph", "https://cointelegraph.com", "/rss"),
    Feed("decrypt", "Decrypt", "https://decrypt.co", "/feed"),
    Feed("ethereum_blog", "Ethereum Foundation Blog", "https://blog.ethereum.org", "/en/feed.xml"),
)
FEED_LABEL = {f.key: f.label for f in FEEDS}


@dataclass(frozen=True)
class Headline:
    source: str
    title: str
    url: str
    summary: str | None
    published_at: datetime | None


def plain(text: str | None, limit: int) -> str | None:
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
    return cleaned[:limit] or None


def _date(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        d = parsedate_to_datetime(text.strip())  # RSS 2.0
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))  # Atom
        except ValueError:
            return None
    try:
        return d.astimezone(UTC) if d.tzinfo else d.replace(tzinfo=UTC)
    except OverflowError:  # a date at the edge of the calendar
        return None


def clean_url(url: str) -> str:
    """Drop tracking parameters so the same article is stored once."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _headline(source: str, item: Any) -> Headline | None:
    fields: dict[str, str] = {}
    for child in item:
        name = _local(child.tag)
        if name == "link" and child.get("href"):
            fields.setdefault("link", child.get("href") or "")
        elif name not in fields:
            text = "".join(child.itertext())
            if text:
                fields[name] = text
    url = clean_url((fields.get("link") or "").strip())
    title = plain(fields.get("title"), 300)
    if not title or not url.startswith("https://") or len(url) > 1000:
        return None
    return Headline(
        source=source,
        title=title,
        url=url,
        summary=plain(fields.get("description") or fields.get("summary"), 600),
        published_at=_date(fields.get("pubDate") or fields.get("published") or fields.get("updated")),
    )


def parse_feed(source: str, body: bytes, limit: int = 60) -> list[Headline]:
    try:
        root = ElementTree.fromstring(body)
    except Exception as e:  # noqa: BLE001 - any parse problem means "bad feed"
        raise ProviderDataError(f"rss:{source}: invalid XML ({type(e).__name__})") from None
    out: list[Headline] = []
    for item in root.iter():
        if _local(item.tag) not in ("item", "entry"):
            continue
        try:
            headline = _headline(source, item)
        except Exception as e:  # noqa: BLE001 - untrusted input: a malformed item is dropped, not the feed
            log.info("rss:%s: item skipped (%s)", source, type(e).__name__)
            continue
        if headline is None:
            continue
        out.append(headline)
        if len(out) >= limit:
            break
    return out


class RssFeed(HttpProvider):
    key = "rss_news"
    requests_per_second = 1.0
    max_retries = 1

    def __init__(self, feed: Feed, **kw):  # type: ignore[no-untyped-def]
        self.feed = feed
        super().__init__(base_url=feed.base_url, **kw)

    def headlines(self) -> list[Headline]:
        f = self.get_bytes(self.feed.path, max_bytes=3_000_000)
        return parse_feed(self.feed.key, f.data)
