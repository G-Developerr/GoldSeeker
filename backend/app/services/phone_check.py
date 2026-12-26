# ruff: noqa: E501
"""What the phone sends, checked twice: its shape before the owner sees it, and every row after it is laid.

The file opens only with the key that the owner's two devices share. It is still read like anything else that comes from
outside: another version, a fault or a stranger with the phone in hand must not leave here something that the app's own
pages would refuse. Whatever is not known to be right stays out.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, Integer, String, select
from sqlalchemy.orm import Session

from app.core.db import EncryptedJSON, EncryptedText, utcnow
from app.models import User, Venue
from app.services import backups, phone_data

MOST_ENTRIES, MOST_CHANGES, MOST_TEXT = 5000, 60_000, 200_000
SYMBOL = re.compile(r"^[A-Za-z0-9._\-]{1,24}$")
COIN = re.compile(r"^[a-z0-9][a-z0-9-]{0,119}$")
TICKER = re.compile(r"^[^\s<>\x00-\x1f]{1,32}$")  # as the research and Binance write it, in any alphabet
VENUE = re.compile(r"^[a-z0-9_]{2,48}$")
MONTH = re.compile(r"^20\d\d-(0[1-9]|1[0-2])$")
SLACK = phone_data.SLACK

# What the app's own buttons can change in a row that exists. Nothing else is ever changed by the phone.
CHANGES: dict[str, set[str]] = {
    "app_settings": {"value"},
    "venues": {"name", "fee_model", "maker_fee_pct", "taker_fee_pct", "flat_fee_pct", "min_fee_eur", "spread_estimate_pct", "supports_limit_orders",
               "enabled", "is_active", "mica_status", "fees_source_url", "fees_verified_at", "notes"},
    "venue_listings": set(),
    "financial_profile_versions": {"status", "data", "created_at", "decided_at"},
    "monthly_actuals": {"data"},
    "monthly_plans": {"active", "data"},
    "watchlist_items": {"note", "alert_below_eur", "alert_above_eur"},
    "wallets": set(),
    "waits": {"status"},
    "reminders": {"due_at", "repeat", "data", "done_at"},
    "fund_approvals": {"used_at", "revoked_at"},
    "portfolio_transactions": set(),
    "proof_documents": {"data"},
    "paper_accounts": {"closed_at", "data", "venue_key"},
    "paper_trades": set(),
    "decision_entries": {"data", "horizon_days", "tx_id", "paper_trade_id", "decided_at", "coingecko_id", "pair"},
    "improvement_requests": {"data"},
    "agent_messages": {"secret_meta"},
    "notifications": {"read_at"},
}
# The parts of a locked column that are written once and stay.
FIXED = {"proof_documents": ("name", "kind", "sha256"), "paper_accounts": ("start_eur", "btc_start_eur")}
# The rest are closed, revoked or replaced, and stay in the history.
REMOVED = {"venue_listings", "monthly_actuals", "monthly_plans", "watchlist_items", "wallets", "waits", "reminders", "portfolio_transactions",
           "proof_documents", "decision_entries", "improvement_requests", "agent_messages"}
PROFILE_STEPS = {("draft", "draft"), ("draft", "active"), ("draft", "rejected"), ("active", "superseded")}


class Unreadable(ValueError):
    """Not something that this version of the app writes."""


def _need(ok: Any) -> None:
    if not ok:
        raise Unreadable


# ------------------------------------------------------------------ the file


def moment(v: Any) -> datetime:
    """In UTC, and not at the edge of the calendar, where the first sum with it fails."""
    _need(isinstance(v, str) and len(v) <= 40)
    try:
        d = datetime.fromisoformat(v)
        _need(d.tzinfo is not None)
        d = d.astimezone(UTC)
    except (ValueError, OverflowError) as e:
        raise Unreadable from e
    _need(2009 <= d.year < 2100)
    return d


def _count(v: Any) -> bool:
    return type(v) is int and 0 < v < 2**31


def file(d: Any, device: str) -> dict[str, Any]:
    """The envelope and the numbering. What an entry holds is looked at one by one (`entry`), so that one broken entry
    does not hold the others."""
    try:
        _need(isinstance(d, dict) and d.get("format") == phone_data.FORMAT and d.get("device") == device)
        _need(isinstance(d["name"], str) and isinstance(d.get("app_version"), str) and isinstance(d["entries"], list) and len(d["entries"]) <= MOST_ENTRIES)
        # Text that no database keeps, and numbers that are none, are found by writing it all once.
        plain = json.dumps(d["entries"], allow_nan=False, ensure_ascii=False)
        _need("\\u0000" not in plain and plain.encode())
        moment(d["at"])
        if d.get("base") is not None:
            moment(d["base"])
        last, entries = 0, []
        for e in d["entries"]:
            _need(isinstance(e, dict) and _count(e.get("n")) and e["n"] > last and isinstance(e.get("changes"), list) and e["changes"])
            last = e["n"]
            moment(e["at"])
            if e.get("base") is not None:
                moment(e["base"])
            entries.append({"n": e["n"], "at": e["at"], "base": e.get("base"), "changes": e["changes"]})
        name = " ".join("".join(c for c in d["name"] if c.isprintable()).split())[:40] or "iPhone"
        return {"name": name, "at": d["at"], "base": d.get("base"), "app_version": d["app_version"][:20], "entries": entries}
    except Unreadable:
        raise
    except (KeyError, TypeError, ValueError, RecursionError) as e:
        raise Unreadable from e


def _type(col: Any, v: Any) -> None:
    """A travelled value against the column it is going to."""
    if v is None:
        _need(col.nullable)
        return
    t, kind = col.type, backups._kind(col)
    if isinstance(t, EncryptedText):
        _need(isinstance(v, str))
    elif isinstance(t, EncryptedJSON):
        _need(isinstance(v, dict | list | str | int | float))
    elif kind == "datetime":
        moment(v)
    elif kind == "date":
        _need(2009 <= date.fromisoformat(v).year < 2100)
    elif kind == "decimal":
        _need(isinstance(v, str) and len(v) <= 60 and Decimal(v).is_finite())
    elif kind == "float":
        _need(type(v) in (int, float) and math.isfinite(v))
    elif isinstance(t, Boolean):
        _need(type(v) is bool)
    elif isinstance(t, Integer):
        _need(type(v) is int and abs(v) < 2**31)
    elif isinstance(t, String):
        _need(isinstance(v, str) and len(v) <= (t.length or MOST_TEXT))


def _side(name: str, side: Any, whole: bool) -> None:
    kind, t = phone_data.KINDS[name], phone_data._table(name)
    pk = phone_data._pk(name)
    _need(isinstance(side, dict) and all(c in t.columns and c != pk for c in side))
    if whole:
        _need(all(c.name in side or phone_data.may_miss(name, c) for c in t.columns if c.name != pk))
    for c, v in side.items():
        if c == "user_id":
            _need(v is None)
        elif c in kind.refs:
            _need(v is None or (isinstance(v, list) and len(v) == len(phone_data._who_cols(kind.refs[c]))))
        else:
            _type(t.columns[c], v)
            if c in kind.lists:
                key, to = kind.lists[c]
                _need(isinstance(v, dict) and isinstance(v.get(key), list) and all(isinstance(w, list) and len(w) == len(phone_data._who_cols(to)) for w in v[key]))


def change(c: Any) -> None:
    _need(isinstance(c, dict) and {"old", "new"} <= set(c) and isinstance(c.get("t"), str) and c["t"] in phone_data.KINDS and isinstance(c.get("id"), list))
    name, old, new = c["t"], c.get("old"), c.get("new")
    cols, t = phone_data._who_cols(name), phone_data._table(name)
    _need(len(c["id"]) == len(cols) and (old is not None or new is not None))
    for col, v in zip(cols, c["id"], strict=True):
        if phone_data._locked(name, col):
            _need(isinstance(v, str) and len(v) == 24)
        else:
            _type(t.columns[col], v)
            _need(v is not None or t.columns[col].nullable)
    kind = phone_data.KINDS[name]
    if name == "app_settings":
        _need(c["id"][0].startswith(phone_data.MINE_SETTINGS))
    for side in (old, new):
        if side is not None:
            _side(name, side, whole=old is None or new is None)
            for col, v in zip(cols, c["id"], strict=True):  # what it says it is, is what it holds
                if col in side:
                    _need((phone_data._digest(side[col]) if phone_data._locked(name, col) else side[col]) == v)
    if old is not None and new is not None:
        _need(new and set(old) == set(new) and set(new) <= CHANGES[name] | phone_data.MOVING)
        for part in FIXED.get(name, ()):
            if "data" in new:
                _need(isinstance(old["data"], dict) and isinstance(new["data"], dict) and old["data"].get(part) == new["data"].get(part))
        if kind.whole or c.get("seen") is not None:
            _side(name, c.get("seen"), whole=False)
        _step(name, {**(c.get("seen") or {}), **old}, new)
    else:
        _need(not kind.only_changes and (new is not None or name in REMOVED))
        if name in TRADES and new is not None:
            movement(new, paper=name == "paper_trades")
        elif name in TRADES:  # it is shown and compared with the one that is here
            for k in ("quantity", "price_eur", "fee_eur"):
                number(old["data"][k], "-1e30", "1e30")
        elif name in PLAIN and new is not None:
            PLAIN[name](new)


def _step(name: str, was: dict[str, Any], new: dict[str, Any]) -> None:
    """What a button does goes one way."""
    if name == "financial_profile_versions":
        to = new.get("status", was["status"])
        _need((was["status"], to) in PROFILE_STEPS and (to == "draft" or not {"data", "created_at"} & set(new)))
    elif name == "waits":
        _need(was["status"] == "waiting" and new.get("status") == "stopped")
    elif name in ("fund_approvals", "paper_accounts", "notifications"):
        _need(all(was[c] is None and new[c] is not None for c in ("used_at", "revoked_at", "closed_at", "read_at") if c in new))


def entry(e: dict[str, Any]) -> bool:
    """True when every change in it is something that this version knows. What it says about the time is not looked at here
    (`times`): that depends on this computer's clock, which may be the one that is wrong."""
    try:
        _need(len(e["changes"]) <= MOST_CHANGES)
        for c in e["changes"]:
            change(c)
        return True
    except (Unreadable, KeyError, TypeError, ValueError, ArithmeticError, AttributeError, RecursionError):
        return False


