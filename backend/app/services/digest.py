# ruff: noqa: E501
"""Ημερήσια Σύνοψη: the one page the owner opens. Everything important, from everywhere, in order.

Computed from the app's own records when the page opens: nothing is fetched, and nothing personal is
stored. The report that is kept for each day (daily_report.py) holds market facts only.

`top` is one list, most urgent first, and each coin appears in it once with all its reasons. It never
says buy or sell. `title` never contains an amount (it may leave the app as a message); `text` may.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.core.device import on_phone
from app.core.format import coin_price, eur
from app.core.timeutil import athens_local
from app.models import (
    AssetAssessment,
    AssetFundamentals,
    AssetSparkline,
    NewsItem,
    Notification,
    ResearchCycle,
    SpendRequest,
    User,
    Venue,
    Wallet,
    WeeklyReview,
)
from app.providers.rss import FEED_LABEL
from app.services import (
    account_safety,
    actuals,
    cooling,
    daily_report,
    day_result,
    entries,
    events,
    fundamentals,
    guard,
    health,
    journal,
    landscape,
    live_prices,
    monthly_plan,
    news,
    news_trust,
    own_coins,
    portfolio,
    pulse,
    race,
    reminders,
    revolut_link,
    risk,
    scoring,
    spend_guard,
    supply,
    tax,
    today,
    truth,
    tuck,
    watchlist,
)
from app.services.app_settings import get_setting, set_setting
from app.services.filters import REASON_EL

LEVELS = tuck.LEVELS
DAY = timedelta(hours=24)
BIG_MOVE = 8.0  # percent in 24 hours
BIG_BTC_MOVE = 5.0  # Bitcoin takes the others with it
WEEK_MOVE = 20.0
DEEP_LOSS = -10.0  # percent of the cost, all open positions together
SCORE_MOVE = 10
NEAR = 3.0  # percent from a level
NEWS_LINES = 3
MARKET_NEWS = 6
MOVERS = 4
OLD_PRICE = timedelta(hours=6)


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v:+.1f}%".replace(".", ",").replace("-", "−")


def _n(n: int, one: str, many: str) -> str:
    return f"1 {one}" if n == 1 else f"{n} {many}"


def _item(level: str, area: str, title: str, text: str, link: str, cta: str) -> dict[str, Any]:
    return {"level": level, "area": area, "title": title, "text": text, "link": link, "cta": cta}


def _yesterday(db: Session, cycle: ResearchCycle) -> ResearchCycle | None:
    """The last finished scan at least 20 hours before this one, and not older than three days."""
    return db.scalars(
        select(ResearchCycle).where(ResearchCycle.status.in_(("completed", "partial")),
                                    ResearchCycle.started_at <= cycle.started_at - timedelta(hours=20),
                                    ResearchCycle.started_at >= cycle.started_at - timedelta(days=3))
        .order_by(ResearchCycle.started_at.desc()).limit(1)
    ).first()


def _rows(db: Session, cycle: ResearchCycle | None, ids: list[str]) -> dict[str, AssetAssessment]:
    if cycle is None or not ids:
        return {}
    return {a.coingecko_id: a for a in db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id, AssetAssessment.coingecko_id.in_(ids)))}


def _day_pct(a: AssetAssessment | None, price: float | None, at: datetime | None, now: datetime) -> float | None:
    """The change of 24 hours for this price. The research measured it for its own price: when a newer price is shown,
    the start is taken from the research and the end is the newer price. From an old scan nothing can be said."""
    if a is None or a.change_24h_pct is None or a.change_24h_pct <= -100:
        return None
    if at == a.price_retrieved_at or price is None or not a.price_eur:
        return a.change_24h_pct
    if a.price_retrieved_at is None or now - a.price_retrieved_at > OLD_PRICE:
        return None
    return (price / (a.price_eur / (1 + a.change_24h_pct / 100)) - 1) * 100


def _now(a: AssetAssessment, now: datetime) -> dict[str, Any]:
    """Price and move of a researched coin as they are now, the same way for the owner's coins and for the market."""
    price, at = live_prices.of(a)
    stale = price is None or at is None or now - at > OLD_PRICE
    r = pulse.of(a.coingecko_id, now)
    moved = pulse.moves(r, price, now)["24h"] if r and price and not stale else None
    return {"price_eur": price, "price_at": at, "stale": stale, "change_24h_pct": moved if moved is not None else _day_pct(a, price, at, now)}


# ---------------------------------------------------------------- news


def _headline(n: NewsItem, trust: dict[int, dict[str, Any]], coin: news.CoinAlias | None = None) -> dict[str, Any]:
    """`severity`: from the title only. `about_coin`: the title names this coin next to the danger."""
    said = [f for f in news.risk_flags(n.title) if f in _flags(n)]
    return {
        "id": n.id, "title": n.title, "url": n.url, "source": FEED_LABEL.get(n.source, n.source), "published_at": n.published_at or n.fetched_at,
        "symbols": n.symbols or [], "flags_el": [news.RISK_LABEL.get(f, f) for f in said],
        "severity": "critical" if any(news.RISK_SEVERITY.get(f) == "critical" for f in said) else "warning" if said else None,
        "about_coin": bool(coin and news.about_coin(n, coin)),
        "trust": trust[n.id],
    }  # fmt: skip


def _flags(n: NewsItem) -> list[str]:
    """Headlines stored by an earlier version may carry a risk that has nothing to do with crypto."""
    return news.story_flags(n.title, n.summary, n.symbols or [])


def _recent(db: Session, now: datetime) -> list[NewsItem]:
    since = now - news.RISK_WINDOW
    rows = db.scalars(select(NewsItem).where(NewsItem.fetched_at >= since).order_by(NewsItem.published_at.desc().nulls_last(), NewsItem.id.desc()).limit(600))
    return [n for n in rows if n.published_at is None or n.published_at >= since]


# ---------------------------------------------------------------- the owner's coins


