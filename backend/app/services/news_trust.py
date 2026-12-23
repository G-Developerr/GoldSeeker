# ruff: noqa: E501
"""How much weight a headline can carry: official, written by several outlets, one outlet, unconfirmed, opinion.

Plain rules on the title, the same every time. It judges the kind of claim, not whether it is true, and it changes
nothing else: a risk headline still counts as a risk with one source, because waiting for a second one costs more.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from app.models import NewsItem
from app.providers.rss import FEED_LABEL

OFFICIAL = {"ethereum_blog"}
TOGETHER = timedelta(hours=48)
MIN_SHARED = 4  # words, or three when they are half of the shorter title
MIN_SHARE = 0.4

LABEL_EL = {
    "official": "Επίσημη ανακοίνωση",
    "several": "Το γράφουν πολλές πηγές",
    "single": "Μία πηγή",
    "unconfirmed": "Ανεπιβεβαίωτο",
    "opinion": "Γνώμη ή πρόβλεψη",
    "sponsored": "Διαφήμιση",
}
SPONSORED = re.compile(r"\b(sponsored|press release|partner content|paid post|promoted)\b", re.I)
UNCONFIRMED = re.compile(
    r"\b(reportedly|rumou?rs?|rumou?red|unconfirmed|allegedly|alleged|sources? (say|said|close|familiar)|people familiar|"
    r"in talks|considering|weighs?|mulls?|said to)\b", re.I)  # fmt: skip
OPINION = re.compile(
    r"\b(price prediction|price analysis|predicts?|predictions?(?! markets?)|forecasts?|analysts?|strategists?|opinion|op-ed|could|might|here'?s (why|what|how)|"
    r"what('s| is) next|will .* (hit|reach|rally|crash|surge)|price target|bull case|bear case|on track to|poised to|set to (rally|surge|soar|crash)|"
    r"traders (eye|bet|expect)|charts? (suggests?|shows?|hints?))\b|\?\s*$", re.I)  # fmt: skip
COMMON = frozenset(
    "the and for with from that this into over after amid its his her their has have had was were are will new says said say more than "
    "crypto cryptocurrency bitcoin btc ethereum ether eth price prices market markets token tokens coin coins blockchain week today "
    "first how why what who as at by in of on to is it be an or up off out about could may can now just top".split()
)


def _words(title: str) -> frozenset[str]:
    found = re.findall(r"[a-z0-9][a-z0-9.$%]+", re.sub(r"['’]s\b", "", title.lower()))
    return frozenset(re.sub(r"(ing|ed|es|s)$", "", w.strip(".")) if w.isalpha() and len(w) > 4 else w.strip(".") for w in found if w not in COMMON and len(w) > 1)


def _same_story(a: frozenset[str], b: frozenset[str]) -> bool:
    shared = len(a & b)
    shorter = min(len(a), len(b))
    return shared >= MIN_SHARED and shared >= MIN_SHARE * shorter or shared == 3 and shared >= shorter / 2


def rate(items: Sequence[NewsItem], among: Sequence[NewsItem]) -> dict[int, dict[str, Any]]:
    """News id -> code, label and the other outlets with the same story. `among`: where to look for them."""
    known = [(n, n.published_at or n.fetched_at, _words(n.title)) for n in among]
    out = {}
    for n in items:
        at, words = n.published_at or n.fetched_at, _words(n.title)
        others = sorted({
            FEED_LABEL.get(o.source, o.source) for o, when, w in known
            if o.source != n.source and abs(when - at) <= TOGETHER and _same_story(words, w)
        })  # fmt: skip
        if n.source in OFFICIAL:
            code = "official"
        elif SPONSORED.search(n.title):
            code = "sponsored"
        elif UNCONFIRMED.search(n.title):
            code = "unconfirmed"
        elif OPINION.search(n.title):
            code = "opinion"
        else:
            code = "several" if others else "single"
        out[n.id] = {"code": code, "label": LABEL_EL[code], "also": others}
    return out
