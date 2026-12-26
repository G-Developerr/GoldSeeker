# ruff: noqa: E501
"""Everything that can be done on the phone is done here once, through its own pages: the computer understands it, has words
for it, takes it after the yes, and then both devices hold the same."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core import db as core_db
from app.core.db import utcnow
from app.core.timeutil import athens_local, month_key, month_start_utc
from app.main import create_app
from app.models import Notification, User
from app.services import (
    landscape,
    monthly_plan,
    phone_check,
    phone_data,
    phone_link,
    phone_words,
    research,
    scheduler,
    venues,
)
from app.services.phone_app import allowed
from tests.fake_github import FakeGitHub
from tests.market_fakes import FakeMarket, default_coins
from tests.phone_sides import Handset, answer, asked, linked, new_user
from tests.test_phase4 import _profile as with_profile
from tests.test_profile_api import PROFILE
from tests.test_revolut_import import ENGLISH

CSV = b"date;coin\n2026-12-24;BTC\n"
RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>x</title><item><title>Solana outage under investigation</title><link>https://news.example/sol</link></item></channel></rss>"""
FEEDS = ("www.coindesk.com", "cointelegraph.com", "decrypt.co", "blog.ethereum.org")
WHEN = r"\d\d/\d\d/\d{4} \d\d:\d\d"