def _coins(db: Session, user: User, now: datetime, cycle: ResearchCycle | None, before: ResearchCycle | None,
           recent: list[NewsItem], trust: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:  # fmt: skip
    mine = own_coins.of_user(db, user)
    ids = [c.coingecko_id for c in mine if c.coingecko_id]
    rows, old = _rows(db, cycle, ids), _rows(db, before, ids)
    watched = {w["coingecko_id"]: w for w in watchlist.items(db, user, now)}
    summary = portfolio.summary(db, user, record_snapshot=False)
    holding = {h["coingecko_id"] or f"?{h['symbol']}": h for h in summary["holdings"]}
    stops = guard.stops(db, user, now)
    lines = {s.coingecko_id: s.points for s in db.scalars(select(AssetSparkline).where(AssetSparkline.coingecko_id.in_(ids)))} if ids else {}
    out = []
    for c in mine:
        key = c.coingecko_id or f"?{c.symbol}"
        a, b, w, h = rows.get(key), old.get(key), watched.get(key), holding.get(key)
        if "real" in c.kinds and h is None and len(c.kinds) == 1:
            continue  # what a sale left behind, under a cent
        t = (a.technical or {}) if a else {}
        price, at = (a.price_eur, a.price_retrieved_at) if a else (None, None)
        if a and (live := live_prices.newest(c.coingecko_id, at)):
            price, at = live.price_eur, live.at
        if price is None and h and h["price_eur"] is not None:
            price, at = h["price_eur"], h["price_retrieved_at"]
        stale = price is None or at is None or now - at > OLD_PRICE
        level = watchlist.reference(db, a.coingecko_id, cycle.id, cycle.started_at, at != a.price_retrieved_at) if a and cycle else None
        kept = db.get(AssetFundamentals, c.coingecko_id) if c.coingecko_id else None
        flags = [f for f in fundamentals.view(db, kept)["red_flags"] if not f["code"].startswith("news_")] if kept else []
        symbol, name = (a.symbol, a.name) if a else (c.symbol, c.name)
        about = [n for n in recent if symbol in (n.symbols or [])]
        alias = news.CoinAlias(symbol, name)
        about.sort(key=lambda n: not news.about_coin(n, alias))  # its own risks first, then the newest
        # Between two scans: the hourly reading of the same engine (services/pulse.py).
        r = pulse.of(c.coingecko_id, now)
        scanned = a.price_retrieved_at if a else None
        hour = r.now if r and (scanned is None or r.at >= scanned) else None
        moved = pulse.moves(r, price, now) if r and price and not stale else {"1h": None, "24h": None}
        if hour:
            t = {**t, "support_eur": hour["support_eur"], "resistance_eur": hour["resistance_eur"], "rsi_14": hour["rsi_14"], "change_30d_pct": hour["change_30d_pct"]}
        usd = landscape.price_usd(db, a) if a else None
        own = stops.get(c.coingecko_id) if h else None
        broken = own is not None and (own.broken_at is not None or (not stale and price is not None and price <= own.stop_eur))
        ev = scoring.explain(a.evaluation) if a else None
        coin: dict[str, Any] = {
            "coingecko_id": c.coingecko_id, "symbol": symbol, "name": name, "kinds": c.kinds, "has_page": a is not None,
            "price_eur": price, "price_at": at, "price_stale": stale,
            "change_1h_pct": moved["1h"], "big_1h_pct": pulse.bars(r)[0] if r else None, "checked_at": r.at if r else None,
            "score_now": hour["score"] if hour and hour["sufficient_data"] else None,
            "change_24h_pct": moved["24h"] if moved["24h"] is not None else _day_pct(a, price, at, now), "change_7d_pct": a.change_7d_pct if a else None, "change_30d_pct": t.get("change_30d_pct"),
            "status": a.status if a else None, "waits_for_btc": bool(a and entries.TREND & set(a.reasons or [])), "status_before": b.status if b else None,
            "technical_score": a.technical_score if a else None, "score_before": b.technical_score if b else None,
            "composite_score": a.composite_score if a else None, "candidate": bool(a and a.stage == "candidate"),
            "support_eur": t.get("support_eur"), "resistance_eur": t.get("resistance_eur"), "invalidation_eur": level or t.get("invalidation_eur"),
            "stop_eur": own.stop_eur if own else None, "stop_broken": broken,
            "stop_broken_at": own.broken_at if own else None,
            "above_ema200": hour["above_ema200"] if hour and hour["above_ema200"] is not None else t["price"] > t["ema_200"] if t.get("price") and t.get("ema_200") else None, "rsi_14": t.get("rsi_14"),
            "funding": landscape.funding_of(db, symbol, usd) if usd else None,
            "vetoes_el": (ev or {}).get("vetoes_el", []), "red_flags": [{"code": f["code"], "label": f["label"], "severity": f["severity"]} for f in flags],
            "news": [_headline(n, trust, alias) for n in about[:NEWS_LINES]], "news_count": len(about),
            "alerts": w["alerts"] if w else [], "series": lines.get(key, []),
            # Why there is no analysis, when there is none.
            "missing": None if t.get("sufficient_data") else "Μπήκε μετά την τελευταία σάρωση. Θα αναλυθεί στην επόμενη." if a is None
            else "; ".join(REASON_EL.get(r, r) for r in a.reasons or []) or "Λίγο ιστορικό τιμών.",
            "holding": {k: h[k] for k in ("quantity", "value_eur", "cost_eur", "unrealized_eur", "unrealized_pct", "weight_pct")} if h and "weight_pct" in h
            else {**{k: h[k] for k in ("quantity", "value_eur", "cost_eur", "unrealized_eur", "unrealized_pct")}, "weight_pct": None} if h else None,
        }  # fmt: skip
        found = _judge(coin)
        coin["level"], coin["reasons"] = (found[0][0] if found else None), [text for _, text in found]
        coin["strong"] = [text for level, text in found if level in STRONG]
        coin["text"] = _sentence(coin)
        out.append(coin)
    return out


STRONG = ("urgent", "important")


def _judge(c: dict[str, Any]) -> list[tuple[str, str]]:
    """How much this coin wants the owner today, and why. For what is bought everything weighs one step more."""
    held = "real" in c["kinds"] or "wallet" in c["kinds"]
    found: list[tuple[str, str]] = []

    def add(level: str, text: str) -> None:
        found.append((level, text))

    codes = {a["code"] for a in c["alerts"]}
    price, inv = c["price_eur"], c["invalidation_eur"]
    stop = c["stop_eur"]
    if c["stop_broken"]:
        at = c["stop_broken_at"]
        old = at is not None and utcnow() - at >= guard.NEWS_FOR  # news once, then a reminder
        back = price is not None and not c["price_stale"] and price > stop  # it broke, was kept, and the price came back
        if back and at is not None:
            add("important", f"έσπασε το stop του στις {athens_local(at):%d/%m} και η τιμή ξαναγύρισε πάνω του")
        else:
            add("important" if old else "urgent", f"κάτω από το stop του από τις {athens_local(at):%d/%m}" if old else "έπεσε κάτω από το stop του")
    elif stop and price is not None and not c["price_stale"] and price <= stop * (1 + guard.NEAR / 100):
        add("important", "πολύ κοντά στο stop του")
    elif price is not None and not c["price_stale"] and inv and not (stop and stop >= inv):
        if price <= inv:
            add("urgent" if held else "important", "έσπασε το κάτω όριό του")
        elif price <= inv * (1 + NEAR / 100):
            add("important" if held else "info", "πολύ κοντά στο κάτω όριό του")
    for code in ("below", "above"):
        if code in codes:
            add("urgent", watchlist.ALERT_TITLE[code])
    worst = next((n for n in c["news"] if n["severity"] == "critical" and n["about_coin"]), None)
    if worst:
        add("urgent" if held else "important", f"είδηση κινδύνου ({worst['flags_el'][0]})")
    serious = [f for f in c["red_flags"] if f["severity"] == "critical"]
    if serious:
        add("urgent" if held else "important", serious[0]["label"][:1].lower() + serious[0]["label"][1:])
    if any(f["code"] == "inflation" for f in c["red_flags"]):
        add("important" if held else "info", "μπήκαν νέα νομίσματα στην κυκλοφορία")
    if any(f["code"] == "unlock_soon" for f in c["red_flags"]):
        add("important" if held else "info", "πλησιάζουν νέα νομίσματα στην κυκλοφορία")
    hour, day, week = c["change_1h_pct"], c["change_24h_pct"], c["change_7d_pct"]
    if hour is not None and abs(hour) >= c["big_1h_pct"]:
        add("urgent" if held and hour < 0 else "important", f"{_pct(hour)} την τελευταία ώρα")
    if day is not None and abs(day) >= BIG_MOVE:
        add("important", f"{_pct(day)} σε 24 ώρες")
    elif week is not None and abs(week) >= WEEK_MOVE:
        add("important" if held else "info", f"{_pct(week)} σε 7 ημέρες")
    if c["status"] and c["status_before"] and c["status"] != c["status_before"]:
        add("important" if held or c["status"] == "HIGH RISK" else "info",
            f"από «{daily_report.STATUS_EL.get(c['status_before'], c['status_before'])}» σε «{daily_report.STATUS_EL.get(c['status'], c['status'])}»")
    elif held and c["status"] == "HIGH RISK":
        add("important", "η έρευνα το βλέπει ως υψηλό ρίσκο")
    now_, was = c["technical_score"], c["score_before"]
    if now_ is not None and was is not None and abs(now_ - was) >= SCORE_MOVE:
        add("info", f"η εικόνα της τιμής πήγε από {was} σε {now_} στα 100")
    res = c["resistance_eur"]
    if held and price is not None and res and price < res <= price * (1 + NEAR / 100):
        add("info", "κοντά στο πάνω όριό του")
    if held and c["funding"] and c["funding"]["crowded"] == "buyers":
        add("info", "πολλοί ποντάρουν με δανεικά στην άνοδο")
    found.sort(key=lambda x: LEVELS.index(x[0]))
    return found


def _sentence(c: dict[str, Any]) -> str:
    """The coin in plain words."""
    if c["missing"]:
        return c["missing"] if c["missing"].endswith(".") else f"Δεν αναλύθηκε: {c['missing']}."
    parts = []
    if c["above_ema200"] is not None:
        parts.append("Τους τελευταίους μήνες ανεβαίνει" if c["above_ema200"] else "Τους τελευταίους μήνες πέφτει")
    price, inv, res = c["price_eur"], c["invalidation_eur"], c["resistance_eur"]
    if price and c["stop_eur"]:
        parts.append(f"{_plain((price / c['stop_eur'] - 1) * 100)} πάνω από το stop σου ({coin_price(c['stop_eur'])})" if not c["stop_broken"] else f"έσπασε το stop σου ({coin_price(c['stop_eur'])})")
    elif price and inv:
        parts.append(f"{_plain((price / inv - 1) * 100)} πάνω από το κάτω όριό του ({coin_price(inv)})" if price > inv else f"έσπασε το κάτω όριό του ({coin_price(inv)})")
    if price and res and res > price:
        parts.append(f"πάνω όριο στα {coin_price(res)}, {_plain((res / price - 1) * 100)} πιο ψηλά")
    return (", ".join(parts) + "." if parts else "") or "Χωρίς ξεκάθαρα όρια τώρα."


def _plain(v: float) -> str:
    return f"{abs(v):.1f}%".replace(".", ",")


OWNED = {"real": "το έχεις αγορασμένο", "wallet": "σε πορτοφόλι σου", "paper": "εικονική θέση", "watch": "το παρακολουθείς"}


# The same thing said of many coins is one thing: "6 coins are under their stop", with the six inside it.
FOLD = 3
KINDS = {
    "stop": ("έπεσαν κάτω από το stop τους", "/guard", "Φύλακας"),
    "near_stop": ("είναι πολύ κοντά στο stop τους", "/guard", "Φύλακας"),
    "level": ("έσπασαν το κάτω όριό τους", "/portfolio", "Χαρτοφυλάκιο"),
    "near_level": ("είναι πολύ κοντά στο κάτω όριό τους", "/portfolio", "Χαρτοφυλάκιο"),
    "up": (f"ανέβηκαν πάνω από {BIG_MOVE:.0f}% σε 24 ώρες", "/market", "Αγορά"),
    "down": (f"έπεσαν πάνω από {BIG_MOVE:.0f}% σε 24 ώρες", "/market", "Αγορά"),
}


def _kind(c: dict[str, Any]) -> str | None:
    """Which of these is the only serious thing about the coin. With a second one it keeps its own line."""
    if len(c["strong"]) != 1:
        return None
    text, day = c["strong"][0], c["change_24h_pct"]
    if "stop του" in text:
        return "near_stop" if text.startswith("πολύ κοντά") else None if "ξαναγύρισε" in text else "stop"
    if "κάτω όριό του" in text:
        return "near_level" if text.startswith("πολύ κοντά") else "level"
    if text.endswith("σε 24 ώρες") and day is not None and abs(day) >= BIG_MOVE:
        return "up" if day > 0 else "down"
    return None


def fold(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Coins that say the same at the same level become one item that holds them in `parts`."""
    same: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for i in items:
        if i.get("kind"):
            same.setdefault((i["level"], i["kind"]), []).append(i)
    out, done = [], set()
    for i in items:
        key = (i["level"], i.get("kind") or "")
        parts = same.get(key, [])
        if len(parts) < FOLD:
            out.append(i)
        elif key not in done:
            done.add(key)
            text, link, cta = KINDS[key[1]]
            if link == "/portfolio" and not any(p["held"] for p in parts):
                link, cta = "/watchlist", "Παρακολούθηση"
            out.append({**_item(i["level"], "coin", f"{len(parts)} νομίσματα {text}: {', '.join(p['coin'] for p in parts)}", "", link, cta),
                        "coin": None, "kind": key[1], "says": [s for p in parts for s in p["says"]], "new": any(p.get("new") for p in parts), "parts": parts})
    return out


def _coin_items(coins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for c in coins:
        if c["level"] is None:
            continue
        details = [a["label"] for a in c["alerts"] if a["code"] in ("below", "above")]
        details += [f"«{n['title']}» ({n['source']}, {n['trust']['label'].lower()})" for n in c["news"] if n["severity"] == "critical" and n["about_coin"]][:1]
        details += [f["label"] for f in c["red_flags"] if f["code"] in supply.CODES]
        details.append(c["text"].rstrip("."))
        shown = c["reasons"][:3]
        out.append({"coin": c["symbol"], "held": "real" in c["kinds"] or "wallet" in c["kinds"], "kind": _kind(c), "says": [f"{c['symbol']}: {r}" for r in shown if r in c["strong"]], **_item(c["level"], "coin", f"{c['symbol']}: {', '.join(shown)}",
                         f"{OWNED[c['kinds'][0]][:1].upper()}{OWNED[c['kinds'][0]][1:]}. {'. '.join(details)}.",
                         f"/asset?id={c['coingecko_id']}" if c["coingecko_id"] and c["has_page"] else "/portfolio", "Δες το νόμισμα")})
    return out


# ---------------------------------------------------------------- the rest of the list

STEP_LEVEL = {"urgent": "urgent", "todo": "todo", "info": "info"}


def _records(db: Session, user: User, now: datetime, safety: dict[str, Any]) -> list[dict[str, Any]]:
    """Limits, waiting approvals, wallets, unfinished steps, the account."""
    out = [_item(STEP_LEVEL[s["level"]], "limits" if s["link"] == "/risk" else "step", s["text"], "", s["link"], s["cta"]) for s in today.standing(db, user, now)]
    if lesson := today._lessons(journal.entries(db, user), now):  # noqa: SLF001
        out.append(_item("todo", "step", lesson["text"], "", lesson["link"], lesson["cta"]))
    for r in db.scalars(select(SpendRequest).where(SpendRequest.status == "pending", SpendRequest.expires_at > now)):
        out.append(_item("important", "money", "Κανόνας #1: κάτι ζητά έγκριση για έξοδο",
                         f"Η υπηρεσία «{r.provider_key}» ζητά έως {eur(r.monthly_amount_eur)} τον μήνα. Χωρίς απάντησή σου η απάντηση είναι όχι.", "/rule-1", "Απάντησε"))
    for w in db.scalars(select(Wallet).where(Wallet.user_id == user.id)):
        moved = w.data.get("changed_at")
        if moved and now - datetime.fromisoformat(moved) <= 2 * DAY:
            out.append(_item("important", "wallet", f"Κίνηση στο πορτοφόλι «{w.data['label']}»", "Άλλαξε το υπόλοιπό του τις τελευταίες δύο ημέρες. Αν δεν το περίμενες, δες το αμέσως.", "/wallets", "Δες το"))
    for r in reminders.items(db, user):
        if reminders.waiting(r):
            out.append(_item("important", "reminder", f"Υπενθύμιση: {r.data['text']}", "", "/notifications#reminders", "Έγινε ή αργότερα"))
    out += _care(db, user, now)
    if on_phone():  # the account and its lock are the computer's
        pass
    elif safety["locked_until"]:
        out.append(_item("urgent", "security", "Η είσοδος κλειδώθηκε από λάθος κωδικούς", account_safety.NOT_YOU, "/security", "Ασφάλεια"))
    elif safety["failed_7d"] >= account_safety.MANY:
        out.append(_item("important", "security", f"{safety['failed_7d']} αποτυχημένες προσπάθειες σύνδεσης σε 7 ημέρες", account_safety.NOT_YOU, "/security", "Ασφάλεια"))
    if not safety["totp"] and not on_phone():
        out.append(_item("important", "security", "Ο λογαριασμός διαχειριστή δεν έχει 2FA", "Με κωδικό και από το κινητό, κανείς δεν μπαίνει ακόμα κι αν μάθει τον κωδικό σου. Θέλει δύο λεπτά.", "/security", "Ενεργοποίηση"))
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.kind == "paper", Notification.created_at >= now - DAY).order_by(Notification.id.desc()).limit(3)):
        out.append(_item("info", "paper", n.title, "Μόνο εικονικά χρήματα.", "/paper", "Δες το"))
    review = db.scalar(select(WeeklyReview.created_at).where(WeeklyReview.user_id == user.id).order_by(WeeklyReview.id.desc()).limit(1))
    if review and now - review <= 2 * DAY:
        out.append(_item("info", "step", "Η ανασκόπηση της εβδομάδας είναι έτοιμη", "", "/weekly", "Διάβασέ τη"))
    return out


def _care(db: Session, user: User, now: datetime) -> list[dict[str, Any]]:
    """The exchange, the plan of the month, the waits and the tax of the year."""
    out = []
    x = revolut_link.view(db)
    if x["error"]:
        out.append(_item("important", "step", "Η σύνδεση με το Revolut X δεν δουλεύει", x["error"], "/portfolio#revolut", "Δες τι φταίει"))
    elif x["attention"]:
        out.append(_item("todo", "step", f"{_n(x['attention'], 'κίνηση', 'κινήσεις')} από το Revolut X {'θέλει' if x['attention'] == 1 else 'θέλουν'} τη ματιά σου", "Δεν μπορεί να μπει στο Χαρτοφυλάκιο όπως είναι. Δες γιατί." if x["attention"] == 1 else "Δεν μπορούν να μπουν στο Χαρτοφυλάκιο όπως είναι. Δες γιατί.", "/portfolio#revolut", "Δες γιατί"))
    if not x["error"] and x["waiting"]:
        out.append(_item("todo", "step", f"{_n(x['waiting'], 'κίνηση', 'κινήσεις')} από το Revolut X {'περιμένει' if x['waiting'] == 1 else 'περιμένουν'} το ναι σου", "Διάλεξε ποιες μπαίνουν στο Χαρτοφυλάκιο.", "/portfolio#revolut", "Δες τες"))
    if monthly_plan.waiting(db, user, now):
        out.append(_item("todo", "step", "Το μηνιαίο σου πλάνο περιμένει", "Δες πόσο χωράει σήμερα στα όριά σου. Η αγορά γίνεται μόνο από εσένα.", "/plan", "Άνοιγμα"))
    for w in cooling.view(db, user, now)["items"]:
        link = f"/check?coin={w['coingecko_id']}"
        if w["status"] == "waiting":
            out.append(_item("info", "step", f"{w['symbol']}: περιμένεις 24 ώρες πριν αποφασίσεις", f"Έως {athens_local(w['until']):%d/%m, %H:%M}.", link, "Δες το"))
        elif w["side"] and now - w["until"] <= DAY:
            what = {"cheaper": "χαμηλότερη", "dearer": "υψηλότερη", "same": "ίδια"}[w["side"]]
            out.append(_item("info", "step", f"{w['symbol']}: πέρασαν οι 24 ώρες, η τιμή είναι {what}", f"Μεταβολή όσο περίμενες: {_pct(w['change_pct'])}.", link, "Δες το"))
    t = tax.build(db, user, now=now)
    if t["started"] and t["state"] != "under":
        over = t["state"] == "over"
        older = f" (μετά από {eur(t['used_losses_eur'])} παλιές ζημιές)" if Decimal(t["used_losses_eur"]) > 0 else ""
        out.append(_item("todo" if over else "important", "money", f"Το κέρδος του {t['year']} {'πέρασε' if over else 'πλησιάζει'} τα {eur(tax.FREE)}",
                         f"Μετράνε {eur(t['counts_eur'])}{older}. " + (f"Εκτίμηση φόρου ως τώρα: {eur(t['tax_eur'])}." if over else f"Απομένουν {eur(t['room_eur'])} πριν φορολογηθεί ολόκληρο."), "/tax", "Δες τον υπολογισμό"))
    return out


def _system(checks: list[dict[str, Any]], warnings: list[str], db: Session) -> list[dict[str, Any]]:
    out = []
    unknown = next((w.split(":", 1)[1].split(",") for w in warnings if w.startswith("venue_listing_unknown:")), None)
    if unknown:
        names = ", ".join(db.scalars(select(Venue.name).where(Venue.key.in_(unknown)))) or "η πλατφόρμα σου"
        out.append(_item("todo", "system", f"Πες μου ποια νομίσματα έχει: {names}", "Η πλατφόρμα δεν το δημοσιεύει. Βάλε τη λίστα μία φορά, για να μη σου δείχνω κάτι που δεν μπορείς να αγοράσεις εκεί.", "/venues", "Βάλε τη λίστα"))
    for c in checks if not on_phone() else ():
        # The backup has its own step above; a list that is missing was said just now; one scan that failed in
        # the week, or a source that rests, mends itself.
        if c["status"] not in ("critical", "warning") or c["key"] == "backup" or (c["link"] == "/venues" and unknown):
            continue
        if c["status"] == "warning" and c["key"] in ("research_week", "providers", "outcomes"):
            continue
        out.append(_item("important" if c["status"] == "critical" else "todo", "system", f"{c['title']}: θέλει προσοχή", c["detail"], c["link"] or "/health", "Δες τι φταίει"))
    return out


NEAR_TREND = 3.0  # percent between Bitcoin and its EMA200


def _guard_items(v: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    if v["waiting"]:
        out.append(_item("info", "money", "Τα stop σου ελέγχονται τώρα", "Σε ένα λεπτό θα φαίνεται εδώ αν έσπασε κάποιο.", "/guard", "Φύλακας"))
    if v["at_stops"]["over"]:
        out.append(_item("important", "money", "Τα stop μαζί ξεπερνούν το όριο ζημιάς του μήνα",
                         "Αν χτυπούσαν όλα την ίδια ημέρα, θα έχανες περισσότερα από το όριό σου. Μην προσθέσεις τίποτα πριν μικρύνει.", "/guard", "Φύλακας"))
    if v["pause_until"]:
        out.append(_item("important", "money", f"{v['losses_in_a_row']} πωλήσεις στη σειρά με ζημιά: παύση έως {athens_local(v['pause_until']):%d/%m}",
                         "Άφησε δύο ημέρες πριν από την επόμενη αγορά. Μετά από σερί ζημιών αγοράζουμε βιαστικά.", "/guard", "Φύλακας"))
    return out


def _market_items(db: Session, cycle: ResearchCycle, before: ResearchCycle | None, candidates: list[AssetAssessment], old: set[str]) -> list[dict[str, Any]]:
    out = []
    m, was = cycle.market or {}, (before.market or {}) if before else {}
    trend, trend_was = (m.get("btc_trend") or {}).get("state"), (was.get("btc_trend") or {}).get("state")
    if trend in ("above", "below") and trend_was in ("above", "below") and trend != trend_was:
        up = trend == "above"
        out.append(_item("important", "market", f"Το Bitcoin πέρασε {'πάνω' if up else 'κάτω'} από τον μέσο όρο 200 ημερών",
                         "Η εφαρμογή μπορεί ξανά να προτείνει αγορές." if up else "Η εφαρμογή δεν προτείνει νέες αγορές μέχρι να ξαναπεράσει πάνω.", "/research", "Κέντρο Έρευνας"))
    elif (gap := (m.get("btc_trend") or {}).get("gap_pct")) is not None and abs(gap) < NEAR_TREND:
        out.append(_item("info", "market", f"Το Bitcoin είναι μόλις {_plain(gap)} {'πάνω' if trend == 'above' else 'κάτω'} από τον μέσο όρο 200 ημερών",
                         "Εκεί αλλάζει η γνώμη του κανόνα για όλη την αγορά: μην πάρεις βιαστικές αποφάσεις πριν ξεκαθαρίσει.", "/market", "Αγορά"))
    if m.get("regime") and was.get("regime") and m["regime"] != was["regime"]:
        el = daily_report.REGIME_EL
        out.append(_item("info", "market", f"Το κλίμα της αγοράς άλλαξε από {el.get(was['regime'], was['regime'])} σε {el.get(m['regime'], m['regime'])}", "", "/market", "Αγορά"))
    btc = _rows(db, cycle, ["bitcoin"]).get("bitcoin")
    if btc and btc.change_24h_pct is not None and abs(btc.change_24h_pct) >= BIG_BTC_MOVE:
        out.append(_item("important", "market", f"Το Bitcoin {'ανέβηκε' if btc.change_24h_pct > 0 else 'έπεσε'} {_plain(btc.change_24h_pct)} σε 24 ώρες", "Συνήθως παρασύρει και τα υπόλοιπα νομίσματα.", "/market", "Αγορά"))
    up = [a for a in candidates if a.status in daily_report.UPGRADED]
    if up:
        out.append(_item("important", "research", f"Πέρασαν όλους τους ελέγχους: {', '.join(a.symbol for a in up)}", "Αποτέλεσμα έρευνας, όχι εντολή αγοράς. Δες πρώτα τους λόγους και τα όριά σου.", "/opportunities", "Διάβασε γιατί"))
    new = [a.symbol for a in candidates if a.coingecko_id not in old and a not in up]
    if new:
        out.append(_item("info", "research", f"{'Ξεχώρισε' if len(new) == 1 else 'Ξεχώρισαν'} σήμερα: {', '.join(new)}", "Θέλει κι άλλους ελέγχους πριν αξίζει αγορά." if len(new) == 1 else "Θέλουν κι άλλους ελέγχους πριν αξίζουν αγορά.", "/opportunities", "Άνοιγμα"))
    return out


# ---------------------------------------------------------------- the blocks of the page


def _standing(coins: list[dict[str, Any]]) -> str:
    """How many of the coins have a stop that still stands: for the rest the sum counts today's price."""
    asked = [c["state"] in ("ok", "near", "stale") for c in coins if c["state"] != "stable"]
    return "all" if asked and all(asked) else "some" if any(asked) else "none"


def _money(db: Session, user: User, now: datetime, stops: dict[str, Any]) -> dict[str, Any]:
    ov = risk.overview(db, user)
    folio = portfolio.summary(db, user, record_snapshot=False)
    t, plan = tax.build(db, user, now=now), monthly_plan.view(db, user, now)["plan"]
    year = athens_local(now).year
    fees = [x.fee_eur for x in portfolio.transactions(db, user) if athens_local(x.executed_at).year == year]
    fall = next((f for f in stops["falls"] if f["btc_pct"] == -20), None)
    act = actuals.overview(db, user)
    last = next((m for m in act["months"] if m["month"] == act["last"]), None)
    return {
        "portfolio": today._portfolio_card(db, user), "paper": today._paper_card(db, user),  # noqa: SLF001
        "has_profile": ov["has_profile"], "phase": ov["phase"], "real_money_allowed": ov["real_money_allowed"],
        "budget_left_eur": ov.get("budget_left_eur"), "loss_left_eur": ov.get("monthly_loss_left_eur"), "checks": ov["checks"],
        "expenses": {"month": act["last"], "written": last is not None, "complete": bool(last and last["complete"]),
                     "spent": last["spent"] if last else None, "planned": last["planned_spent"] if last else None, "over_plan": last["over_plan"] if last else None},
        "app_spent_eur": str(spend_guard.total_spent_this_month(db)),
        "month": {"realized_eur": folio["month"]["realized_eur"], "invested_eur": str(portfolio.shown(sum((Decimal(folio["month"][k] or 0) for k in ("invested_eur", "fund_used_eur")), Decimal(0))))} if folio["_raw"]["recorded"] else None,
        "fees_year_eur": str(portfolio.shown(sum(fees, Decimal(0)))) if fees else None, "year": year,
        "at_stops": {**stops["at_stops"], "waiting": stops["waiting"], "stands": _standing(stops["coins"])},
        "no_buys": {"why": stops["frozen"], "until": stops["pause_until"]} if stops["frozen"] or stops["pause_until"] else None,
        "btc_fall": fall, "drawdown_pct": stops["drawdown_pct"], "freeze_pct": stops["freeze_pct"],
        "tax": {k: t[k] for k in ("year", "started", "state", "counts_eur", "room_eur", "tax_eur", "share_pct", "missing_papers", "buys")} | {"free_eur": str(tax.FREE)},
        "plan": {"active": plan["active"], "monthly_eur": plan["monthly_eur"], "next_at": plan["next_at"], "done": plan["now"]["done"], "waiting": monthly_plan.waiting(db, user, now), "fits_eur": plan["now"]["fits_eur"]} if plan else None,
    }  # fmt: skip


def _market(db: Session, cycle: ResearchCycle, own: set[str], now: datetime) -> dict[str, Any]:
    m = cycle.market or {}
    every = list(db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id, AssetAssessment.stage != "filtered")))
    by = {a.coingecko_id: a for a in every}
    moved = sorted((a for a in every if a.change_24h_pct is not None and a.coingecko_id not in own), key=lambda a: a.change_24h_pct or 0)
    small = lambda a: {"coingecko_id": a.coingecko_id, "symbol": a.symbol, "change_24h_pct": a.change_24h_pct}  # noqa: E731
    view = landscape.view(db)
    sectors = sorted((s for s in view["sectors"]["data"] or [] if s["change_7d_pct"] is not None), key=lambda s: -s["change_7d_pct"])
    named = lambda s: {"label": view["sector_names"].get(s["key"], s["key"]), "change_7d_pct": s["change_7d_pct"]}  # noqa: E731
    ratio = view["eth_btc"]["data"]
    lines = {s.coingecko_id: s.points for s in db.scalars(select(AssetSparkline).where(AssetSparkline.coingecko_id.in_(today.MARKET_COINS)))}
    done = cycle.finished_at or cycle.started_at
    return {
        "old": now - done > OLD_PRICE, "at": done,
        "regime": m.get("regime"), "breadth_pct": m.get("breadth_pct"), "btc_trend": (m.get("btc_trend") or {}).get("state"), "btc_gap_pct": (m.get("btc_trend") or {}).get("gap_pct"),
        "total_cap_eur": m.get("total_market_cap_eur"), "total_change_24h_pct": m.get("market_cap_change_24h_pct"), "btc_dominance_pct": m.get("btc_dominance_pct"),
        "buyers_pct": (m.get("flow") or {}).get("buyers_pct"),
        "coins": [{"coingecko_id": c, "symbol": by[c].symbol, **_now(by[c], now),
                   "change_7d_pct": by[c].change_7d_pct, "series": lines.get(c, [])} for c in today.MARKET_COINS if c in by],
        "futures": {c: f["crowded"] for c in today.MARKET_COINS if c in by and (usd := landscape.price_usd(db, by[c])) and (f := landscape.funding_of(db, by[c].symbol, usd))},
        "beat_btc": view["breadth"], "sectors_up": [named(s) for s in sectors[:3]], "sectors_down": [named(s) for s in sectors[::-1][:3]] if len(sectors) >= 6 else [],
        "eth_btc_30d_pct": ratio["change_30d_pct"] if ratio else None, "eth_btc_above": ratio["above_ema200"] if ratio else None,
        "up": [small(a) for a in moved[::-1][:MOVERS] if (a.change_24h_pct or 0) > 0], "down": [small(a) for a in moved[:MOVERS] if (a.change_24h_pct or 0) < 0],
    }  # fmt: skip


