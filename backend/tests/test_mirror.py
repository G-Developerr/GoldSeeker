# ruff: noqa: E501
"""phone/mirror.py: the public copy that a phone reads, instead of the pages that do not answer a browser."""

import importlib.util
import json
from pathlib import Path

import pytest

from app.providers import rss

spec = importlib.util.spec_from_file_location("mirror", Path(__file__).resolve().parents[2] / "phone" / "mirror.py")
assert spec and spec.loader
mirror = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mirror)

RSS = """<?xml version="1.0"?><rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>All</title>
<item><title>Bridge &amp;amp; wallet &lt;b&gt;hacked&lt;/b&gt;</title><link><![CDATA[https://news.example/a?utm_source=rss&id=7]]></link>
<pubDate>Sat, 26 Dec 2026 12:00:00 +0000</pubDate><description><![CDATA[<p>One &lt;two&gt; &amp; three</p>""" + "long " * 300 + """]]></description>
<content:encoded><![CDATA[THE WHOLE ARTICLE]]></content:encoded></item>
<item><title>No link</title></item>
<item><title>Second</title><link>https://news.example/b</link></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Upgrade</title><link href="https://blog.example/up"/><link href="https://blog.example/other"/>
<updated>2026-12-20T10:00:00Z</updated><summary>Short</summary><content>THE WHOLE ARTICLE</content></entry></feed>"""


@pytest.mark.parametrize("feed", [RSS, ATOM])
def test_the_phone_reads_the_same_news_as_the_computer(feed: str) -> None:
    small = mirror.headlines(feed.encode())
    assert rss.parse_feed("x", small) == rss.parse_feed("x", feed.encode()) != []
    assert b"THE WHOLE ARTICLE" not in small


def test_a_source_that_fails_keeps_its_older_copy_and_its_older_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    feed, prices = "https://decrypt.co/feed", "https://fapi.binance.com/fapi/v1/premiumIndex"

    def read(url: str) -> tuple[bytes, str]:
        if url not in answers:
            raise OSError("403")
        return answers[url], "text/plain"

    monkeypatch.setattr(mirror, "read", read)
    answers = {feed: RSS.encode(), prices: b"[]"}
    mirror.main(tmp_path)
    first = json.loads((tmp_path / "index.json").read_text("utf-8"))["files"]
    assert set(first) == {feed, prices} and first[feed]["hours"] == 24 and first[prices]["hours"] == 6
    answers = {feed: b"<html>a page that asks whether you are a robot</html>", prices: b"[1]"}
    mirror.main(tmp_path)
    then = json.loads((tmp_path / "index.json").read_text("utf-8"))["files"]
    assert then[feed] == first[feed] and (tmp_path / then[prices]["file"]).read_bytes() == b"[1]"
    assert b"Second" in (tmp_path / then[feed]["file"]).read_bytes()


def test_everything_the_app_asks_that_way_is_in_the_copy() -> None:
    boot = (Path(__file__).resolve().parents[2] / "phone" / "boot.py").read_text("utf-8")
    for f in rss.FEEDS:
        assert f"{f.base_url}{f.path}" in mirror.SOURCES
    assert not [u for u in mirror.SOURCES if u.split("/")[2] in boot], "a source is asked directly or read from the copy, not both"