class Pages:
    """The pages of the phone. Each request like phone/boot.py answers it, and what it changed goes to the computer at once."""

    def __init__(self, db: Session, user: User, phone: Handset, client: TestClient, make: phone_link.Factory) -> None:
        self.db, self.user, self.phone, self.client, self.make = db, user, phone, client, make
        self.used: set[tuple[str, str]] = set()
        self.routes = [(p, re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", p) + "$"), methods) for p, methods in create_app().openapi()["paths"].items()]

    def ask(self, method: str, path: str, body: Any = None, **kw: Any) -> Any:
        """A request, and the entry that it made, if any."""
        app, had = self.phone.app, len(self.phone.app.st["entries"])
        with self.phone.side.here():
            before = app.before()
            r = self.client.request(method, f"/api{path}", json=body, **kw)
            app.after(before)
        assert r.status_code < 300, f"{method} {path}: {r.status_code} {r.text[:300]}"
        bare = f"/api{path}".split("?")[0]
        self.used.add((method, min((p for p, shape, methods in self.routes if shape.match(bare) and method.lower() in methods), key=lambda p: p.count("{"))))
        self.entries = app.st["entries"][had:]
        return r.json()

    def quiet(self, method: str, path: str, body: Any = None, what: str | None = None, **kw: Any) -> Any:
        """Nothing for the owner to say yes to. `what`: it still travels, and is said next to other things."""
        out = self.ask(method, path, body, **kw)
        assert [e["lines"] for e in self.entries] == ([[]] if what else []), self.entries
        assert phone_words.small(self.entries) == ([what] if what else [])
        if what:
            self._goes([])
        return out

    def do(self, method: str, path: str, body: Any, *lines: str, **kw: Any) -> Any:
        """Asked on the computer with these words, answered with yes, and the same on both."""
        out = self.ask(method, path, body, **kw)
        assert len(self.entries) == 1 and phone_check.entry(self.entries[0]), self.entries
        self._goes(list(lines))
        return out

    def _goes(self, lines: list[str]) -> None:
        db = self.db
        self.phone.push()
        phone_link.sync(db, self.make)
        said = asked(db, self.user)
        assert len(said) == len(lines) and all(re.fullmatch(want, got) for want, got in zip(lines, said, strict=True)), said
        done = answer(db, self.user)
        assert (done["added"], done["left_out"], done["stopped"]) == (bool(lines), [], False), done
        with self.phone.side.here():
            theirs = rows()
        mine = rows()
        assert mine == theirs, {k: (mine.get(k), theirs.get(k)) for k in mine.keys() | theirs.keys() if mine.get(k) != theirs.get(k)}
        phone_link.sync(db, self.make)
        assert self.phone.pull() == "taken" and self.phone.app.st["entries"] == []

    def see(self, path: str) -> Any:
        with self.phone.side.here():
            r = self.client.get(f"/api{path}")
        assert r.status_code == 200, r.text
        return r.json()

    def newest(self, path: str) -> int:
        """The number that a row has on the phone now. It changes with every copy."""
        found = self.see(path)
        return max(x["id"] for x in (found if isinstance(found, list) else found[path.rpartition("/")[2] if path.endswith(("documents", "wallets")) else "entries" if path == "/journal" else "items"]))


def rows() -> dict[str, Any]:
    """Every row of the owner on this side, under what it is, without what each device keeps by itself."""
    out = {}
    with core_db.get_engine().connect() as conn:
        st = phone_data.state(conn)
        for name in phone_data.KINDS:
            mine = [r for r in st[name].values() if name != "app_settings" or r["key"].startswith(phone_data.MINE_SETTINGS)]
            if name == "venue_listings":
                mine = [r for r in mine if r["source"] != "api"]  # each device reads the platform's own list
            if name == "notifications":
                mine = [r for r in mine if r["dedup_key"] in ("a", "b")]  # each device writes its own
            loose = phone_data.MOVING | phone_data.BY_ITSELF.get(name, set())
            for (k, n), r in phone_data._by_who(name, mine).items():
                out[f"{k} {n}"] = {c: _firm(phone_data._out(conn, name, c, r, st), loose) for c in r if c not in {phone_data._pk(name), *loose} and (name, c) not in phone_data.BIG}
    return out


def _firm(v: Any, loose: set[str]) -> Any:
    return {k: _firm(x, loose) for k, x in v.items() if k not in loose} if isinstance(v, dict) else v


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> FakeMarket:
    """Every request that leaves the app ends here."""
    market = FakeMarket(default_coins(), revolut_x=["BTC/EUR", "SOL/EUR"])

    def handle(_: httpx.HTTPTransport, r: httpx.Request) -> httpx.Response:
        r.read()
        if r.url.host in FEEDS:
            return httpx.Response(200, content=RSS)
        if r.url.host == "api.ethplorer.io":
            return httpx.Response(200, json={"ETH": {"rawBalance": "1500000000000000000"}, "tokens": []})
        if r.url.host.endswith("llama.fi"):
            return httpx.Response(200, json=[])
        return market.handler(r)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(monthly_plan, "COINS", (("BTC", "btc"), ("ETH", "eth")))
    # What phone/boot.py hands to the second engine.
    monkeypatch.setattr(scheduler, "run_started_cycle", lambda *_: None)
    monkeypatch.setattr(landscape, "refresh_in_background", lambda force=False: None)
    return market


@pytest.fixture
def pages(db: Session, hub: FakeGitHub, make: phone_link.Factory, tmp_path: Path, world: FakeMarket, monkeypatch: pytest.MonkeyPatch) -> Iterator[Pages]:
    u = new_user(db)
    venues.seed_venues(db)
    with_profile(db, u, approved_at=month_start_utc(month_key(utcnow())) - timedelta(days=5))
    research.run_cycle(db, world.factory()(), "manual")
    for key in ("a", "b"):
        db.add(Notification(user_id=u.id, kind="system", dedup_key=key, title=f"τίτλος {key}", body="κείμενο"))
    db.commit()
    phone = linked(db, u, hub, make, tmp_path)
    monkeypatch.setattr(sys, "platform", "emscripten")
    with TestClient(create_app(), headers={"X-GoldSeeker-CSRF": "1"}) as client:
        yield Pages(db, u, phone, client, make)


def _at(hours: float = 2) -> str:
    return (utcnow() + timedelta(hours=hours)).replace(microsecond=0).isoformat()


def test_everything_that_the_phone_can_do(pages: Pages) -> None:
    p, tx = pages, "/portfolio/transactions"

    # -- purchases, their papers, the thoughts about them
    buy = {"kind": "buy", "symbol": "SOL", "coingecko_id": "sol", "quantity": "2", "price_eur": "90", "fee_eur": "0.5", "executed_at": _at(-2), "note": "πρώτη"}
    p.do("POST", tx, buy, f"Αγορά 2 SOL στα 90,00 € με προμήθεια 0,50 €, {WHEN}, σημείωση «πρώτη»")
    p.do("POST", "/journal", {"source": "real", "trade_id": p.newest(tx), "reasons": ["trend"], "confidence": 3, "horizon_days": 30, "text": "ανεβαίνει"},
         r"Ημερολόγιο αποφάσεων, Αγορά SOL: Η τάση της τιμής\. Σιγουριά: .+\. Ξανά σε 30 ημέρες\. Σκέψη: «ανεβαίνει»")
    p.do("POST", "/journal", {"source": "idea", "action": "skip", "coingecko_id": "eth", "reasons": ["news", "tip"], "confidence": 1, "horizon_days": 7},
         r"Ημερολόγιο αποφάσεων, .*ETH: Μια είδηση, .+\. Ξανά σε 7 ημέρες")
    p.do("PATCH", f"/journal/{p.newest('/journal')}", {"lesson": "βιάστηκα", "confidence": 2}, r"Ημερολόγιο αποφάσεων, .*ETH: σιγουριά .+, μάθημα «βιάστηκα»")
    p.do("DELETE", f"/journal/{p.newest('/journal')}", None, r"Ημερολόγιο αποφάσεων, .*ETH: διαγραφή")
    p.do("POST", "/tax/documents", None, r"Αποδεικτικό «κινήσεις\.csv» \(1 KB\), χωρίς αγορά ακόμα", content=CSV, headers={"X-File-Name": quote("κινήσεις.csv")})
    p.do("PUT", f"/tax/documents/{p.newest('/tax/documents')}/covers", {"tx_ids": [p.newest(tx)]}, r"Αποδεικτικό «κινήσεις\.csv»: για 1 αγορά")
    p.do("DELETE", f"/tax/documents/{p.newest('/tax/documents')}", None, r"Διαγραφή αποδεικτικού «κινήσεις\.csv»")
    statement = {"content": ENGLISH.encode()}
    found = p.quiet("POST", "/portfolio/import/revolut-x/preview", **statement)
    lines = ",".join(str(x["line"]) for x in found["rows"] if x["status"] == "new")
    p.do("POST", f"/portfolio/import/revolut-x?lines={lines}", None,
         rf"Αγορά 0,001 BTC στα 50\.000,00 € με προμήθεια 0,05 €, {WHEN}, σημείωση «.+» \(2 φορές\)", rf"Πώληση 0,0005 BTC στα 60\.000,00 € με προμήθεια 0,03 €, {WHEN}, σημείωση «.+»",
         r"Αποδεικτικό «revolut\.csv» \(1 KB\), για 2 αγορές", **statement, headers={"X-Keep-Name": "revolut.csv"})
    sol = next(t["id"] for t in p.see(tx) if t["symbol"] == "SOL")
    p.do("DELETE", f"{tx}/{sol}", None, rf"Διαγραφή: Αγορά 2 SOL στα 90,00 € .+{WHEN}, σημείωση «πρώτη»")

    # -- the owner's own numbers
    p.do("POST", "/portfolio/fund/approvals", {"symbol": "ETH", "amount_eur": "10"}, "Έγκριση από το Ταμείο Ευκαιριών: ETH έως 10,00 €")
    p.do("DELETE", f"/portfolio/fund/approvals/{p.see('/portfolio/fund')['approvals'][0]['id']}", None, "Ανάκληση έγκρισης από το Ταμείο Ευκαιριών: ETH")
    p.do("PUT", "/finance/profile/draft", PROFILE, r"Πρόχειρο Οικονομικού Προφίλ \(έκδοση 2\): έσοδα 2\.000,00 €, έξοδα 750,00 €, .+")
    p.do("POST", "/finance/profile/reject", {"version": 2}, r"Απόρριψη πρόχειρου Οικονομικού Προφίλ \(έκδοση 2\)")
    p.do("PUT", "/finance/profile/draft", {**PROFILE, "emergency_savings": "20000"}, r"Πρόχειρο Οικονομικού Προφίλ \(έκδοση 3\): .+ αποταμιεύσεις 20\.000,00 €, .+")
    p.do("POST", "/finance/profile/approve", {"version": 3, "content_hash": p.see("/finance/profile")["draft"]["content_hash"]},
         r"Έγκριση Οικονομικού Προφίλ \(έκδοση 3\): .+, όριο για κρυπτονομίσματα τον μήνα .+")
    month = f"{athens_local(utcnow()):%Y-%m}"
    p.do("PUT", f"/finance/months/{month}", {"income": "2100", "expenses": [{"label": "Σπίτι", "category": "housing", "amount": "300"}]}, r"Πραγματικά ποσά, .+: έσοδα 2\.100,00 €, έξοδα 300,00 €")
    p.do("DELETE", f"/finance/months/{month}", None, "Διαγραφή πραγματικών ποσών: .+")
    p.do("PUT", "/plan", {"monthly_eur": "50", "btc_pct": 70, "day": 5}, "Μηνιαίο πλάνο: 50,00 € κάθε μήνα στις 5, 70% Bitcoin και 30% Ethereum")
    p.do("POST", "/plan/active", {"active": False}, r"Μηνιαίο πλάνο: παύση \(.+\)")
    p.do("DELETE", "/plan", None, "Διαγραφή του μηνιαίου πλάνου")

    # -- what is followed
    p.do("POST", "/watchlist", {"coingecko_id": "ada"}, r"Ada \(ADA\): στη Λίστα παρακολούθησης")
    p.do("PATCH", f"/watchlist/{p.newest('/watchlist')}", {"note": "να δω", "alert_below_eur": 90, "alert_above_eur": 500},
         "Λίστα παρακολούθησης, Ada \\(ADA\\): ειδοποίηση κάτω από 90,00 €, ειδοποίηση πάνω από 500,00 €, σημείωση «να δω»")
    p.do("DELETE", f"/watchlist/{p.newest('/watchlist')}", None, r"Ada \(ADA\): εκτός Λίστας παρακολούθησης")
    p.do("POST", "/wallets", {"address": "0x" + "ab" * 20, "label": "κρύο", "agreed": True}, r"Πορτοφόλι για παρακολούθηση: «κρύο» \(Ethereum, .+\)")
    p.quiet("POST", f"/wallets/{p.newest('/wallets')}/check")
    p.do("DELETE", f"/wallets/{p.newest('/wallets')}", None, r"Πορτοφόλι εκτός παρακολούθησης: «κρύο» .+")
    p.do("POST", "/waits", {"coingecko_id": "eth", "amount_eur": "25"}, f"Αναμονή 24 ωρών πριν από αγορά: ETH, 25,00 €, από {WHEN}")
    p.do("POST", f"/waits/{p.newest('/waits')}/stop", None, "Σταμάτημα αναμονής 24 ωρών: ETH")
    p.do("DELETE", f"/waits/{p.newest('/waits')}", None, "Διαγραφή αναμονής 24 ωρών: ETH")
    p.quiet("POST", "/reminders/read", {"text": "αύριο στις 18:00 να δω το ETH"})
    p.do("POST", "/reminders", {"due_at": _at(30), "text": "να δω το ETH", "repeat": "week"}, f"Υπενθύμιση «να δω το ETH»: {WHEN}, κάθε εβδομάδα")
    p.do("PUT", f"/reminders/{p.newest('/reminders')}", {"due_at": _at(50), "text": "να δω το BTC", "outside": True}, f"Αλλαγή υπενθύμισης «να δω το BTC»: {WHEN}, .+, με το κείμενο και στα μηνύματα έξω από την εφαρμογή")
    p.do("POST", f"/reminders/{p.newest('/reminders')}/tomorrow", None, f"Αλλαγή υπενθύμισης «να δω το BTC»: {WHEN}, .+")
    p.do("POST", f"/reminders/{p.newest('/reminders')}/done", None, "Έγινε η υπενθύμιση «να δω το BTC»")
    p.do("POST", "/reminders", {"due_at": _at(30), "text": "άλλη"}, f"Υπενθύμιση «άλλη»: {WHEN}, .+")
    p.do("DELETE", f"/reminders/{p.newest('/reminders')}", None, "Διαγραφή υπενθύμισης «άλλη»")

    # -- virtual money
    p.do("POST", "/learning/paper/account", {"start_eur": "1000"}, r"Νέος εικονικός λογαριασμός με 1\.000,00 €")
    p.do("POST", "/learning/paper/buy", {"coingecko_id": "sol", "amount_eur": "100", "stop_eur": "1"}, r"Εικονική θέση SOL: stop 1,00 €", rf"Αγορά [\d,]+ SOL στα .+ με προμήθεια .+, {WHEN} \(εικονικά χρήματα\)")
    p.do("PUT", "/learning/paper/levels/SOL", {"stop_eur": "2", "target_eur": "9000"}, r"Εικονική θέση SOL: stop 2,00 €, στόχος 9\.000,00 €")
    p.do("POST", "/learning/paper/auto", {"on": True}, "Αυτόματος πιλότος για εικονικά χρήματα: ανοιχτός")
    p.do("POST", "/learning/paper/sell", {"symbol": "SOL", "percent": 100}, rf"Πώληση [\d,]+ SOL στα .+, {WHEN} \(εικονικά χρήματα\)")
    p.do("PUT", "/learning/benchmark", {"monthly_eur": "60", "btc_pct": 80}, "Σταθερό πλάνο για σύγκριση \\(εικονικό\\): 60,00 € τον μήνα, 80% Bitcoin")

    # -- platforms and settings
    p.do("POST", "/venues", {"key": "my_venue", "name": "Δική μου"}, "Νέα πλατφόρμα: «Δική μου», χρεώσεις άγνωστες")
    p.do("PATCH", "/venues/my_venue", {"fee_model": "flat", "flat_fee_pct": "1.5", "notes": "από το site", "fees_confirmed": True}, "Πλατφόρμα Δική μου: .+")
    p.do("PUT", "/venues/my_venue/listings", {"symbols": "BTC, SOL"}, r"Νομίσματα της πλατφόρμας Δική μου: 2 νέα \(BTC, SOL\)")
    p.do("POST", "/venues/my_venue/enabled", {"enabled": True}, "Πλατφόρμα Δική μου: μετράει στη σύγκριση")
    p.do("POST", "/venues/my_venue/enabled", {"enabled": False}, "Πλατφόρμα Δική μου: δεν μετράει στη σύγκριση")
    p.do("POST", "/venues/my_venue/activate", None, "Πλατφόρμα Δική μου: είναι η πλατφόρμα που χρησιμοποιείς")
    p.quiet("POST", "/venues/kraken/listings/sync")
    p.do("PUT", "/venues/mode", {"mode": "cheapest_enabled"}, "Ρυθμίσεις, πλατφόρμα για τους υπολογισμούς: η φθηνότερη από τις ενεργοποιημένες")
    p.do("PUT", "/risk/weights", {"technical": 40, "liquidity": 20, "fundamentals": 15, "news": 10, "regime": 15}, "Ρυθμίσεις, βάρη της βαθμολογίας: .+")
    p.do("PUT", "/notifications/settings", {"quiet": {"enabled": True, "start": "22:00", "end": "08:00"}, "daily_report_hour": 10, "weekly_review_hour": 20},
         "Ρυθμίσεις, ώρα της ημερήσιας σύνοψης: 10:00", "Ρυθμίσεις, ώρα της εβδομαδιαίας ανασκόπησης: 20:00", "Ρυθμίσεις ειδοποιήσεων: ώρες ησυχίας 22:00–08:00")

    # -- the assistant and the requests
    p.quiet("POST", "/agent/chat", {"message": "τι κάνει το Bitcoin;"}, "Συζήτηση με τον βοηθό: 2 μηνύματα")
    p.do("DELETE", "/agent/messages", None, "Καθαρισμός της συζήτησης με τον βοηθό: 2 μηνύματα")
    p.do("POST", "/improvements", {"kind": "idea", "words": "να βλέπω και το χρυσάφι"}, "Αίτημα βελτίωσης: «.+»")
    p.do("PATCH", f"/improvements/{p.newest('/improvements')}", {"title": "Χρυσάφι", "text": "να το βλέπω δίπλα στο Bitcoin"}, "Αίτημα βελτίωσης «Χρυσάφι»: νέο κείμενο")
    p.do("POST", f"/improvements/{p.newest('/improvements')}/send", None, "Αίτημα βελτίωσης «Χρυσάφι»: θα σταλεί στο GitHub")
    p.do("DELETE", f"/improvements/{p.newest('/improvements')}", None, "Διαγραφή αιτήματος βελτίωσης «Χρυσάφι»")
    p.do("POST", "/improvements/send", {"kind": "broken", "words": "δεν ανοίγει το γράφημα"}, "Αίτημα βελτίωσης: «.+». Θα σταλεί στο GitHub")
    p.do("POST", "/improvements/page-error", {"page": "/portfolio", "name": "TypeError", "message": "x is undefined"}, "Σφάλμα που σημείωσε η εφαρμογή στο κινητό: «.+»")

    # -- what is read, or worked out, and leaves nothing for the computer
    p.quiet("POST", f"/notifications/{next(n['id'] for n in p.see('/notifications')['items'] if n['title'] == 'τίτλος a')}/read", None, "Διάβασες στο κινητό 1 ειδοποίηση")
    p.quiet("POST", "/notifications/read-all", None, "Διάβασες στο κινητό 1 ειδοποίηση")
    p.quiet("POST", "/intelligence/digest/hidden", {"marks": ["card:news"]}, "Τι έκλεισες με το ✕ στην Ημερήσια Σύνοψη")
    p.quiet("POST", "/intelligence/daily")
    p.quiet("POST", "/check", {"coingecko_id": "sol", "amount_eur": "20"})
    p.quiet("POST", "/check/sell", {"symbol": "BTC", "percent": 50})
    p.quiet("POST", "/opportunities/scenarios", {"amounts": ["10", "50"]})
    p.quiet("POST", "/finance/position-size", {"max_loss_eur": "10", "entry": "100", "stop": "90", "round_trip_fee_pct": "0.5"})
    p.quiet("POST", "/news/refresh")
    p.quiet("POST", "/market/landscape/refresh")
    p.quiet("POST", "/research/assets/sol/fundamentals/refresh")
    p.quiet("POST", "/research/run")
    p.quiet("POST", "/today/visit", None, "Πότε άνοιξες τη σύνοψη στο κινητό")

    # A new page that writes needs a line above.
    everything = {(m.upper(), path) for path, _, methods in p.routes for m in methods if m not in ("get", "head") and allowed(m.upper(), re.sub(r"\{[^}]+\}", "1", path))}
    assert p.used == everything