def _market_news(recent: list[NewsItem], trust: dict[int, dict[str, Any]], shown: set[int]) -> list[dict[str, Any]]:
    """What the owner's coins did not bring already: risks first, then what several outlets write."""
    since = utcnow() - DAY
    rows = [n for n in recent if n.id not in shown and (n.published_at or n.fetched_at) >= since and trust[n.id]["code"] not in ("sponsored", "opinion")]
    rows = [n for n in rows if news.risk_flags(n.title) and _flags(n) or trust[n.id]["code"] in ("several", "official")]
    rank = {"several": 0, "official": 0, "single": 1, "unconfirmed": 2}
    out: list[dict[str, Any]] = []
    stories: list[frozenset[str]] = []
    for h in sorted((_headline(n, trust) for n in rows), key=lambda h: (h["severity"] != "critical", h["severity"] is None, rank[h["trust"]["code"]])):
        story = news_trust._words(h["title"])  # noqa: SLF001
        if not any(news_trust._same_story(story, s) for s in stories):  # noqa: SLF001
            stories.append(story)
            out.append(h)
    return out[:MARKET_NEWS]


def _brief(coins: list[dict[str, Any]], money: dict[str, Any], cycle: ResearchCycle | None, market: dict[str, Any] | None, candidates: int) -> list[str]:
    """The day in a few sentences."""
    out = []
    bought = [c for c in coins if "real" in c["kinds"] or "wallet" in c["kinds"]]
    followed = [c for c in coins if c not in bought]
    if coins:
        known = [c for c in coins if c["change_24h_pct"] is not None]
        who = " και ".join(x for x in (_n(len(bought), "αγορασμένο", "αγορασμένα") if bought else "", _n(len(followed), "που παρακολουθείς", "που παρακολουθείς") if followed else "") if x)
        up, down = (sum(c["change_24h_pct"] * side > 0 for c in known) for side in (1, -1))
        text = f"Τα νομίσματά σου ({who}): "
        if not known:
            text += "δεν έχω ακόμα την κίνηση του 24ώρου."
        elif len(known) == 1:
            text += f"{'ανεβαίνει' if up else 'πέφτει' if down else 'δεν κουνήθηκε'} στις 24 ώρες."
        else:
            text += "όλα ανεβαίνουν στις 24 ώρες." if up == len(known) else "όλα πέφτουν στις 24 ώρες." if down == len(known) else f"{up} πάνω και {down} κάτω στις 24 ώρες."
        if known:
            top = max(known, key=lambda c: abs(c["change_24h_pct"]))
            text += f" Πιο έντονη κίνηση: {top['symbol']} {_pct(top['change_24h_pct'])}."
        out.append(text)
    if market is not None:
        side = {"above": "πάνω από τον μέσο όρο 200 ημερών, άρα σε ανοδική τάση", "below": "κάτω από τον μέσο όρο 200 ημερών, άρα σε πτωτική τάση"}.get(market["btc_trend"] or "")
        text = f"Κλίμα αγοράς: {daily_report.REGIME_EL.get(market['regime'] or 'unknown', 'άγνωστο')}."
        out.append(text + (f" Το Bitcoin είναι {side}." if side else ""))
    if cycle is not None:
        out.append(f"Η έρευνα ξεχώρισε {_n(candidates, 'νόμισμα', 'νομίσματα')} από τα {cycle.universe_size} που κοίταξε." if candidates
                   else "Όσο το Bitcoin είναι σε πτωτική τάση, η έρευνα δεν προτείνει νέες αγορές." if market and market["btc_trend"] == "below"
                   else "Η έρευνα δεν βρήκε κάτι που να αξίζει: κανένα δεν πέρασε όλους τους ελέγχους.")
    if money["has_profile"] and not money["real_money_allowed"]:
        out.append("Πρώτα γεμίζει το αποθεματικό σου: προς το παρόν μόνο αγορές με εικονικά χρήματα.")
    return out