# ------------------------------------------------------------------ the rows


def number(v: Any, low: str | int, high: str | int, above: bool = False) -> Decimal:
    """Between the two, `above`: not the lower one itself. Text or a number, never a truth value."""
    _need(isinstance(v, str | int | float) and not isinstance(v, bool) and len(str(v)) <= 80)
    d = Decimal(str(v))
    _need(d.is_finite() and Decimal(low) <= d <= Decimal(high) and not (above and d == Decimal(low)))
    return d


def _text(v: Any, most: int, least: int = 0) -> None:
    if v is None:
        _need(least == 0)
    else:
        _need(isinstance(v, str) and least <= len(v) <= most)


def _known(d: Any, *names: str) -> None:
    _need(isinstance(d, dict) and set(d) <= set(names))


def _pct(v: Any) -> bool:
    return type(v) in (int, float) and math.isfinite(v) and abs(v) <= 1e9


def _pair(v: Any) -> None:
    """A pair that the app can turn into euros."""
    from app.services import history

    _need(isinstance(v, str) and TICKER.match(v) and history.quote_of(v))


def _moments(d: dict[str, Any], *names: str) -> None:
    for k in names:
        if d.get(k) is not None:
            moment(d[k])


def _clock(v: Any) -> None:
    from app.services.notifications import TIME_RE

    _need(isinstance(v, str) and TIME_RE.match(v))


