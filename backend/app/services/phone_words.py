# ruff: noqa: E501
"""What an entry of the phone does, in Greek, for the owner to say yes or no to.

Everything that would change on the computer has words of its own, or the entry does not go in: `lines` finds nothing to
say about a change -> `UNKNOWN`. Names of coins and platforms are read from this device's own rows (`Known`), never taken
from what the phone says about a row that is already here.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.format import coin_price, eur
from app.core.timeutil import athens_local
from app.models import AssetAssessment, PortfolioTransaction, User, WatchlistItem
from app.services import phone_data

UNKNOWN = "Κάτι που δεν αναγνωρίζει αυτή η έκδοση: δεν θα μπει."
MOST_TRADES = 40  # of an imported file; the rest are counted
MAJORS = {"BTC": "bitcoin", "ETH": "ethereum"}
FEES = (("maker_fee_pct", "χρέωση maker"), ("taker_fee_pct", "χρέωση taker"), ("flat_fee_pct", "χρέωση"), ("spread_estimate_pct", "spread"))
MICA = {"unverified": "άδεια MiCA: δεν ελέγχθηκε", "owner_verified": "άδεια MiCA: την έλεγξες", "not_authorised": "χωρίς άδεια MiCA"}
MONTHS = ("Ιανουάριος", "Φεβρουάριος", "Μάρτιος", "Απρίλιος", "Μάιος", "Ιούνιος", "Ιούλιος", "Αύγουστος", "Σεπτέμβριος", "Οκτώβριος", "Νοέμβριος", "Δεκέμβριος")

Change = dict[str, Any]


class Known:
    """Rows as this device has them, and as the earlier entries of the same list would leave them."""

    def __init__(self, db: Session, user: User) -> None:
        self.db, self.user = db, user
        self.rows: dict[str, dict[str, Any] | None] = {}
        self._coins: dict[str, set[str]] = {}

    def __call__(self, name: str, w: list[Any]) -> dict[str, Any] | None:
        k = phone_data.key(name, w)
        if k not in self.rows:
            self.rows[k] = phone_data.here(self.db, self.user, name, w)
        return self.rows[k]

    def coins(self, symbol: str) -> set[str]:
        """What this computer itself calls by that symbol: its own trades, its list, its newest research. Not what the phone says."""
        symbol = symbol.upper()
        if symbol not in self._coins:
            last = select(func.max(AssetAssessment.cycle_id)).scalar_subquery()
            asks = (select(PortfolioTransaction.coingecko_id).where(PortfolioTransaction.user_id == self.user.id, func.upper(PortfolioTransaction.symbol) == symbol),
                    select(WatchlistItem.coingecko_id).where(WatchlistItem.user_id == self.user.id, func.upper(WatchlistItem.symbol) == symbol),
                    select(AssetAssessment.coingecko_id).where(AssetAssessment.cycle_id == last, func.upper(AssetAssessment.symbol) == symbol))
            self._coins[symbol] = {x for q in asks for x in self.db.scalars(q.distinct()) if x} or ({MAJORS[symbol]} if symbol in MAJORS else set())
        return self._coins[symbol]

    def learn(self, entry: dict[str, Any]) -> None:
        for c in entry["changes"]:
            now = self(c["t"], c["id"]) or c.get("seen")
            self.rows[phone_data.key(c["t"], c["id"])] = None if c["new"] is None else {**(now or {}), **c["new"]}


class _Unknown(Exception):
    pass


# ------------------------------------------------------------------ small things


def _when(v: str | None) -> str:
    return f"{athens_local(datetime.fromisoformat(v)):%d/%m/%Y %H:%M}" if v else ""


def _qty(v: Any) -> str:
    return f"{Decimal(str(v)).normalize():f}".replace(".", ",")


def _month(v: str) -> str:
    return f"{MONTHS[int(v[5:7]) - 1]} {v[:4]}"


def _quote(v: str, most: int = 160) -> str:
    v = " ".join(v.split())
    return f"«{v if len(v) <= most else v[:most].rstrip() + '…'}»"


def _pct(v: Any) -> str:
    return f"{Decimal(str(v)).normalize():f}%".replace(".", ",") if v is not None else "άγνωστο"


def _times(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def trade(row: dict[str, Any], paper: bool = False) -> str:
    d = row["data"]
    text = f"{'Αγορά' if row['kind'] == 'buy' else 'Πώληση'} {_qty(d['quantity'])} {row['symbol']} στα {coin_price(d['price_eur'])}"
    if Decimal(str(d["fee_eur"])):
        text += f" με προμήθεια {eur(d['fee_eur'])}"
    text += f", {_when(row['executed_at'])}"
    if d.get("from_fund"):
        text += ", από το Ταμείο Ευκαιριών"
    if d.get("exchanged"):
        text += ", με χρήματα από πώληση την ίδια ώρα"
    if d.get("note"):
        text += f", σημείωση {_quote(d['note'])}"
    if paper:
        why = {"stop": ", έκλεισε στο stop", "target": ", έκλεισε στον στόχο", "trail": ", έκλεισε στο κινούμενο stop", "regime": ", έκλεισε από τον κανόνα του Bitcoin", "auto": ", από τον αυτόματο πιλότο"}
        text += f" (εικονικά χρήματα{why.get(row['reason'], '')})"
    return text


# ------------------------------------------------------------------ one entry


class _Entry:
    def __init__(self, changes: list[Change], find: Known) -> None:
        self.all, self.find = changes, find

    def some(self, name: str, **want: Any) -> list[Change]:
        """Changes of a table. `old`/`new`=False: the row was not there before, or is not there after."""
        return [c for c in self.all if c["t"] == name and all((c[side] is not None) is there for side, there in want.items())]

    def row(self, c: Change) -> dict[str, Any]:
        """Everything that is known about the row: this computer's own, and what the entry says where it has none. For a row that
        goes in only when both say the same (`whole`), what the owner saw on the phone."""
        said, mine = {**(c["old"] or {}), **(c.get("seen") or {})}, self.find(c["t"], c["id"]) or {}
        return {**mine, **said} if phone_data.KINDS[c["t"]].whole else {**said, **mine}

    # -- the owner's money

    def _trade(self, row: dict[str, Any], paper: bool = False) -> str:
        """Its price comes from the coin behind the symbol: another one than this computer knows by it is said."""
        coin = row["coingecko_id"]
        return trade(row, paper) + (f". Νόμισμα: {coin}" if coin and self.find.coins(row["symbol"]) != {coin} else "")

    def portfolio_transactions(self, c: Change) -> str:
        return self._trade(c["new"]) if c["old"] is None else f"Διαγραφή: {trade(c['old'])}"

    def fund_approvals(self, c: Change) -> str | None:
        if c["old"] is None:
            return f"Έγκριση από το Ταμείο Ευκαιριών: {c['new']['symbol']} έως {eur(c['new']['data']['amount_eur'])}"
        row = self.row(c)
        if "revoked_at" in c["new"]:
            return f"Ανάκληση έγκρισης από το Ταμείο Ευκαιριών: {row['symbol']}"
        if "used_at" in c["new"] and any(x["new"]["symbol"].upper() == row["symbol"].upper() and x["new"]["data"].get("from_fund") for x in self.some("portfolio_transactions", old=False)):
            return None  # the purchase says it
        raise _Unknown

    def financial_profile_versions(self, c: Change) -> str | None:
        version, to = c["id"][0], (c["new"] or {}).get("status")
        if to == "superseded" and any((x["new"] or {}).get("status") == "active" for x in self.some(c["t"])):
            return None  # the newer one says it
        data = (c["new"] or {}).get("data") or self.row(c).get("data")
        if to == "rejected":
            return f"Απόρριψη πρόχειρου Οικονομικού Προφίλ (έκδοση {version})"
        what = {"active": "Έγκριση Οικονομικού Προφίλ", "draft": "Πρόχειρο Οικονομικού Προφίλ", None: "Αλλαγή στο πρόχειρο Οικονομικού Προφίλ"}[to]
        return f"{what} (έκδοση {version}): {_profile(data)}"

    def monthly_actuals(self, c: Change) -> str:
        month = _month(c["id"][0])
        if c["new"] is None:
            return f"Διαγραφή πραγματικών ποσών: {month}"
        d = c["new"]["data"]
        paid = [Decimal(str(x["amount"])) for x in d.get("expenses") or [] if x.get("amount") is not None]
        said = [f"έσοδα {eur(d['income'])}"] if d.get("income") is not None else []
        said += [f"έξοδα {eur(sum(paid))}"] if paid else []
        return f"Πραγματικά ποσά, {month}: {', '.join(said) or 'χωρίς ποσά ακόμα'}"

    def monthly_plans(self, c: Change) -> str:
        if c["new"] is None:
            return "Διαγραφή του μηνιαίου πλάνου"
        d = c["new"].get("data") or self.row(c).get("data")
        text = f"{eur(d['monthly_eur'])} κάθε μήνα στις {d['day']}, {d['btc_pct']}% Bitcoin και {100 - d['btc_pct']}% Ethereum"
        if c["old"] is not None and "active" in c["new"]:
            return f"Μηνιαίο πλάνο: {'ξεκινά ξανά' if c['new']['active'] else 'παύση'} ({text})"
        return f"Μηνιαίο πλάνο: {text}"

    def proof_documents(self, c: Change) -> str | None:
        row = c["new"] or c["old"]
        name, size = _quote(row["data"]["name"]), f"{max(1, round(((c['new'] or c['old']).get('size') or 0) / 1024))} KB"
        if c["new"] is None:
            return f"Διαγραφή αποδεικτικού {name}"
        now = row["data"]["tx_ids"]
        covers = f"για {_times(len(now), 'αγορά', 'αγορές')}" if now else "χωρίς αγορά ακόμα"
        if c["old"] is None:
            return f"Αποδεικτικό {name} ({size}), {covers}"
        gone = {phone_data.key("portfolio_transactions", x["id"]) for x in self.some("portfolio_transactions", new=False)}
        was = {phone_data.key("portfolio_transactions", w) for w in c["old"]["data"]["tx_ids"]}
        if gone and was - gone == {phone_data.key("portfolio_transactions", w) for w in now}:
            return None  # the purchase it covered is deleted by the same entry
        return f"Αποδεικτικό {name}: {covers}"

    # -- what is followed

    def watchlist_items(self, c: Change) -> str:
        row = self.row(c) if c["old"] is not None else c["new"]
        name = f"{row['name']} ({row['symbol']})"
        if c["new"] is None:
            return f"{name}: εκτός Λίστας παρακολούθησης"
        new, said = c["new"], []
        for col, way in (("alert_below_eur", "κάτω"), ("alert_above_eur", "πάνω")):
            if new.get(col) is not None:
                said.append(f"ειδοποίηση {way} από {coin_price(new[col])}")
            elif col in new and c["old"] is not None:
                said.append(f"χωρίς ειδοποίηση {way} από μια τιμή")
        if new.get("note"):
            said.append(f"σημείωση {_quote(new['note'])}")
        elif "note" in new and c["old"] is not None:
            said.append("χωρίς σημείωση")
        if c["old"] is None:
            return f"{name}: στη Λίστα παρακολούθησης{''.join(', ' + x for x in said)}"
        return f"Λίστα παρακολούθησης, {name}: {', '.join(said)}"

    def wallets(self, c: Change) -> str:
        from app.services import wallets

        row = c["new"] or self.row(c)
        text = f"{_quote(row['data']['label'], 60)} ({wallets.NETWORKS[row['network']][0]}, {wallets._short(row['data']['address'])})"
        return f"Πορτοφόλι για παρακολούθηση: {text}" if c["old"] is None else f"Πορτοφόλι εκτός παρακολούθησης: {text}"

    def waits(self, c: Change) -> str:
        row = c["new"] if c["old"] is None else self.row(c)
        if c["old"] is None:
            amount = row["data"].get("amount_eur")
            return f"Αναμονή 24 ωρών πριν από αγορά: {row['symbol']}{f', {eur(amount)}' if amount else ''}, από {_when(row['started_at'])}"
        return f"{'Διαγραφή' if c['new'] is None else 'Σταμάτημα'} αναμονής 24 ωρών: {row['symbol']}"

    def reminders(self, c: Change) -> str:
        from app.services import reminders

        new, row = c["new"], self.row(c)
        text = _quote(((new or {}).get("data") or row.get("data") or {}).get("text") or "")
        if new is None:
            return f"Διαγραφή υπενθύμισης {text}"
        if new.get("done_at"):
            return f"Έγινε η υπενθύμιση {text}"
        now = {**row, **new}
        when = f"{_when(now['due_at'])}, {reminders.REPEAT_EL[now['repeat']].lower()}"
        if now["data"].get("outside"):
            when += ", με το κείμενο και στα μηνύματα έξω από την εφαρμογή"
        return f"{'Υπενθύμιση' if c['old'] is None else 'Αλλαγή υπενθύμισης'} {text}: {when}"

    # -- virtual money

    def paper_trades(self, c: Change) -> str:
        return self._trade(c["new"], paper=True)

    def paper_accounts(self, c: Change) -> list[str] | None:
        new, old = c["new"], c["old"]
        if old is None:
            return [f"Νέος εικονικός λογαριασμός με {eur(new['data']['start_eur'])}"]
        said = []
        if new.get("closed_at"):
            said.append(f"Κλείνει ο εικονικός λογαριασμός που άνοιξε {_when(c['id'][0])}, και μένει στο ιστορικό")
        a, b = old.get("data") or {}, new.get("data") or {}
        for symbol in sorted({*(a.get("stops") or {}), *(b.get("stops") or {})}):
            was, now = (a.get("stops") or {}).get(symbol), (b.get("stops") or {}).get(symbol)
            if phone_data._agree(was, now, {"set_at"}):
                continue
            sold = any(x["new"]["symbol"] == symbol and x["new"]["kind"] == "sell" for x in self.some("paper_trades", old=False))
            if now is None:
                said += [] if sold else [f"Εικονική θέση {symbol}: χωρίς stop και στόχο"]
                continue
            levels = [f"{word} {coin_price(now[k])}" for k, word in (("stop_eur", "stop"), ("target_eur", "στόχος")) if now.get(k)]
            levels += ["με τον κανόνα της εφαρμογής"] if now.get("rule") else []
            said.append(f"Εικονική θέση {symbol}: {', '.join(levels)}")
        if (on := (b.get("auto") or {}).get("on")) != (a.get("auto") or {}).get("on"):
            said.append(f"Αυτόματος πιλότος για εικονικά χρήματα: {'ανοιχτός' if on else 'κλειστός'}")
        if (plan := b.get("dca")) != a.get("dca") and plan:
            said.append(f"Σταθερό πλάνο για σύγκριση (εικονικό): {eur(plan['monthly_eur'])} τον μήνα, {plan['btc_pct']}% Bitcoin")
        if not said and not self._quiet_account(c):
            raise _Unknown
        return said

    def _quiet_account(self, c: Change) -> bool:
        """What moves together with a trade: the platform of the first one, the levels of a position that closed, the
        moment a switch was pressed again."""
        if self.some("paper_trades", old=False):
            return True
        a, b = c["old"].get("data") or {}, c["new"].get("data") or {}
        return set(c["new"]) <= {"data", *phone_data.MOVING} and phone_data._agree(a, b, {"set_at", "since", "last"})

    # -- thoughts

    def decision_entries(self, c: Change) -> str | None:
        from app.services import journal

        new, old = c["new"], c["old"]
        row = new if old is None else self.row(c)
        what = f"{journal.ACTIONS[row['action']]} {row['symbol']}{' (εικονικά χρήματα)' if row['source'] == 'paper' else ''}"
        if new is None:
            return f"Ημερολόγιο αποφάσεων, {what}: διαγραφή"
        d = new.get("data") or {}
        if old is None:
            why = ", ".join(journal.REASONS[r] for r in d["reasons"])
            text = f"Ημερολόγιο αποφάσεων, {what}: {why}. Σιγουριά: {journal.CONFIDENCE[d['confidence']].lower()}. Ξανά σε {new['horizon_days']} ημέρες"
            return text + "".join(f". {word}: {_quote(d[k])}" for k, word in (("text", "Σκέψη"), ("against", "Τι θα το διέψευδε"), ("lesson", "Μάθημα")) if d.get(k))
        was, said = old.get("data") or {}, []
        if d.get("reasons") != was.get("reasons"):
            said.append(", ".join(journal.REASONS[r] for r in d["reasons"]))
        if d.get("confidence") != was.get("confidence"):
            said.append(f"σιγουριά {journal.CONFIDENCE[d['confidence']].lower()}")
        if "horizon_days" in new:
            said.append(f"ξανά σε {new['horizon_days']} ημέρες")
        for k, word in (("text", "σκέψη"), ("against", "τι θα το διέψευδε"), ("lesson", "μάθημα")):
            if d.get(k) != was.get(k):
                said.append(f"{word} {_quote(d[k])}" if d.get(k) else f"χωρίς {word}")
        if said:
            return f"Ημερολόγιο αποφάσεων, {what}: {', '.join(said)}"
        for col, name in (("tx_id", "portfolio_transactions"), ("paper_trade_id", "paper_trades")):
            if col in new and (self.some(name, new=False) if new[col] is None else self.some(name, old=False)):
                return None  # its trade was deleted, or written again, by the same entry
        raise _Unknown

    def improvement_requests(self, c: Change) -> str:
        new, old = c["new"], c["old"]
        d = (new or {}).get("data") or self.row(c).get("data")
        title = _quote(d["title"])
        if new is None:
            return f"Διαγραφή αιτήματος βελτίωσης {title}"
        if old is None:
            who = "Σφάλμα που σημείωσε η εφαρμογή στο κινητό" if new["auto"] else "Αίτημα βελτίωσης"
            return f"{who}: {title}{'. Θα σταλεί στο GitHub' if d.get('wanted') else ''}"
        was, said = old["data"], []
        if (was.get("title"), was.get("text")) != (d.get("title"), d.get("text")):
            said.append("νέο κείμενο")
        if bool(d.get("wanted")) != bool(was.get("wanted")):
            said.append("θα σταλεί στο GitHub" if d.get("wanted") else "δεν φεύγει μόνο του")
        if not said:
            raise _Unknown
        return f"Αίτημα βελτίωσης {title}: {', '.join(said)}"

    # -- platforms

    def venues(self, c: Change) -> str | None:
        new, old = c["new"], c["old"]
        if old is None:
            return f"Νέα πλατφόρμα: {_quote(new['name'], 120)}, {', '.join(self._new_venue(new))}"
        name = self.row(c)["name"]
        if set(new) - phone_data.MOVING == {"is_active"} and not new["is_active"] and any((x["new"] or {}).get("is_active") for x in self.some("venues")):
            return None  # another one took its place
        said = ["είναι η πλατφόρμα που χρησιμοποιείς"] if new.get("is_active") else []
        if "enabled" in new and not new.get("is_active"):
            said.append("μετράει στη σύγκριση" if new["enabled"] else "δεν μετράει στη σύγκριση")
        for col, word in FEES:
            if col in new:
                said.append(f"{word} {_pct(old[col])} → {_pct(new[col])}")
        if "min_fee_eur" in new:
            said.append(f"ελάχιστη χρέωση {eur(old['min_fee_eur'])} → {eur(new['min_fee_eur'])}")
        if "fee_model" in new:
            said.append(f"τύπος χρέωσης: {'maker και taker' if new['fee_model'] == 'maker_taker' else 'ένα ποσοστό'}")
        if "supports_limit_orders" in new:
            said.append("με εντολές limit" if new["supports_limit_orders"] else "χωρίς εντολές limit")
        if "name" in new:
            said.append(f"νέο όνομα {_quote(new['name'], 120)}")
        if "mica_status" in new:
            said.append(MICA[new["mica_status"]])
        if "fees_source_url" in new:
            said.append(f"σελίδα χρεώσεων {new['fees_source_url'] or 'καμία'}")
        if "notes" in new:
            said.append(f"σημειώσεις {_quote(new['notes'])}" if new["notes"] else "χωρίς σημειώσεις")
        if not said and "fees_verified_at" in new:
            said.append("οι χρεώσεις είναι ελεγμένες από σένα")
        if not said:
            raise _Unknown
        return f"Πλατφόρμα {name}: {', '.join(said)}"

    def _new_venue(self, new: dict[str, Any]) -> list[str]:
        said = [f"{word} {_pct(new[col])}" for col, word in FEES if new[col] is not None] or ["χρεώσεις άγνωστες"]
        said += [f"ελάχιστη χρέωση {eur(new['min_fee_eur'])}"] if new["min_fee_eur"] is not None else []
        said += ["ελεγμένες από σένα"] if new["fees_verified_at"] else []
        said += ["είναι η πλατφόρμα που χρησιμοποιείς"] if new["is_active"] else ["μετράει στη σύγκριση"] if new["enabled"] else []
        said += [MICA[new["mica_status"]]] if new["mica_status"] != "unverified" else []
        said += [f"σελίδα χρεώσεων {new['fees_source_url']}"] if new["fees_source_url"] else []
        return said + ([f"σημειώσεις {_quote(new['notes'])}"] if new["notes"] else [])

    # -- settings

    def app_settings(self, c: Change) -> str:
        from app.services import notifications, scoring

        name, new, old = c["id"][0], c["new"]["value"], (c["old"] or {}).get("value")
        if name == "agent.name":
            return f"Ρυθμίσεις, όνομα του βοηθού: {_quote(new)}"
        if name in ("daily_report_hour", "weekly_review_hour"):
            return f"Ρυθμίσεις, ώρα της {'ημερήσιας σύνοψης' if name[0] == 'd' else 'εβδομαδιαίας ανασκόπησης'}: {new:02d}:00"
        if name == "scoring.weights":
            return f"Ρυθμίσεις, βάρη της βαθμολογίας: {', '.join(f'{scoring.FACTOR_EL[k]} {new[k]}' for k in scoring.FACTORS)}"
        if name == "venue_mode":
            return f"Ρυθμίσεις, πλατφόρμα για τους υπολογισμούς: {'μόνο η ενεργή' if new == 'active_only' else 'η φθηνότερη από τις ενεργοποιημένες'}"
        if name.startswith("notifications:"):
            was, now = notifications.filled(old), notifications.filled(new)
            said = [f"{notifications.KINDS[k][0]}: {'ναι' if v else 'όχι'}" for k, v in now["kinds"].items() if v != was["kinds"][k]]
            said += [f"μηνύματα σε {k}: {'ναι' if v else 'όχι'}" for k, v in now["channels"].items() if v != was["channels"][k]]
            if now["quiet"] != was["quiet"]:
                said.append(f"ώρες ησυχίας {now['quiet']['start']}–{now['quiet']['end']}" if now["quiet"]["enabled"] else "χωρίς ώρες ησυχίας")
            if now["critical_during_quiet"] != was["critical_during_quiet"]:
                said.append(f"τα κρίσιμα και στις ώρες ησυχίας: {'ναι' if now['critical_during_quiet'] else 'όχι'}")
            return f"Ρυθμίσεις ειδοποιήσεων: {'; '.join(said) or 'όπως είναι'}"
        raise _Unknown

    # -- many rows at once

    def listings(self) -> list[str]:
        out = []
        for venue in sorted({c["id"][0] for c in self.some("venue_listings")}):
            mine = [c for c in self.some("venue_listings") if c["id"][0] == venue]
            name = (self.find("venues", [venue]) or {}).get("name") or venue
            new, gone = [c["id"][1] for c in mine if c["old"] is None], [c["id"][1] for c in mine if c["new"] is None]
            said = [f"{_times(len(x), one, many)} ({', '.join(sorted(x)[:12])}{'…' if len(x) > 12 else ''})" for x, one, many in ((new, "νέο", "νέα"), (gone, "φεύγει", "φεύγουν")) if x]
            out.append(f"Νομίσματα της πλατφόρμας {name}: {', '.join(said)}")
        return out

    def trades(self) -> list[str]:
        """One line each. Of a long file the first ones, and the rest counted."""
        every = self.some("portfolio_transactions")
        if len(every) <= MOST_TRADES + 5:
            return [self.portfolio_transactions(c) for c in every]
        rest = every[MOST_TRADES:]
        kinds = Counter(("Διαγραφή" if c["new"] is None else "Αγορά" if c["new"]["kind"] == "buy" else "Πώληση") for c in rest)
        words = {"Αγορά": "αγορές", "Πώληση": "πωλήσεις", "Διαγραφή": "διαγραφές"}
        said = ", ".join(f"{n} {words[k]}" for k, n in kinds.items())
        return [*(self.portfolio_transactions(c) for c in every[:MOST_TRADES]), f"Και άλλες {len(rest)} κινήσεις: {said}"]


def _profile(d: dict[str, Any]) -> str:
    from app.schemas.finance import FinancialProfile
    from app.services.finance_engine import compute_summary

    p = FinancialProfile.model_validate(d)
    s, o = compute_summary(p), p.objectives
    said = [f"έσοδα {eur(s.monthly_income)}", f"έξοδα {eur(s.monthly_expenses)}", f"μετρητά {eur(p.available_cash)}", f"αποταμιεύσεις {eur(p.emergency_savings)}", f"αξία κρυπτό {eur(p.crypto_holdings_value)}"]
    if o.desired_monthly_investment is not None:
        said.append(f"για επένδυση τον μήνα {eur(o.desired_monthly_investment)}")
    if o.max_acceptable_monthly_loss_eur is not None:
        said.append(f"μέγιστη ζημιά τον μήνα {eur(o.max_acceptable_monthly_loss_eur)}")
    said.append(f"όριο για κρυπτονομίσματα τον μήνα {eur(s.crypto_monthly_cap)}")
    return ", ".join(said)


def _little(changes: Iterable[Change]) -> list[str]:
    changes, said = list(changes), []
    if n := sum(c["t"] == "agent_messages" and c["old"] is None for c in changes):
        said.append(f"Συζήτηση με τον βοηθό: {_times(n, 'μήνυμα', 'μηνύματα')}")
    if any(c["t"] == "agent_messages" and c["old"] is not None for c in changes):
        said.append("Συζήτηση με τον βοηθό: μια πρόταση που δέχτηκες")
    if n := sum(c["t"] == "notifications" for c in changes):
        said.append(f"Διάβασες στο κινητό {_times(n, 'ειδοποίηση', 'ειδοποιήσεις')}")
    keys = [str(c["id"][0]) for c in changes if c["t"] == "app_settings"]
    if any(k.startswith("digest.") for k in keys):
        said.append("Τι έκλεισες με το ✕ στην Ημερήσια Σύνοψη")
    if any(k.startswith("visit:") for k in keys):
        said.append("Πότε άνοιξες τη σύνοψη στο κινητό")
    return said


def small(entries: Iterable[dict[str, Any]]) -> list[str]:
    """Things that nobody is asked about one by one. Still said, together with what they come with."""
    from app.services import phone_check

    return _little(c for e in entries if phone_check.entry(e) for c in e["changes"] if phone_data.is_quiet(c))


def lines(entry: dict[str, Any], find: Known) -> list[str]:
    """What the owner is asked about, or [UNKNOWN]. Empty when all of it is small. `find` has learned the entries before it."""
    quiet = [c for c in entry["changes"] if phone_data.is_quiet(c)]
    loud = [c for c in entry["changes"] if not phone_data.is_quiet(c)]
    e, out = _Entry(loud, find), []
    try:
        for c in loud:
            if c["t"] in ("portfolio_transactions", "venue_listings", "agent_messages"):
                continue
            said = getattr(e, c["t"])(c)
            out += said if isinstance(said, list) else [said] if said else []
        first = e.trades() + e.listings()
        if n := len(e.some("agent_messages")):
            first.append(f"Καθαρισμός της συζήτησης με τον βοηθό: {_times(n, 'μήνυμα', 'μηνύματα')}")
        if (loud and not first + out) or (quiet and not _little(quiet)):
            raise _Unknown
    except (_Unknown, KeyError, TypeError, ValueError, ArithmeticError, AttributeError, IndexError):
        return [UNKNOWN]
    counted = Counter(first + out)
    return [x if n == 1 else f"{x} ({n} φορές)" for x, n in counted.items()]