def _verdict(top: list[dict[str, Any]]) -> dict[str, str]:
    urgent, important = (sum(i["level"] == x for i in fold(top)) for x in ("urgent", "important"))
    if urgent:
        return {"tone": "urgent", "text": f"{_n(urgent, 'πράγμα θέλει', 'πράγματα θέλουν')} την προσοχή σου τώρα."}
    if important:
        return {"tone": "important", "text": f"Τίποτα επείγον. {_n(important, 'πράγμα αξίζει', 'πράγματα αξίζουν')} μια ματιά."}
    return {"tone": "calm", "text": "Όλα ήρεμα. Τίποτα επείγον για εσένα τώρα."}


AHEAD_DAYS = 7


def _ahead(db: Session, user: User, now: datetime) -> dict[str, Any]:
    """What is planned for the coming week: announcements and the owner's own reminders."""
    until = now + timedelta(days=AHEAD_DAYS)
    after = events.upcoming(now, 60)
    week = [events.out(e, now) for e in after if e.at <= until]
    mine = [{**reminders.out(r), "when": f"{events.day_word(r.due_at, now)} στις {athens_local(r.due_at):%H:%M}"} for r in reminders.items(db, user) if now < r.due_at <= until and not reminders.waiting(r)]
    return {
        "days": AHEAD_DAYS, "events": week, "reminders": mine, "known": events.whole(now, AHEAD_DAYS),
        "next": events.out(after[0], now) if after and not week else None,
    }