def _setting(db: Session, user: User, key: str, v: Any) -> None:
    from app.services import agent, channels, notifications, scoring

    if key == "agent.name":
        _need(isinstance(v, str) and agent.clean_name(v) == v)
    elif key in ("daily_report_hour", "weekly_review_hour"):
        _need(type(v) is int and 0 <= v <= 23)
    elif key == "scoring.weights":
        _need(isinstance(v, dict) and scoring.validate_weights(v) == v)
    elif key == "venue_mode":
        _need(v in ("active_only", "cheapest_enabled"))
    elif key == notifications._key(user):
        _known(v, "kinds", "channels", "quiet", "critical_during_quiet")
        _need(all(k in notifications.KINDS and type(x) is bool for k, x in v["kinds"].items()) and all(k in channels.CHANNELS and type(x) is bool for k, x in v["channels"].items()))
        _known(v["quiet"], "enabled", "start", "end")
        _need(type(v["quiet"]["enabled"]) is bool and type(v["critical_during_quiet"]) is bool)
        _clock(v["quiet"]["start"])
        _clock(v["quiet"]["end"])
    else:  # what was seen and what was closed on the first page: of this owner, and small
        _need(key.startswith(phone_data.QUIET_SETTINGS) and key.endswith(f":{user.id}") and isinstance(v, dict) and len(json.dumps(v)) <= MOST_TEXT)


