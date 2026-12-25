# ruff: noqa: E501
"""0.28: the one page (Ημερήσια Σύνοψη) and the protection of the administrator's account."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import (
    AssetAssessment,
    AssetFundamentals,
    NewsItem,
    Notification,
    ResearchCycle,
    SpendRequest,
    User,
)
from app.services import (
    account_safety,
    agent,
    audit,
    automation,
    digest,
    news,
    notifications,
    since_visit,
    today,
    tuck,
)
from tests.test_benchmark import free_venue
from tests.test_benchmark import lately as real
from tests.test_own_coins import follow
from tests.test_phase5 import NOON, Fakes
from tests.test_phase6 import _user

LEVELS = {"price": 100.0, "ema_200": 90.0, "support_eur": 95.0, "resistance_eur": 120.0, "invalidation_eur": 80.0, "rsi_14": 50.0, "sufficient_data": True}


def scan(db: Session, hours_ago: float, coins: dict[str, dict], market: dict | None = None, now: datetime | None = None) -> ResearchCycle:  # type: ignore[type-arg]
    at = (now or utcnow()) - timedelta(hours=hours_ago)
    c = ResearchCycle(status="completed", trigger="scheduled", started_at=at, finished_at=at, universe_size=250, passed_filters=5, analysed=5, candidates=0,
                      data_warnings=[], market=market or {"regime": "neutral", "btc_trend": {"state": "above"}}, engine_version="t")  # fmt: skip
    db.add(c)
    db.flush()
    for sym, k in coins.items():
        d = {"stage": "analyzed", "status": "HOLD / MONITOR", "technical_score": 50, "price_eur": 100.0, "change_24h_pct": 1.0, "change_7d_pct": 2.0, "reasons": [], **k}
        d["technical"] = {**LEVELS, **({"eur_per_quote": 1.0} if d.get("candle_pair") else {}), **d.get("technical", {})}
        db.add(AssetAssessment(cycle_id=c.id, coingecko_id=sym.lower(), symbol=sym, name={"SOL": "Solana"}.get(sym, sym.title()), price_retrieved_at=at, **d))
    db.commit()
    return c


def headline(db: Session, title: str, summary: str = "", symbols: tuple[str, ...] = ("SOL",), flags: tuple[str, ...] = ("hack",)) -> None:
    db.add(NewsItem(source="cointelegraph", url=f"https://x/{title}", title=title, summary=summary, published_at=utcnow(), fetched_at=utcnow(), symbols=list(symbols), flags=list(flags)))
    db.commit()


def titles(d: dict, level: str | None = None) -> list[str]:  # type: ignore[type-arg]
    return [i["title"] for i in d["top"] if level in (None, i["level"])]


def test_an_empty_installation_still_opens(db: Session) -> None:
    d = digest.build(db, _user(db))
    assert d["coins"] == [] and d["market"] is None and d["scan"] is None
    assert any("2FA" in t for t in titles(d, "important"))
    json.dumps(d, default=str)


def test_a_bought_coin_that_broke_its_level_comes_first(db: Session) -> None:
    u = _user(db)
    free_venue(db)
    real(db, u, "buy", 3, "2", "110", "sol", "SOL")
    follow(db, u, "ADA")
    scan(db, 25, {"SOL": {"technical_score": 60}, "ADA": {}})
    scan(db, 1, {"SOL": {"price_eur": 70.0, "status": "AVOID", "technical_score": 30}, "ADA": {"change_24h_pct": 12.0}})
    d = digest.build(db, u)
    assert d["verdict"]["tone"] == "urgent" and d["top"][0]["title"].startswith("SOL: έσπασε το κάτω όριό του")
    sol, ada = d["coins"]
    assert (sol["kinds"], ada["kinds"]) == (["real"], ["watch"])
    assert (sol["status_before"], sol["status"], sol["score_before"], sol["technical_score"]) == ("HOLD / MONITOR", "AVOID", 60, 30)
    assert float(sol["holding"]["value_eur"]) == 140.0 and ada["holding"] is None
    assert "ADA: +12,0% σε 24 ώρες" in titles(d, "important")
    assert d["scan"]["compared_at"] is not None
    assert any("36,4% κάτω από το κόστος" in t for t in titles(d, "important"))


def test_calm_coins_are_shown_but_not_shouted(db: Session) -> None:
    u = _user(db)
    follow(db, u, "SOL")
    scan(db, 1, {"SOL": {}})
    d = digest.build(db, u)
    assert d["coins"][0]["level"] is None and not any(t.startswith("SOL") for t in titles(d))
    assert "Τους τελευταίους μήνες ανεβαίνει" in d["coins"][0]["text"] and "25,0% πάνω από το κάτω όριό του" in d["coins"][0]["text"]


def test_which_one_to_enter_has_an_answer_with_names(db: Session) -> None:
    u = _user(db)
    assert digest.build(db, u)["entry"] is None
    below = {"regime": "risk_off", "btc_trend": {"state": "below", "gap_pct": -31.2}}
    coins = {"SOL": {"stage": "analysed", "status": "WAIT FOR CONFIRMATION", "technical_score": 72}, "ADA": {"stage": "analysed", "status": "HOLD / MONITOR", "technical_score": 60},
             "XRP": {"stage": "analysed", "status": "AVOID", "technical_score": 20}}  # fmt: skip
    scan(db, 3, coins, below)
    near = digest.build(db, u)["entry"]
    assert near["answer"] == "Τώρα σε κανένα." and "31,2% κάτω" in near["why"] and "+45,3%" in near["why"]
    assert near["kind"] == "nearest" and [x["symbol"] for x in near["coins"]] == ["ADA"] and (near["avoid"], near["analysed"]) == (1, 3)
    scan(db, 2, {**coins, "SOL": {**coins["SOL"], "reasons": ["btc_below_ema200"]}}, below)
    d = digest.build(db, u)
    held = d["entry"]
    assert held["kind"] == "waiting" and [x["symbol"] for x in held["coins"]] == ["SOL"] and held["answer"] == "Τώρα σε κανένα."
    headline(db, "Solana wallet provider hacked for $5M")
    assert digest.build(db, u)["entry"]["kind"] == "nearest"  # never a coin whose name is next to a theft
    scan(db, 1, {"BTC": {"stage": "candidate", "status": "WAIT FOR CONFIRMATION"}, "ADA": {"stage": "candidate", "status": "POTENTIAL OPPORTUNITY"}})
    ready = digest.build(db, u)["entry"]
    assert ready["kind"] == "ready" and [x["symbol"] for x in ready["coins"]] == ["ADA"] and "όχι σίγουρο κέρδος" in ready["why"]
    old = digest.build(db, u, utcnow() + timedelta(days=2))["entry"]
    assert old["kind"] == "old" and old["coins"] == []


def test_an_old_price_never_raises_an_alarm(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 9, "2", "110", "sol", "SOL")
    scan(db, 30, {"SOL": {"price_eur": 70.0}})
    d = digest.build(db, u)
    assert d["coins"][0]["price_stale"] and not any("όριό του" in t for t in titles(d))


@pytest.mark.parametrize(
    ("title", "summary", "urgent"),
    [
        ("Solana wallet provider hacked for $5M", "", True),
        ("Dogecoin bridge loses $5M after attacker mints coins", "The bridge to Solana was closed", False),  # another coin's trouble
        ("Solana plans to suspend a penalty", "An attacker could one day use a quantum computer", False),  # nothing happened
    ],
)
def test_a_danger_counts_when_the_title_puts_it_on_the_coin(db: Session, title: str, summary: str, urgent: bool) -> None:
    u = _user(db)
    real(db, u, "buy", 3, "2", "90", "sol", "SOL")
    scan(db, 1, {"SOL": {}})
    headline(db, title, summary)
    d = digest.build(db, u)
    assert any("είδηση κινδύνου" in t for t in titles(d, "urgent")) is urgent
    assert d["coins"][0]["news"][0]["source"] == "Cointelegraph"  # the name, not our key


def test_hackers_of_hospitals_are_not_a_crypto_risk(db: Session) -> None:
    assert news.story_flags("Governments take services offline as AI hackers threaten Christmas", "Data was stolen", []) == []
    assert news.story_flags("Paribu puts hot wallet theft at $13.6M", None, []) == ["hack"]
    assert news.story_flags("Kelp loses $5M", "The attacker stole it", ["KELP"]) == ["hack"]
    headline(db, "Governments offline as services hacked", symbols=())  # stored with the flag by an earlier version
    headline(db, "Crypto exchange hacked for $10M", symbols=())
    assert [n["title"] for n in digest.build(db, _user(db))["news"]] == ["Crypto exchange hacked for $10M"]


def test_limits_approvals_and_changes_of_the_market_are_there(db: Session) -> None:
    u = _user(db)
    db.add(SpendRequest(provider_key="claude", monthly_amount_eur=5, reason="x", status="pending", expires_at=utcnow() + timedelta(days=1)))
    scan(db, 25, {"SOL": {}}, {"regime": "risk_on", "btc_trend": {"state": "above"}})
    scan(db, 1, {"SOL": {"stage": "candidate", "status": "POTENTIAL OPPORTUNITY"}}, {"regime": "risk_off", "btc_trend": {"state": "below"}})
    got = digest.build(db, u)
    important = titles(got, "important")
    assert "Κανόνας #1: κάτι ζητά έγκριση για έξοδο" in important and "Το Bitcoin πέρασε κάτω από τον μέσο όρο 200 ημερών" in important
    assert "Πέρασαν όλους τους ελέγχους: SOL" in important and any("κλίμα της αγοράς" in t for t in titles(got, "info"))
    order = [digest.LEVELS.index(i["level"]) for i in got["top"]]
    assert order == sorted(order)


def test_the_message_of_the_morning_names_coins_and_never_amounts(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 3, "2", "1234.5", "sol", "SOL")
    scan(db, 1, {"SOL": {"price_eur": 70.0}}, now=NOON)
    lines = digest.message(db, u, NOON)
    assert lines[0].startswith("SOL: έσπασε το κάτω όριό") and not any("€" in x or "2FA" in x or "κόστος" in x for x in lines)
    f = Fakes()
    automation.ensure_daily_report(db, NOON, factory=f)
    body = db.scalars(select(Notification).where(Notification.kind == "daily")).one().body
    assert body.startswith("SOL: έσπασε το κάτω όριό") and "€" not in body.split("\n")[0]


def test_the_assistant_reads_the_same_list(db: Session) -> None:
    u = _user(db)
    real(db, u, "buy", 3, "2", "110", "sol", "SOL")
    scan(db, 1, {"SOL": {"price_eur": 70.0}})
    first = digest.build(db, u)["top"][0]["title"]
    said = agent.chat(db, u, "τι να κάνω σήμερα;")
    assert first in (said[1].secret or said[1].content) and said[1].private


def test_the_page_is_only_for_the_owner(client, owner_client) -> None:  # type: ignore[no-untyped-def]
    r = owner_client.get("/api/intelligence/digest")
    assert r.status_code == 200 and r.json()["system"]["safety"]["role"] == "owner"
    owner_client.post("/api/auth/logout")
    assert owner_client.get("/api/intelligence/digest").status_code == 401
    assert owner_client.get("/api/auth/safety").status_code == 401


# ---------------------------------------------------------------- the account


def told(db: Session) -> list[str]:
    return [n.title for n in db.scalars(select(Notification).where(Notification.kind == "security").order_by(Notification.id))]


def log(db: Session, action: str, u: User | None, ip: str | None = None) -> None:
    audit.record(db, action, user_id=u.id if u else None, ip=ip)
    db.commit()


def test_wrong_passwords_a_lock_and_a_new_device_are_told(db: Session) -> None:
    u = _user(db)
    f = Fakes()
    log(db, "auth.locked", u)
    assert account_safety.watch(db, [u], factory=f) == 0 and told(db) == []  # history
    log(db, "auth.login_failed", None)
    account_safety.watch(db, [u], factory=f)
    assert told(db) == []  # one slip
    for _ in range(3):
        log(db, "auth.login_failed", u)
    account_safety.watch(db, [u], factory=f)
    log(db, "auth.locked", u)
    log(db, "auth.login", u, "100.64.0.9")
    log(db, "auth.login", u, "127.0.0.1")
    account_safety.watch(db, [u], factory=f)
    account_safety.watch(db, [u], factory=f)
    assert told(db) == ["Αποτυχημένες προσπάθειες σύνδεσης", "Κλείδωσε η είσοδος: πολλοί λάθος κωδικοί", "Σύνδεση από νέα συσκευή"]
    log(db, "auth.login", u, "100.64.0.9")  # known by now
    log(db, "auth.totp_disabled", u)
    account_safety.watch(db, [u], factory=f)
    assert told(db)[3:] == ["Απενεργοποιήθηκε το 2FA"]
    assert "100.64" not in " ".join(n.body for n in db.scalars(select(Notification)))


def test_the_overview_still_answers(db: Session) -> None:
    assert today.overview(db, _user(db))["steps"]


# ---------------------------------------------------------------- 0.38: the answer after every scan, and the small x

BELOW = {"regime": "risk_off", "btc_trend": {"state": "below", "gap_pct": -10.0}}


def _behind(status: str = "POTENTIAL OPPORTUNITY", composite: int = 72, **more: object) -> dict:  # type: ignore[type-arg]
    return {"stage": "analysed", "status": "WAIT FOR CONFIRMATION", "technical_score": 72, "composite_score": composite, "reasons": ["btc_below_ema200"], "technical": {"spread_pct": 0.05},
            "evaluation": {"status": status, "status_reason": "multi_factor", "factors": {"fundamentals": 80, "news": 100}, "warnings": [], **more}}  # fmt: skip


def test_the_criteria_are_shown_one_by_one_and_bitcoin_stays_the_door(db: Session) -> None:
    u = _user(db)
    unchecked = {"stage": "analysed", "status": "WAIT FOR CONFIRMATION", "technical_score": 90, "reasons": ["btc_below_ema200"]}
    scan(db, 1, {"NEW": unchecked, "LOW": _behind("WAIT FOR CONFIRMATION", 50), "ALGO": _behind(), "BAD": {**_behind(), "status": "HIGH RISK"}}, BELOW)
    e = digest.build(db, u)["entry"]
    assert [c["symbol"] for c in e["coins"]] == ["ALGO", "LOW", "NEW"]  # what passes first, what was not asked last, danger never
    assert e["answer"] == "Τώρα σε κανένα." and e["behind"] == ["ALGO"] and "Περνά όλα τα άλλα κριτήρια: ALGO." in e["why"]
    algo, low, new = ({x["key"]: x["ok"] for x in c["checks"]} for c in e["coins"])
    assert algo == {"technical": True, "liquidity": True, "fundamentals": True, "news": True, "composite": True, "bitcoin": False}
    assert low["composite"] is False and new == {"technical": True, "rest": None, "bitcoin": False}


def test_a_clean_check_is_not_praise_and_a_memecoin_is_called_one(db: Session) -> None:
    """Nothing bad is found about a memecoin because there is nothing to look at."""
    u = _user(db)
    scan(db, 1, {"ALGO": _behind()}, BELOW)
    db.add(AssetFundamentals(coingecko_id="algo", data={"detail": {"categories": ["Meme", "Frog-Themed"]}}))
    db.commit()
    e = digest.build(db, u)["entry"]
    assert "ALGO (memecoin)." in e["why"] and "Memecoin" in e["coins"][0]["warnings_el"][0]
    said = {c["key"]: c["value"] for c in e["coins"][0]["checks"]}
    assert said["news"] == "καμία προειδοποίηση" and said["fundamentals"] == "με προειδοποίηση, 80/100"


def test_the_answer_comes_after_every_scan_and_replaces_the_one_before(db: Session) -> None:
    u, fakes = _user(db), Fakes()
    first = scan(db, 3.5, {"ALGO": _behind()}, BELOW)
    automation.check_entry(db, u, first, fakes)
    second = scan(db, 0.5, {"ADA": {"stage": "candidate", "status": "POTENTIAL OPPORTUNITY"}})
    automation.check_entry(db, u, second, fakes)
    automation.check_entry(db, u, second, fakes)  # the same scan once
    old, new = db.scalars(select(Notification).where(Notification.kind == "entry").order_by(Notification.id)).all()
    assert "κανένα τώρα" in old.title and "ALGO" in old.title and old.read_at is not None
    assert "πέρασε όλα τα κριτήρια: ADA" in new.title and new.read_at is None and new.link == "/opportunities"
    assert "€" not in new.title + new.body
    automation.check_entry(db, u, scan(db, 0.1, {"ADA": {}}), fakes, utcnow() + timedelta(days=4))  # an old scan says nothing
    assert db.query(Notification).filter_by(kind="entry").count() == 2
    assert since_visit.SUMMARIES[-1] == "entry" and notifications.KINDS["entry"][1]


def test_what_is_closed_leaves_the_page_and_waits_in_the_notifications(db: Session) -> None:
    u = _user(db)
    follow(db, u, "ADA")
    scan(db, 1, {"ADA": {"change_24h_pct": 12.0}})
    d = digest.build(db, u)
    item = next(i for i in d["top"] if i["title"].startswith("ADA"))
    tuck.put(db, u, item["marks"], True, item["level"])
    tuck.put(db, u, [d["coins"][0]["mark"], "card:money"], True)
    d = digest.build(db, u)
    assert not any(t.startswith("ADA") for t in titles(d)) and [i["title"] for i in d["hidden"]] == [item["title"]]
    assert set(d["closed"]) == {d["coins"][0]["mark"], "card:money"}
    assert {x["what"] for x in digest.put_away(db, u)} == {"item", "coin", "card"}
    assert "1 σημαντικό πράγμα" in digest.closed_el(d)
    assert not any("ADA" in x for x in digest.message(db, u))  # nor in the messages
    assert "ADA" not in json.dumps(tuck.kept(db, u))  # the settings do not name the owner's coins
    scan(db, 0.5, {"ADA": {"change_24h_pct": 13.0}})
    assert not any(t.startswith("ADA") for t in titles(digest.build(db, u)))  # the same news with another number
    scan(db, 0.2, {"ADA": {"change_24h_pct": 13.0, "price_eur": 70.0}})
    assert any(t.startswith("ADA") for t in titles(digest.build(db, u)))  # something else about it is news
    tuck.put(db, u, [m for x in digest.put_away(db, u) for m in x["marks"]] + item["marks"], False)
    assert tuck.kept(db, u) == {} and digest.put_away(db, u) == []


def test_what_gets_worse_or_happens_again_comes_back(db: Session) -> None:
    u, mark, now = _user(db), "a" * 16, utcnow()
    tuck.put(db, u, [mark], True, "important", now)
    kept = tuck.kept(db, u)
    assert tuck.closed(kept, {mark}, "important") and tuck.closed(kept, {mark}, "info") and not tuck.closed(kept, {mark}, "urgent")
    assert not tuck.closed(kept, {mark, "b" * 16}, "info") and not tuck.closed(kept, set())
    tuck.put(db, u, ["card:news"], True, "info", now)
    tuck.tidy(db, u, {mark}, now + timedelta(days=5))
    tuck.tidy(db, u, set(), now + timedelta(days=6))
    assert mark in tuck.kept(db, u)  # a scan without it is not enough
    tuck.tidy(db, u, set(), now + timedelta(days=8))
    assert set(tuck.kept(db, u)) == {"card:news"}
    for bad in (["card:nope"], ["../x"], ["<b>"], []):
        with pytest.raises(ValueError):
            tuck.put(db, u, bad, True)


def test_the_x_over_the_api(owner_client: TestClient) -> None:
    url = "/api/intelligence/digest/hidden"
    top = owner_client.get("/api/intelligence/digest").json()["top"]
    two = next(i for i in top if "2FA" in i["title"])
    assert owner_client.post(url, json={"marks": two["marks"], "level": two["level"]}).status_code == 200
    d = owner_client.get("/api/intelligence/digest").json()
    assert two["title"] not in [i["title"] for i in d["top"]] and [i["title"] for i in d["hidden"]] == [two["title"]]
    assert [x["title"] for x in owner_client.get(url).json()["items"]] == [two["title"]]
    assert owner_client.post(url, json={"marks": two["marks"], "hidden": False}).json() == {"hidden": 0}
    assert owner_client.post(url, json={"marks": ["x"]}).status_code == 422