def _day(db: Session, user: User, now: datetime, coins: list[dict[str, Any]], cycle: ResearchCycle | None) -> dict[str, Any] | None:
    """The day of the real coins in euro, next to Bitcoin's own."""
    txs = portfolio.transactions(db, user)
    if not txs:
        return None
    shown = {c["coingecko_id"] or c["symbol"]: c for c in coins}
    others = _rows(db, cycle, [t.coingecko_id for t in txs if t.coingecko_id and t.coingecko_id not in shown])

    def quote(symbol: str, coin: str | None) -> tuple[float | None, float | None]:
        if c := shown.get(coin or symbol):
            return (None, None) if c["price_stale"] else (c["price_eur"], c["change_24h_pct"])
        a = others.get(coin or "")
        n = _now(a, now) if a is not None else None
        return (n["price_eur"], n["change_24h_pct"]) if n and not n["stale"] else (None, None)

    return day_result.of(txs, quote, now)


def _accuracy(db: Session) -> dict[str, Any]:
    """How the app's own signals and rules have done so far: also on the days when it is not flattering."""
    t, r = truth.view(db), race.view(db)
    d = r["data"]
    return {
        "signals": {**{k: t["totals"][k] for k in ("closed", "won", "lost", "open", "avg_pct", "avg_btc_pct")}, "verdict": t["verdict"], "min_sample": t["min_sample"]},
        "race": {"verdict": r["verdict"], "days": d["days"] if d else None, "early": d is None or d["days"] < r["early_days"],
                 "rows": [{"key": k, "label": n, "return_pct": d[k]["return_pct"], "drawdown_pct": d[k]["drawdown_pct"]} for k, n in race.SHORT.items()] if d else []},
    }  # fmt: skip