def _venue(db: Session, r: dict[str, Any]) -> None:
    from app.api.venues import VenueUpdate

    _need(VENUE.match(r["key"]) and r["name"].strip() and (r["enabled"] or not r["is_active"]))
    VenueUpdate(**{k: r[k] for k in VenueUpdate.model_fields if k in r and k not in ("fees_source_url", "fees_confirmed")})
    _need(r["fees_source_url"] is None or r["fees_source_url"].startswith("https://"))


def _venue_known(db: Session, key: Any) -> None:
    _need(key is None or db.scalar(select(Venue.id).where(Venue.key == key)) is not None)


TRADES = ("portfolio_transactions", "paper_trades")
TO_COME = {"until", "due_at", "expires_at"}  # each has an end of its own, in the check of its row
CHECK_WITHIN = timedelta(days=400)  # `next_check_at`


def times(name: str, r: dict[str, Any]) -> None:
    """What the phone says was done, was not done after now."""
    now = utcnow()
    for c, v in r.items():
        if v is not None and c not in TO_COME and backups._kind(phone_data._table(name).columns[c]) == "datetime":
            _need(moment(v) <= now + (CHECK_WITHIN if c == "next_check_at" else SLACK))


def movement(r: dict[str, Any], paper: bool) -> None:
    from app.services import portfolio

    d = r["data"]
    _need(r["kind"] in ("buy", "sell") and (TICKER if paper else SYMBOL).match(r["symbol"]) and (r["coingecko_id"] is None or COIN.match(r["coingecko_id"])))
    number(d["quantity"], 0, "1e15", above=True)
    number(d["price_eur"], 0, "1e9", above=True)
    number(d["fee_eur"], 0, "1e7")
    _text(d.get("note"), 300)
    _need(portfolio.EARLIEST <= moment(r["executed_at"]))
    if paper:
        _known(d, "quantity", "price_eur", "fee_eur", "market_price_eur", "note")
        number(d["market_price_eur"], 0, "1e9", above=True)
        _pair(r["pair"])
        _need(r["reason"] in ("manual", "auto", "stop", "target", "trail", "regime"))
        return
    _known(d, "quantity", "price_eur", "fee_eur", "note", "from_fund", "exchanged", "ref")
    _need(type(d.get("from_fund", False)) is bool and type(d.get("exchanged", False)) is bool)
    _need(r["kind"] == "buy" or not d.get("from_fund"))
    _need(not d.get("exchanged") or (r["kind"] == "buy" and not d.get("from_fund")))
    _text(d.get("ref"), 120, 1 if d.get("ref") is not None else 0)


def _profile(r: dict[str, Any]) -> None:
    from app.schemas.finance import FinancialProfile

    _need(r["version"] > 0 and r["status"] in ("draft", "active", "superseded", "rejected") and (r["status"] == "draft") == (r["decided_at"] is None))
    FinancialProfile.model_validate(r["data"])


def _plan(r: dict[str, Any]) -> None:
    from app.services import monthly_plan

    d = r["data"]
    _known(d, "monthly_eur", "btc_pct", "day", "since", "skip")
    number(d["monthly_eur"], str(monthly_plan.LEAST), str(monthly_plan.MOST))
    _need(type(d["btc_pct"]) is int and 0 <= d["btc_pct"] <= 100 and type(d["day"]) is int and 1 <= d["day"] <= monthly_plan.LAST_DAY)
    _need(MONTH.match(d["since"]) and (d.get("skip") is None or MONTH.match(d["skip"])))


def _reminder(r: dict[str, Any]) -> None:
    from app.services import reminders

    d, due = r["data"], datetime.fromisoformat(r["due_at"])
    _known(d, "text", "outside", "day", "at")
    _need(reminders._clean(d["text"]) == d["text"] and type(d["outside"]) is bool and r["repeat"] in reminders.REPEAT_EL)
    _need(d.get("day") is None or (type(d["day"]) is int and 1 <= d["day"] <= 31))
    if d.get("at") is not None:
        _clock(d["at"])
    _need(due <= utcnow() + reminders.FARTHEST + timedelta(days=1))


def _wallet(r: dict[str, Any]) -> None:
    from app.services import wallets

    d = r["data"]
    _known(d, "address", "label", "coins", "raw", "unknown", "unlisted", "checked_at", "tried_at", "error", "changed_at")
    _need(isinstance(d["address"], str) and wallets.network_of(d["address"]) == r["network"] and not wallets.looks_secret(d["address"]))
    _text(d["label"], 60, 1)
    _need(not wallets.looks_secret(d["label"]))
    for held in (d.get("coins"), d.get("raw")):
        if held is not None:
            _need(isinstance(held, dict))
            for q in held.values():
                number(q, 0, "1e40")
    _need(type(d.get("unknown", 0)) is int and d.get("unknown", 0) >= 0 and type(d.get("unlisted", False)) is bool)
    _text(d.get("error"), 200)
    _moments(d, "checked_at", "tried_at", "changed_at")


def _wait(r: dict[str, Any]) -> None:
    d = r["data"]
    _need(COIN.match(r["coingecko_id"]) and TICKER.match(r["symbol"]) and r["status"] in ("waiting", "done", "unknown", "stopped"))
    if r["pair"] is not None:
        _pair(r["pair"])
    if d.get("amount_eur") is not None:
        number(d["amount_eur"], 0, "1e9", above=True)
    if d.get("price_eur") is not None:
        number(d["price_eur"], 0, "1e9", above=True)
    _need(_pct(d["change_pct"]) if d.get("change_pct") is not None else r["status"] != "done")
    _moments(d, "failing")
    _need(timedelta(0) < datetime.fromisoformat(r["until"]) - datetime.fromisoformat(r["started_at"]) <= timedelta(days=2))


def _approval(r: dict[str, Any]) -> None:
    from app.services import opportunity_fund

    _known(r["data"], "amount_eur")
    amount = number(r["data"]["amount_eur"], 0, "1e6", above=True)
    _need(SYMBOL.match(r["symbol"]) and amount == amount.quantize(Decimal("0.01")))
    _need(datetime.fromisoformat(r["expires_at"]) - datetime.fromisoformat(r["created_at"]) <= opportunity_fund.APPROVAL_VALID + SLACK)