def build(db: Session, user: User, now: datetime | None = None) -> dict[str, Any]:
    """`top`: what is on the page. `hidden`: what the owner closed there and is still true."""
    now = now or utcnow()
    away = tuck.kept(db, user)
    cycle = today.latest_cycle(db)
    before = _yesterday(db, cycle) if cycle else None
    recent = _recent(db, now)
    trust = news_trust.rate(recent, recent)
    coins = _coins(db, user, now, cycle, before, recent, trust)
    safety = account_safety.overview(db, user, now)
    status = health.report(db, now)
    candidates = list(db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id, AssetAssessment.stage == "candidate").order_by(AssetAssessment.rank_in_cycle))) if cycle else []
    old = set(db.scalars(select(AssetAssessment.coingecko_id).where(AssetAssessment.cycle_id == before.id, AssetAssessment.stage == "candidate"))) if before else set()
    stops = guard.view(db, user, now)
    money = _money(db, user, now, stops)
    market = _market(db, cycle, {c["coingecko_id"] for c in coins}, now) if cycle else None
    entry = entries.view(db, cycle, list(db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id))), now) if cycle else None

    top = _coin_items(coins) + _guard_items(stops) + _records(db, user, now, safety) + _system(status["checks"], (cycle.data_warnings or []) if cycle else [], db)
    if cycle:
        top += _market_items(db, cycle, before, candidates, old if before else {a.coingecko_id for a in candidates})
    folio = money["portfolio"]
    down = folio["unrealized_pct"] if folio and not folio["stale"] else None
    if down is not None and down <= DEEP_LOSS:
        top.append(_item("important", "money", f"Οι ανοιχτές σου θέσεις είναι {_plain(down)} κάτω από το κόστος τους",
                         "Μην προσθέσεις χρήματα για να «ρίξεις τον μέσο όρο» χωρίς να δεις πρώτα τα όριά σου και τα επίπεδα του κάθε νομίσματος.", "/portfolio", "Χαρτοφυλάκιο"))
    top.sort(key=lambda i: LEVELS.index(i["level"]))  # stable: the owner's coins stay first in their level
    morning = _kept(db, user, now)
    for i in top:
        i["new"] = morning is not None and i["level"] in STRONG and not _marks(i) <= set(morning["morning"])
        i["marks"] = sorted(_marks(i))
    for c in coins:
        c["mark"] = _mark("card", c["coingecko_id"] or c["symbol"])
    closed = [i for i in top if tuck.closed(away, set(i["marks"]), i["level"])]
    top = [i for i in top if i not in closed]
    put_away = {m for m in away if m.startswith("news:")}
    shown = {n["id"] for c in coins for n in c["news"]}
    unread = db.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))) or 0
    return {
        "generated_at": now,
        "verdict": _verdict(top), "brief": _brief(coins, money, cycle, market, len(candidates)), "top": top, "hidden": closed,
        "closed": sorted(m for m in away if m.startswith("card:") or m in {c["mark"] for c in coins}), "folded": fold(top), "coins": coins,
        "day": _day(db, user, now, coins, cycle), "accuracy": _accuracy(db),
        "money": money, "market": market, "candidates": [daily_report._cand(a) for a in candidates],  # noqa: SLF001
        "entry": entry,
        "news": _market_news([n for n in recent if f"news:{n.id}" not in put_away], trust, shown), "news_at": news.last_fetch(db),
        "scan": {"id": cycle.id, "at": cycle.finished_at or cycle.started_at, "compared_at": before.started_at if before else None,
                 "universe": cycle.universe_size, "analysed": cycle.analysed} if cycle else None,
        "system": {"status": status["status"], "problems": sum(c["status"] in ("warning", "critical") for c in status["checks"]),
                   "backup_at": next((c["at"] for c in status["checks"] if c["key"] == "backup"), None), "unread": unread, "safety": safety},
        "ahead": _ahead(db, user, now),
        "status_labels": daily_report.STATUS_EL,
    }  # fmt: skip