def proof(r: dict[str, Any]) -> None:
    """A paper that is being added, with its contents."""
    from app.services import proofs

    d = r["data"]
    _known(d, "name", "kind", "sha256", "tx_ids", "note")
    _need(isinstance(d["name"], str) and d["name"] and proofs.clean_name(d["name"]) == d["name"] and len(r["content"]) <= proofs.MOST_BYTES * 4 // 3 + 8)
    try:
        raw = base64.b64decode(r["content"], validate=True)
    except binascii.Error as e:
        raise Unreadable from e
    _need(raw and len(raw) == r["size"] <= proofs.MOST_BYTES and hashlib.sha256(raw).hexdigest() == d["sha256"] and proofs._kind(d["name"], raw) == d["kind"])


def _account(r: dict[str, Any]) -> None:
    from app.services import paper

    d = r["data"]
    _known(d, "start_eur", "stops", "btc_start_eur", "auto", "dca")
    start = number(d["start_eur"], str(paper.MIN_START), str(paper.MAX_START))
    if d.get("btc_start_eur") is not None:
        number(d["btc_start_eur"], 0, "1e9", above=True)
    _need(isinstance(d["stops"], dict))
    for symbol, lv in d["stops"].items():
        _need(TICKER.match(symbol))
        _known(lv, "stop_eur", "target_eur", "set_at", "rule")
        for k in ("stop_eur", "target_eur"):
            if lv.get(k) is not None:
                number(lv[k], 0, "1e9", above=True)
        if lv.get("set_at") is not None:
            moment(lv["set_at"])
        if lv.get("rule") is not None:
            _known(lv["rule"], "from", "price_eur")
            moment(lv["rule"]["from"])
            number(lv["rule"]["price_eur"], 0, "1e9", above=True)
    if d.get("auto") is not None:
        _need(isinstance(d["auto"], dict) and type(d["auto"].get("on", False)) is bool)
        if d["auto"].get("since") is not None:
            moment(d["auto"]["since"])
    if d.get("dca") is not None:
        _known(d["dca"], "monthly_eur", "btc_pct")
        number(d["dca"]["monthly_eur"], 1, str(start))
        _need(type(d["dca"]["btc_pct"]) is int and 0 <= d["dca"]["btc_pct"] <= 100)


def _decision(r: dict[str, Any]) -> None:
    from app.services import journal

    d = r["data"]
    _need(r["source"] in journal.SOURCES and r["action"] in journal.ACTIONS and TICKER.match(r["symbol"]))
    _need(r["coingecko_id"] is None or COIN.match(r["coingecko_id"]))
    if r["pair"] is not None:
        _pair(r["pair"])
    _need(journal._check(d["reasons"], d["confidence"], r["horizon_days"]) == d["reasons"])
    for k in ("text", "against", "lesson"):
        _text(d[k], journal.TEXT_MAX)
    days = {str(h) for h in journal.HORIZONS}
    _need(isinstance(d["results"], dict) and set(d["results"]) <= days)
    for got in d["results"].values():
        _known(got, "status", "reason", "return_pct", "btc_pct", "worst_pct", "best_pct")
        _need(got["status"] == "done" and _pct(got["return_pct"]) or got["status"] == "unavailable" and isinstance(got["reason"], str))
        _need(all(got.get(k) is None or _pct(got[k]) for k in ("btc_pct", "worst_pct", "best_pct")))
    if d["system"] is not None:  # what the research said on that day
        _known(d["system"], "status", "score", "btc_trend")
        _text(d["system"]["status"], 40)
        _text(d["system"]["btc_trend"], 40)
        _need(d["system"]["score"] is None or _pct(d["system"]["score"]))
    if d.get("failing") is not None:
        _known(d["failing"], *days)
        _moments(d["failing"], *days)


def _improvement(r: dict[str, Any]) -> None:
    from app.services import improvements

    d = r["data"]
    _need(re.fullmatch(r"[0-9a-f]{16}", r["uid"]) and r["kind"] in improvements.KINDS and r["status"] in ("draft", "sent", "fixed", "declined"))
    _need(r["fixed_in"] is None or re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", r["fixed_in"]))
    _text(d["title"], improvements.TITLE_MAX, 1)
    _text(d["text"], improvements.TEXT_MAX + 200, 1)
    _known(d, "title", "text", "first", "tried", "tried_at", "lost", "wanted", "reply", "reply_id", "reply_at")
    _need(all(type(d.get(k, False)) is bool for k in ("tried", "lost", "wanted")) and (d.get("reply_id") is None or type(d["reply_id"]) is int))
    for k in ("first", "reply", "reply_at"):
        _text(d.get(k), MOST_TEXT)
    _moments(d, "tried_at")


def _message(r: dict[str, Any]) -> None:
    """Nothing on the phone costs money (Rule #1), so no message from there may say that it did."""
    _need(r["role"] in ("user", "agent") and (r["cost_eur"] is None or Decimal(r["cost_eur"]) == 0) and r["brain"] in (None, "local"))
    _need(not r["private"] or not r["content"])  # what is private is only in the locked column
    for extra in (r["meta"], r["secret_meta"]):
        _need(extra is None or isinstance(extra, dict))
        for link in (extra or {}).get("links", []):
            _need(isinstance(link["label"], str) and isinstance(link["href"], str) and re.match(r"^/(?!/)", link["href"]))


# What can be said of a row without looking at anything else.
PLAIN = {"financial_profile_versions": _profile, "monthly_plans": _plan, "wallets": _wallet, "waits": _wait, "fund_approvals": _approval, "paper_accounts": _account,
         "decision_entries": _decision, "improvement_requests": _improvement, "agent_messages": _message}


def row(db: Session, user: User, name: str, r: dict[str, Any]) -> None:
    """A row as it stands after an entry was laid. Raises ValueError (or what Python says about a missing part) when the
    app itself would never have written it so."""
    from app.schemas.finance import MonthActual

    if name in PLAIN:
        PLAIN[name](r)
    if name in TRADES:
        movement(r, paper=name == "paper_trades")
    if name in ("portfolio_transactions", "paper_accounts", "venue_listings"):
        _venue_known(db, r["venue_key"])
    if name == "app_settings":
        _setting(db, user, r["key"], r["value"])
    elif name == "venues":
        _venue(db, r)
    elif name == "venue_listings":
        from app.services.listings import SYMBOL_RE

        _need(r["source"] == "owner" and SYMBOL_RE.match(r["symbol"]))
    elif name == "monthly_actuals":
        _need(MONTH.match(r["month"]))
        MonthActual.model_validate(r["data"])
    elif name == "watchlist_items":
        _need(COIN.match(r["coingecko_id"]) and TICKER.match(r["symbol"]) and r["name"].strip())
        _text(r["note"], 1000)
        for k in ("alert_below_eur", "alert_above_eur"):
            if r[k] is not None:
                number(r[k], 0, "1e9", above=True)
    elif name == "reminders":
        _reminder(r)