# ---------------------------------------------------------------- what is new since the morning

MORNING_LINES, UPDATE_LINES = 4, 6


def _mark(area: str, text: str) -> str:
    """One thing that was said, without its numbers: "SOL: −9,1% σε 24 ώρες" is the same news at −9,4%. A number
    inside «…» is a name ("Ledger 2") and stays. Kept as a fingerprint, so that the list of settings does not
    name the owner's coins."""
    plain = re.sub(r"«[^»]*»|\d+(,\d+)?", lambda m: m[0] if m[0][0] == "«" else "#", f"{area}|{text}")
    return hashlib.sha256(plain.encode()).hexdigest()[:16]


def _marks(item: dict[str, Any]) -> set[str]:
    """What an item says. Of a coin only the serious reasons: a score that moved is not news by itself."""
    return {_mark(item["area"], x) for x in item.get("says") or [item["title"]]}


def _tellable(top: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What may leave the app: titles only, so no amount or result of the owner's, and nothing about the
    account's locks. A reminder was told at its own minute."""
    return [i for i in top if i["level"] in STRONG and i["area"] not in ("security", "money", "reminder") and "€" not in i["title"]]


def _kept(db: Session, user: User, now: datetime) -> dict[str, Any] | None:
    """What the morning message and the updates after it have covered. None when that was another day."""
    kept = get_setting(db, f"digest.told:{user.id}", None)
    return kept if kept and kept["day"] == daily_report.athens_day(now).isoformat() else None


def _keep(db: Session, user: User, now: datetime, morning: set[str], known: set[str]) -> None:
    day = daily_report.athens_day(now).isoformat()
    set_setting(db, f"digest.told:{user.id}", {"day": day, "morning": sorted(morning), "known": sorted(known)})
    db.commit()


def _all_marks(top: list[dict[str, Any]]) -> set[str]:
    return {m for i in top if i["level"] in STRONG for m in _marks(i)}


def _covered(top: list[dict[str, Any]], said: list[dict[str, Any]]) -> set[str]:
    """What needs no other message: what was said, and what never leaves the app."""
    may = _tellable(top)
    return _all_marks([i for i in top if i not in may]) | _all_marks(said)


def _lines(items: list[dict[str, Any]], most: int) -> list[str]:
    out = [i["title"] for i in items[:most]]
    left = len(items) - most
    return [*out, "…και άλλο ένα σημαντικό μέσα στην εφαρμογή" if left == 1 else f"…και άλλα {left} σημαντικά μέσα στην εφαρμογή"] if left > 0 else out


def keep_morning(db: Session, user: User, now: datetime | None = None, sent: bool = True) -> None:
    """`sent`: the morning message went out. What did not fit in it, or a message that is switched off, was not
    told: the next one says it."""
    now = now or utcnow()
    page = build(db, user, now)
    top, closed = page["top"], _all_marks(page["hidden"])
    _keep(db, user, now, _all_marks(top) | closed, _covered(top, fold(_tellable(top))[:MORNING_LINES] if sent else []) | closed)


def remember(db: Session, user: User, area: str, *texts: str, now: datetime | None = None) -> None:
    """A message that went out by itself, at once: the next update of the day does not repeat it."""
    now = now or utcnow()
    kept = _kept(db, user, now)
    if kept is not None:
        _keep(db, user, now, set(kept["morning"]), set(kept["known"]) | {_mark(area, t) for t in texts})


def fresh(db: Session, user: User, now: datetime | None = None) -> tuple[list[str], int]:
    """(lines of the message, how many things they stand for): what became important after the last message
    of the day. Each is told once a day; what did not fit is told by the next one."""
    now = now or utcnow()
    top = build(db, user, now)["top"]
    kept = _kept(db, user, now)
    if kept is None:
        key = f"daily:{daily_report.athens_day(now).isoformat()}"
        if db.scalar(select(Notification.id).where(Notification.user_id == user.id, Notification.dedup_key == key).limit(1)):
            _keep(db, user, now, _all_marks(top), _all_marks(top))  # an earlier version sent the morning message
            return [], 0
    known = set(kept["known"]) if kept else set()  # no morning message today: this one says everything
    new = [i for i in _tellable(top) if not _marks(i) <= known]
    told = fold(new)
    _keep(db, user, now, set(kept["morning"]) if kept else _all_marks(top), known | _covered(top, told[:UPDATE_LINES]))
    return _lines(told, UPDATE_LINES), len(new)


def news_since(db: Session, user: User, now: datetime | None = None) -> list[str]:
    return fresh(db, user, now)[0]


def message(db: Session, user: User, now: datetime | None = None) -> list[str]:
    """Lines for the morning message."""
    return _lines(fold(_tellable(build(db, user, now)["top"])), MORNING_LINES)


# ---------------------------------------------------------------- what the owner closed


def closed_el(page: dict[str, Any]) -> str:
    """For the assistant: "nothing needs you" would not be true while something serious stands closed."""
    n = len(fold([i for i in page["hidden"] if i["level"] in STRONG]))
    return f"Έχεις κλείσει {_n(n, 'σημαντικό πράγμα', 'σημαντικά πράγματα')} στη Σύνοψη: {'το' if n == 1 else 'τα'} βρίσκεις στις Ειδοποιήσεις." if n else ""


def _entry(what: str, marks: list[str], title: str, text: str, link: str, at: str | None) -> dict[str, Any]:
    return {"what": what, "marks": marks, "title": title, "text": text, "link": link, "at": at}


def put_away(db: Session, user: User, now: datetime | None = None) -> list[dict[str, Any]]:
    """The list in the notifications: everything that was closed on the digest and still exists, the latest first."""
    away = tuck.kept(db, user)
    if not away:
        return []
    page = build(db, user, now)

    def at(marks: list[str]) -> str:
        return max(away[m]["at"] for m in marks)

    out = [_entry("item", i["marks"], i["title"], i["text"], i["link"], at(i["marks"])) for i in page["hidden"]]
    out += [_entry("coin", [c["mark"]], f"{c['symbol']}: η κάρτα του", c["name"], "/", at([c["mark"]])) for c in page["coins"] if c["mark"] in away]
    out += [_entry("card", [m], tuck.CARDS[m[5:]], "Ολόκληρη η κάρτα", "/", at([m])) for m in away if m.startswith("card:") and m[5:] in tuck.CARDS]
    ids = [int(m[5:]) for m in away if m.startswith("news:")]
    if ids:
        out += [_entry("news", [f"news:{n.id}"], n.title, FEED_LABEL.get(n.source, n.source), n.url, at([f"news:{n.id}"])) for n in db.scalars(select(NewsItem).where(NewsItem.id.in_(ids)))]
    return sorted(out, key=lambda x: x["at"], reverse=True)


def tidy(db: Session, user: User, now: datetime | None = None) -> None:
    """After a scan: forget what was closed and is no longer said."""
    now = now or utcnow()
    if not tuck.kept(db, user):
        return
    page = build(db, user, now)
    there = {m for i in [*page["top"], *page["hidden"]] for m in i["marks"]} | {c["mark"] for c in page["coins"]} | {f"news:{n.id}" for n in _recent(db, now)}
    tuck.tidy(db, user, there, now)
