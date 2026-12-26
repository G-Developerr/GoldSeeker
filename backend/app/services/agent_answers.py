# ruff: noqa: E501
"""The assistant's answers to the wishes of agent_rules: the owner's own coins one by one, the pilot,
why a coin was left out, and plain questions about the assistant, the account and the platform.

Nothing here decides for the owner and nothing is changed: every figure comes from the app's records.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.core.db import utcnow
from app.core.device import on_phone
from app.models import AssetAssessment, NewsItem, SignalLedgerEntry
from app.providers.base import ProviderError
from app.services import (
    account_safety,
    agent_pages,
    autopaper,
    backups,
    benchmark,
    correlation,
    digest,
    entries,
    events,
    guard,
    health,
    listings,
    news,
    outcomes,
    paper,
    portfolio_path,
    scoring,
    truth,
    watchlist,
)
from app.services import agent_nlu as nlu
from app.services import agent_rules as rules
from app.services import agent_skills as sk
from app.services import portfolio as port
from app.services import today as goals_svc
from app.services.agent_skills import (
    ATHENS,
    STATUS_EL,
    Ctx,
    Section,
    asset_link,
    count,
    eur,
    pct,
    plain_pct,
    rate,
    when,
)
from app.services.filters import REASON_EL
from app.services.research import OWN

MINE = ["Οι κινήσεις σου (μόνο στις δικές σου συσκευές)"]
FOLIO = ("Χαρτοφυλάκιο", "/portfolio")
GUARD = ("Φύλακας", "/guard")
NOTHING = "Δεν έχεις γράψει αγορές ακόμα, οπότε δεν έχω κάτι δικό σου να μετρήσω. Γράψ' τες στο Χαρτοφυλάκιο ή ανέβασε το CSV της πλατφόρμας σου."
signed = sk._signed  # noqa: SLF001


def _summary(ctx: Ctx) -> dict[str, Any]:
    return port.public(port.summary(ctx.db, ctx.user, record_snapshot=False))


def _empty(ctx: Ctx, missing: str = "") -> Section:
    """Why there is nothing to measure: nothing was ever bought, all of it was sold, or a figure is `missing`."""
    if not port.transactions(ctx.db, ctx.user):
        return Section(NOTHING, [FOLIO], ["Πόσα μπορώ να βάλω;"], MINE, True)
    if missing:
        return Section(f"Δεν μπορώ να το μετρήσω τώρα. {missing}", [FOLIO, ("Πλατφόρμες Αγοράς", "/venues")], ["Πώς πάει το χαρτοφυλάκιό μου;"], MINE, True)
    return Section("Δεν έχεις τώρα ανοιχτές αγορές: όσα είχες γράψει έχουν πουληθεί.", [FOLIO, ("Κέρδη / Ζημιές", "/pnl")], ["Πόσα έχω κερδίσει από πωλήσεις;"], MINE, True)


def _missing(held: list[dict[str, Any]]) -> str:
    """Which of them have no result, and what is not known about them."""
    price = [h["symbol"] for h in held if h["value_eur"] is None]
    fee = [h["symbol"] for h in held if h["value_eur"] is not None and h["unrealized_eur"] is None]
    parts = ([f"Δεν έχω τιμή για {', '.join(price)}."] if price else []) + ([f"Δεν ξέρω τη χρέωση πώλησης της πλατφόρμας σου, οπότε λείπει το αποτέλεσμα για {', '.join(fee)}."] if fee else [])
    return " ".join(parts)


def _aged(held: list[dict[str, Any]]) -> list[str]:
    """A price that was not read lately is never shown as if it were today's."""
    old = [f"{h['symbol']} ({sk.ago(h['price_retrieved_at']) or 'άγνωστο πότε'})" for h in held if h.get("price_stale") and h["price_eur"]]
    return [f"⚠ Με παλιά τιμή: {', '.join(old)}. Τώρα μπορεί να είναι αλλιώς."] if old else []


# ---------------------------------------------------------------- the owner's own coins


def rank(ctx: Ctx) -> Section:
    """Which of the owner's coins does best, or worst."""
    every = _summary(ctx)["holdings"]
    held, left = [h for h in every if h["unrealized_pct"] is not None], [h for h in every if h["unrealized_pct"] is None]
    if not held:
        return _empty(ctx, _missing(left))
    worst = ctx.plan.about == "worst"
    held.sort(key=lambda h: h["unrealized_pct"], reverse=not worst)
    first = held[0]
    if len(held) == 1:
        lines = [f"{'Αποτέλεσμα έχω μόνο για το' if left else 'Έχεις μόνο'} {first['symbol']}: {signed(first['unrealized_eur'])} ({pct(first['unrealized_pct'])})."]
    elif worst:
        up = first["unrealized_pct"] >= 0
        lines = [f"Πιο χαμηλά πάει το {first['symbol']}: {pct(first['unrealized_pct'])}, δηλαδή {signed(first['unrealized_eur'])}." + (" Και αυτό είναι πάνω από όσα σου κόστισε." if up else "")]
    elif first["unrealized_pct"] > 0:
        lines = [f"Πιο ψηλά πάει το {first['symbol']}: {pct(first['unrealized_pct'])}, δηλαδή {signed(first['unrealized_eur'])}."]
    else:
        lines = [f"Κανένα δεν είναι σε κέρδος τώρα. Τη μικρότερη ζημιά έχει το {first['symbol']}: {pct(first['unrealized_pct'])}, δηλαδή {signed(first['unrealized_eur'])}."]
    if len(held) > 1:
        lines.append("Όλα με τη σειρά: " + " · ".join(f"{h['symbol']} {pct(h['unrealized_pct'])}" for h in held[:10]) + ".")
        by_eur = (min if worst else max)(held, key=lambda h: float(h["unrealized_eur"]))
        if by_eur is not first:
            lines.append(f"Σε ευρώ {('η μεγαλύτερη ζημιά' if float(by_eur['unrealized_eur']) < 0 else 'το μικρότερο κέρδος') if worst else 'το καλύτερο αποτέλεσμα' if float(by_eur['unrealized_eur']) > 0 else 'η μικρότερη ζημιά'} είναι στο {by_eur['symbol']}: {signed(by_eur['unrealized_eur'])}.")
    lines += [_missing(left)] if left else []
    lines += [*_aged(held), "Οι χρεώσεις πώλησης είναι μέσα."]
    if worst and first["unrealized_pct"] < 0:
        lines.append("Το ότι έπεσε πιο πολύ δεν το κάνει ευκαιρία. Δες πρώτα αν στέκει ακόμα το stop του.")
    return Section("\n".join(lines), [FOLIO, GUARD], [f"Πόσο πρέπει να ανέβει το {first['symbol']} για να έρθω στα ίσα;", "Πού είναι τα stop μου;"], MINE, True)


def bought_well(ctx: Ctx) -> Section:
    """The best, or the worst, single purchase: today's price against the price paid."""
    held = _summary(ctx)["holdings"]
    prices = {h["symbol"]: h["price_eur"] for h in held if h["price_eur"]}
    rows = [(Decimal(str(prices[t.symbol])) / t.price_eur * 100 - 100, t) for t in port.transactions(ctx.db, ctx.user) if t.kind == "buy" and t.symbol in prices and t.price_eur > 0]
    if not rows:
        return _empty(ctx, _missing(held))
    worst = ctx.plan.about == "worst_buy"
    rows.sort(key=lambda r: r[0], reverse=not worst)
    title = "Οι αγορές σου που είναι πιο κάτω τώρα:" if worst else "Οι αγορές σου που είναι πιο ψηλά τώρα:"
    lines = [title] + [f"• {t.symbol}, {t.executed_at.astimezone(ATHENS):%d/%m/%Y}, στα {rate(t.price_eur)}: από τότε {pct(float(move))}." for move, t in rows[:3]]
    lines += _aged([h for h in held if h["symbol"] in {t.symbol for _, t in rows[:3]}])
    lines.append("Μετράω τα νομίσματα που έχεις ακόμα, με την τιμή τώρα απέναντι στην τιμή που πλήρωσες, χωρίς χρεώσεις.")
    return Section("\n".join(lines), [FOLIO, ("Ημερολόγιο", "/journal")], ["Ποιες αποφάσεις μου βγήκαν σωστές;"], MINE, True)


def even(ctx: Ctx) -> Section:
    """How far each owned coin must rise to give back what it cost, after the fee of the sale."""
    s = _summary(ctx)
    asked = ctx.plan.coins
    if ctx.plan.followup and not any(h["symbol"] in asked for h in s["holdings"]):
        asked = []  # the coin of the last question is not one of the owner's: then it was about all of them
    held = [h for h in s["holdings"] if not asked or h["symbol"] in asked]
    if not held:
        if asked:
            return Section(f"Δεν έχεις γράψει {asked[0]} στο Χαρτοφυλάκιο, οπότε δεν ξέρω από ποια τιμή να μετρήσω.", [FOLIO], [f"Πες μου για το {asked[0]}"], MINE, True)
        return _empty(ctx)
    lines = []
    for h in held[:8]:
        if h["break_even_eur"] is None:
            lines.append(f"• {h['symbol']}: δεν ξέρω τη χρέωση πώλησης της πλατφόρμας σου, οπότε δεν το υπολογίζω.")
        elif h["to_even_pct"] is None:
            lines.append(f"• {h['symbol']}: στα ίσα στα {rate(h['break_even_eur'])}. Δεν έχω τωρινή τιμή για να πω πόσο απέχει.")
        elif h["to_even_pct"] <= 0:
            lines.append(f"• {h['symbol']}: είσαι ήδη πάνω από τα ίσα ({rate(h['break_even_eur'])}). Αντέχει πτώση {plain_pct(abs(h['to_even_pct']))} πριν γυρίσει σε ζημιά.")
        else:
            lines.append(f"• {h['symbol']}: θέλει {pct(h['to_even_pct'])}, δηλαδή τιμή {rate(h['break_even_eur'])}. {'Η τελευταία τιμή ήταν' if h['price_stale'] else 'Τώρα είναι'} {rate(h['price_eur'])}.")
    head = "Για να πάρεις πίσω όσα έβαλες, με τις χρεώσεις μέσα:"
    foot = "Όσο πέφτει η τιμή, τόσο μεγαλύτερη άνοδος χρειάζεται: μετά από -50% θέλει +100%. Γι' αυτό μετράει πιο πολύ το stop παρά η αναμονή."
    return Section("\n".join([head, *lines, *_aged(held[:8]), foot]), [FOLIO, GUARD], ["Πού είναι τα stop μου;", "Ποιο νόμισμά μου πάει χειρότερα;"], MINE, True)


def at_price(ctx: Ctx) -> Section:
    """«αν το SOL πάει στα 100 πόσα κερδίζω;»: with what the owner really has."""
    sym, target = ctx.plan.coins[0], ctx.plan.target_eur
    h = next((x for x in _summary(ctx)["holdings"] if x["symbol"] == sym), None)
    if h is None or not target:
        return sk.scenario(ctx)
    said = []
    if nlu.says(ctx.plan.tokens, "δολαρια|δολαριο|δολαριων|usd|usdt|dollars|dollar") or any(t.number == target and t.unit == "$" for t in ctx.plan.tokens):
        per_euro = ctx.live.binance_price(sk.history.EURUSDT)
        if not per_euro:
            return Section("Το είπες σε δολάρια και δεν έχω τώρα την ισοτιμία. Πες μου την τιμή σε ευρώ ή δοκίμασε ξανά σε λίγο.", [FOLIO], [], MINE, True)
        said, target = [f"{sk._usd(target)} είναι {rate(target / per_euro)} τώρα."], target / per_euro  # noqa: SLF001
    held, cost = Decimal(h["quantity"].replace(",", "")), Decimal(h["cost_eur"])
    qty = held
    if nlu.says(ctx.plan.tokens, rules.SELL):  # «αν πουλήσω 1 SOL στα 200;», «… τα μισά στα 200;»
        if ctx.plan.percent and 0 < ctx.plan.percent < 100:
            qty = held * Decimal(str(ctx.plan.percent)) / 100
        elif ctx.plan.quantity:
            qty = min(held, Decimal(str(ctx.plan.quantity)))
    part = qty != held
    cost = cost * qty / held if part else cost
    gross = port.money(qty * Decimal(str(target)))
    fee = port._sell_fee(port.active_venue(ctx.db), gross)  # noqa: SLF001 - the same order that the break-even counts
    got = None if fee is None else gross - fee
    if got is None:
        return Section("Δεν ξέρω τη χρέωση πώλησης της πλατφόρμας σου, οπότε δεν μπορώ να το υπολογίσω σωστά.", [("Πλατφόρμες Αγοράς", "/venues")], [], MINE, True)
    result = got - cost
    lines = [*said, f"Έχεις {h['quantity'].replace('.', ',')} {sym}, που σου κόστισαν {eur(Decimal(h['cost_eur']))}."]
    if part:
        lines.append(f"Για {f'{qty.normalize():f}'.replace('.', ',')} {sym}, με κόστος {eur(cost)}:")
    if h["price_eur"]:
        lines.append(f"Από {rate(h['price_eur'])} σε {rate(target)} είναι {pct((target / h['price_eur'] - 1) * 100)}.")
    lines.append(f"Στα {rate(target)} θα έπαιρνες {eur(got)} μετά τη χρέωση, δηλαδή {signed(result)} συνολικά ({pct(float(result / cost * 100)) if cost else '—'}).")
    lines += [*_aged([h]), "Είναι υπολογισμός, όχι πρόβλεψη."]
    return Section("\n".join(lines), [FOLIO, GUARD], [f"Πού είναι το stop του {sym};", f"Πόσο πρέπει να ανέβει το {sym} για να έρθω στα ίσα;"], MINE, True)


def mix(ctx: Ctx) -> Section:
    """How spread out the money is, and whether the coins move together."""
    s = port.summary(ctx.db, ctx.user, record_snapshot=False)
    held = [h for h in s["holdings"] if h.get("weight_pct") is not None]
    if not held:
        return _empty(ctx, _missing(s["holdings"]))
    held.sort(key=lambda h: -h["weight_pct"])
    top = held[0]
    lines = [f"Έχεις {count(len(held), 'νόμισμα', 'νομίσματα')}. Το μεγαλύτερο μέρος είναι στο {top['symbol']}: {plain_pct(top['weight_pct'], 0)}." if len(held) > 1 else f"Όλα είναι σε ένα νόμισμα, το {top['symbol']}."]
    if len(held) > 1:
        lines.append("Μοίρασμα: " + " · ".join(f"{h['symbol']} {plain_pct(h['weight_pct'], 0)}" for h in held[:8]) + ".")
    ids = {h["symbol"]: h["coingecko_id"] for h in held if h["coingecko_id"]}
    past = correlation.histories(ctx.db, list(ids.values()))
    pairs = [(a, b, c) for i, a in enumerate(ids) for b in list(ids)[i + 1 :] if (c := correlation.correlation(past.get(ids[a]), past.get(ids[b]))) is not None]
    if pairs:
        mean = sum(c for *_, c in pairs) / len(pairs)
        a, b, c = max(pairs, key=lambda p: p[2])
        lines.append(f"Κινούνται {'πολύ μαζί' if mean >= 0.7 else 'αρκετά μαζί' if mean >= 0.4 else 'χωριστά σε μεγάλο βαθμό'}: μέση συσχέτιση {sk.num(mean)} (1 σημαίνει ίδια κίνηση). Πιο όμοια είναι {a} και {b}, {sk.num(c)}.")
        if mean >= 0.4:
            lines.append("Άρα τα πολλά νομίσματα δεν σε προστατεύουν όσο φαίνεται: σε μεγάλη πτώση πέφτουν όλα. Προστασία είναι το stop και το ποσό που έχεις μέσα.")
    elif len(held) > 1:
        lines.append("Δεν έχω αρκετό κοινό ιστορικό για να μετρήσω πόσο μοιάζουν οι κινήσεις τους.")
    return Section("\n".join(lines), [FOLIO, ("Διαχείριση Ρίσκου", "/risk"), GUARD], ["Τι παθαίνω αν πέσει το Bitcoin 20%;", "Πού είναι τα stop μου;"], [*MINE, "Τιμές των σαρώσεων"], True)


def since(ctx: Ctx) -> Section:
    """When a coin was bought and for how long it has been held."""
    txs = port.transactions(ctx.db, ctx.user)
    if not txs:
        return _empty(ctx)
    lines: list[str] = []
    today_ = utcnow().astimezone(ATHENS).date()
    have = {h["symbol"] for h in _summary(ctx)["holdings"]}

    def days(at: datetime) -> int:
        return (today_ - at.astimezone(ATHENS).date()).days

    open_ = {o.symbol: o for o in guard.opened(txs)}
    for sym in ctx.plan.coins[:3]:
        own = [t for t in txs if t.symbol == sym]
        if not own:
            lines.append(f"Δεν έχεις γράψει καμία κίνηση με {sym}.")
            continue
        o = open_.get(sym)
        lines.append(f"{sym}: το έχεις {count(days(o.at), 'ημέρα', 'ημέρες')}, από τις {o.at.astimezone(ATHENS):%d/%m/%Y}." if o and days(o.at) else f"{sym}: το αγόρασες σήμερα." if o else f"{sym}: το έχεις." if sym in have else f"{sym}: δεν το έχεις τώρα.")
        word = {"buy": "αγορά", "sell": "πώληση"}
        shown = own[-6:]
        if len(own) > len(shown):
            lines.append(f"Οι τελευταίες {len(shown)} από {len(own)} κινήσεις:")
        lines += [f"• {t.executed_at.astimezone(ATHENS):%d/%m/%Y}: {word.get(t.kind, t.kind)} {eur(t.gross)} στα {rate(t.price_eur)}" for t in shown]
    if not lines:
        lines = ["Από πότε έχεις το κάθε νόμισμα:"] + [f"• {o.symbol}: από τις {o.at.astimezone(ATHENS):%d/%m/%Y} ({count(days(o.at), 'ημέρα', 'ημέρες')})" for o in sorted(open_.values(), key=lambda o: o.at)]
        rest = sorted(have - set(open_))
        lines += [f"Έχεις και {', '.join(rest)}."] if rest else []
    return Section("\n".join(lines), [FOLIO], ["Πώς πάει το χαρτοφυλάκιό μου;"], MINE, True)


def fees_paid(ctx: Ctx) -> Section:
    """Every fee the owner's own records hold, real and virtual."""
    txs = port.transactions(ctx.db, ctx.user)
    lines = []
    if txs:
        paid = sum((t.fee_eur for t in txs), Decimal(0))
        turned = sum((t.gross for t in txs), Decimal(0))
        lines.append(f"Σε προμήθειες έχεις πληρώσει {eur(port.money(paid))}, σε {count(len(txs), 'κίνηση', 'κινήσεις')}" + (f": {plain_pct(float(paid / turned * 100), 2)} όσων αγόρασες και πούλησες." if turned else "."))
        year = utcnow().astimezone(ATHENS).year
        this = sum((t.fee_eur for t in txs if t.executed_at.astimezone(ATHENS).year == year), Decimal(0))
        if this != paid:
            lines.append(f"Από αυτά φέτος: {eur(port.money(this))}.")
        lines.append("Μετράω ό,τι έχεις γράψει ή ανεβάσει. Το spread δεν φαίνεται ποτέ ως χρέωση, άρα δεν είναι μέσα.")
    else:
        lines.append("Δεν έχεις γράψει αληθινές κινήσεις, άρα δεν ξέρω να έχεις πληρώσει χρεώσεις.")
    s = paper.summary(ctx.db, ctx.user, None, record_snapshot=False)
    if s is not None:
        lines.append(f"Στον εικονικό λογαριασμό οι χρεώσεις θα ήταν {eur(s['fees_paid_eur'])}.")
    lines.append("Για μένα δεν έχεις πληρώσει τίποτα χωρίς να το εγκρίνεις: τα έξοδα AI φαίνονται στον Κανόνα #1.")
    return Section("\n".join(lines), [("Ετήσια κατάσταση", "/statement"), ("Πλατφόρμες Αγοράς", "/venues"), ("Κανόνας #1", "/rule-1")], ["Τι χρεώσεις έχει η πλατφόρμα μου;"], MINE, True)


def sell_all(ctx: Ctx) -> Section:
    """What selling everything now would bring, after the platform's costs. A figure, not advice."""
    held = [h for h in _summary(ctx)["holdings"]]
    if not held:
        return _empty(ctx)
    venue = port.active_venue(ctx.db)
    known = [h for h in held if h["value_eur"] is not None]
    if not known:
        return Section("Δεν έχω πρόσφατη τιμή για όσα έχεις, οπότε δεν μπορώ να το υπολογίσω τώρα.", [FOLIO], [], MINE, True)
    gross = sum((Decimal(h["value_eur"]) for h in known), Decimal(0))
    nets = [guard.net_of(Decimal(1), float(h["value_eur"]), venue) for h in known]
    cost = sum((Decimal(h["cost_eur"]) for h in known), Decimal(0))
    now_ = "με τις τελευταίες τιμές που έχω" if any(h["price_stale"] for h in known) else "τώρα"
    if any(n is None for n in nets):
        lines = [f"Αξίζουν {eur(gross)} {now_}. Δεν ξέρω τη χρέωση της πλατφόρμας σου, οπότε στο χέρι θα σου μείνουν κάπως λιγότερα.", f"Σου κόστισαν {eur(cost)}, άρα πριν από τη χρέωση: {signed(gross - cost)}."]
    else:
        net = sum((n for n in nets if n is not None), Decimal(0))
        lines = [f"Περίπου {eur(net)} στο χέρι: αξίζουν {eur(gross)} {now_} και {eur(gross - net)} φεύγουν σε χρέωση και διαφορά τιμής, αν πουλήσεις αμέσως (εντολή market).", f"Σου κόστισαν {eur(cost)}, άρα θα έκλεινες με {signed(net - cost)}."]
    if len(known) < len(held):
        lines.append(f"Δεν μέτρησα {', '.join(h['symbol'] for h in held if h['value_eur'] is None)}: δεν έχω τιμή.")
    by_limit = sum((Decimal(h["unrealized_eur"]) for h in known), Decimal(0)) if all(h["unrealized_eur"] is not None for h in known) else None
    if by_limit is not None and None not in nets and by_limit - (net - cost) >= Decimal("0.01"):
        lines.append(f"Με εντολή limit, αν εκτελεστεί σε αυτή την τιμή: {signed(by_limit)}.")
    lines += _aged(known)
    lines.append("Κάθε πώληση με κέρδος γράφεται στην ετήσια κατάσταση για τον λογιστή. Την απόφαση την παίρνεις εσύ.")
    return Section("\n".join(lines), [FOLIO, GUARD], ["Πρέπει να πουλήσω;", "Πόσα έχω χάσει συνολικά;"], MINE, True)


def _stretch(t: list[nlu.Token]) -> tuple[str, datetime | None, datetime | None]:
    """(how to say it, from, until) of the days that a question about the owner's own movements names, by the
    clock of Athens. Nothing named: everything."""
    now = utcnow().astimezone(ATHENS)
    until = None
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if span := sk._span(t, midnight):  # noqa: SLF001 - yesterday, the previous month, a month by name
        label, since, until = span
    elif nlu.says(t, "περσι|περυσι|περσινη|περσινο|περσινοσ"):
        until = midnight.replace(month=1, day=1)
        since, label = until.replace(year=until.year - 1), "Πέρυσι"
    elif nlu.says(t, "σημερα"):
        since, label = midnight, "Σήμερα"
    elif nlu.says(t, "φετοσ|φετινη|χρονια|χρονο|ετοσ"):
        since, label = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0), "Φέτος"
    elif nlu.says(t, "μηνα|μηνασ"):
        since, label = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0), "Αυτόν τον μήνα"
    elif nlu.says(t, "εβδομαδα|βδομαδα"):
        since, label = now - timedelta(days=7), "Τις τελευταίες 7 ημέρες"
    else:
        since, label = None, "Συνολικά"
    return label, since, until


def how_many(ctx: Ctx) -> Section:
    """«πόσες αγορές έκανα φέτος;»"""
    label, since, until = _stretch(list(ctx.plan.tokens))
    rows = [x for x in port.transactions(ctx.db, ctx.user) if x.kind in ("buy", "sell") and (since is None or x.executed_at >= since) and (until is None or x.executed_at < until)]
    if not rows:
        return Section(f"{label} δεν έχεις γραμμένη καμία κίνηση.", [FOLIO], ["Πώς προσθέτω αγορά;"], MINE, True)
    buys = sum(x.kind == "buy" for x in rows)
    coins = sorted({x.symbol for x in rows})
    text = f"{label}: {count(buys, 'αγορά', 'αγορές')} και {count(len(rows) - buys, 'πώληση', 'πωλήσεις')}, σε {count(len(coins), 'νόμισμα', 'νομίσματα')} ({', '.join(coins[:8])}{' κ.ά.' if len(coins) > 8 else ''})."
    return Section(text + "\nΚάθε κίνηση έχει χρέωση: οι λίγες και σκεμμένες κοστίζουν λιγότερο από τις πολλές.", [FOLIO, ("Ημερολόγιο", "/journal")], ["Πόσα πλήρωσα σε χρεώσεις μέχρι τώρα;", "Ποια ήταν η χειρότερη αγορά μου;"], MINE, True)


def _put_during(ctx: Ctx, label: str, since: datetime, until: datetime | None) -> Section:
    """«πόσα έβαλα χθες;»: new money only, a coin changed for another is not."""
    txs = [x for x in port.transactions(ctx.db, ctx.user) if until is None or x.executed_at < until]
    if not txs:
        return _empty(ctx) if until is None else Section(f"{label} δεν έβαλες χρήματα σε κρυπτονομίσματα.", [FOLIO], ["Πόσα λεφτά έχω βάλει συνολικά;"], MINE, True)
    rows = [x for x in txs if x.executed_at >= since]
    now, before = port.replay(txs), port.replay([x for x in txs if x.executed_at < since])
    put, back = now.invested - before.invested, now.received - before.received
    buys = [x for x in rows if x.kind == "buy"]
    if put <= 0:
        lines = [f"{label} δεν έβαλες νέα χρήματα σε κρυπτονομίσματα." + (" Άλλαξες ένα νόμισμα με άλλο, και αυτό δεν μετράει σαν νέα χρήματα." if buys else "")]
    else:
        coins = sorted({x.symbol for x in buys})
        lines = [f"{label} έβαλες {eur(put)}, σε {count(len(buys), 'αγορά', 'αγορές')} ({', '.join(coins[:8])}{' κ.ά.' if len(coins) > 8 else ''}), μαζί με τις χρεώσεις."]
    if back > 0:
        lines.append(f"Από πωλήσεις πήρες πίσω {eur(back)}.")
    return Section("\n".join(lines), [FOLIO, ("Κέρδη / Ζημιές", "/pnl")], ["Πόσα λεφτά έχω βάλει συνολικά;", "Πόσα μπορώ να βάλω;"], MINE, True)


def _put_one(ctx: Ctx) -> Section:
    sym = ctx.plan.coins[0] if ctx.plan.coins else ctx.plan.unknown[0].upper()
    rows = [x for x in port.transactions(ctx.db, ctx.user) if x.symbol == sym and x.kind == "buy"]
    if not rows:
        return Section(f"Δεν έχεις γραμμένη αγορά {sym}.", [FOLIO], ["Ποια νομίσματα έχω;"], MINE, True)
    label, since, until = _stretch(list(ctx.plan.tokens))
    if since is not None and not nlu.says(ctx.plan.tokens, "μεχρι|ωσ σημερα|τωρα"):
        then = [x for x in rows if x.executed_at >= since and (until is None or x.executed_at < until)]
        if not then:
            return Section(f"{label} δεν αγόρασες {sym}. Η τελευταία σου αγορά ήταν στις {rows[-1].executed_at.astimezone(ATHENS):%d/%m/%Y}.", [FOLIO], [f"Πόσα έβαλα στο {sym} συνολικά;"], MINE, True)
        paid = sum((x.quantity * x.price_eur + x.fee_eur for x in then), Decimal(0))
        return Section(f"{label} έβαλες {eur(paid)} σε {sym}, σε {count(len(then), 'αγορά', 'αγορές')}, μαζί με τις χρεώσεις.", [FOLIO], [f"Πόσα έβαλα στο {sym} συνολικά;"], MINE, True)
    paid = sum((x.quantity * x.price_eur + x.fee_eur for x in rows), Decimal(0))
    lines = [f"Έχεις βάλει {eur(paid)} σε {sym}, σε {count(len(rows), 'αγορά', 'αγορές')}, μαζί με τις χρεώσεις."]
    h = next((h for h in _summary(ctx)["holdings"] if h["symbol"] == sym), None)
    if h and h["value_eur"] is not None:
        lines.append(f"Όσα έχεις ακόμα κόστισαν {eur(h['cost_eur'])} και αξίζουν {eur(h['value_eur'])}" + (f": {signed(h['unrealized_eur'])}." if h["unrealized_eur"] is not None else ". " + _missing([h])))
        lines += _aged([h])
    elif h is None:
        lines.append("Δεν σου έχει μείνει τίποτα από αυτό.")
    return Section("\n".join(lines), [FOLIO], [f"Πόσο πρέπει να ανέβει το {sym} για να έρθω στα ίσα;"], MINE, True)


def put_in(ctx: Ctx) -> Section:
    if ctx.plan.coins or ctx.plan.unknown:
        return _put_one(ctx)
    label, since, until = _stretch(list(ctx.plan.tokens))
    if since is not None and not nlu.says(ctx.plan.tokens, "μεχρι|ωσ σημερα|τωρα"):
        return _put_during(ctx, label, since, until)
    s = _summary(ctx)
    t = s["totals"]
    if not s["holdings"] and not s["realized_events"]:
        return _empty(ctx)
    lines = [f"Έχεις βάλει συνολικά {eur(t['invested_eur'])} σε κρυπτονομίσματα."]
    if float(t["received_eur"] or 0) > 0:
        lines.append(f"Από πωλήσεις έχεις πάρει πίσω {eur(t['received_eur'])}.")
    if t["value_eur"] is not None:
        lines.append(f"Όσα έχεις τώρα αξίζουν {eur(t['value_eur'])}, με κόστος {eur(t['cost_eur'])}" + (f": {signed(t['unrealized_eur'])}." if t["unrealized_eur"] is not None else "."))
        lines += _aged(s["holdings"])
    if float(t["realized_eur"] or 0):
        lines.append(f"Από όσα πούλησες έχει κλειδώσει {signed(t['realized_eur'])}.")
    fund = Decimal(s["month"]["fund_used_eur"] or 0)
    lines.append(f"Αυτόν τον μήνα έβαλες {eur(Decimal(s['month']['invested_eur'] or 0) + fund)}" + (f", από τα οποία {eur(fund)} από το Ταμείο Ευκαιριών." if fund else "."))
    return Section("\n".join(lines), [FOLIO, ("Κέρδη / Ζημιές", "/pnl")], ["Πόσα πλήρωσα σε χρεώσεις μέχρι τώρα;", "Πόσα μπορώ να βάλω;"], MINE, True)


def keep(ctx: Ctx) -> Section:
    """«να το πουλήσω;», «έσπασε το stop, τι κάνω;»: the stop and today's result of what was bought. Never an order."""
    v = guard.view(ctx.db, ctx.user)
    asked = ctx.plan.coins
    mine = [c for c in v["coins"] if not asked or c["symbol"] in asked]
    if not mine:
        if asked:
            return sk.levels(ctx)  # not bought: only the levels of the analysis
        return _empty(ctx)
    held = {h["symbol"]: h for h in _summary(ctx)["holdings"]}
    broken = [c for c in mine if c["state"] == "broken"]
    out = ctx.trend.get("state") == "below"  # the rule leaves every position then, whatever the stop says
    lines = ["Δεν θα σου πω «πούλα» ή «κράτα»: η απόφαση είναι δική σου. Αυτά λένε οι κανόνες που βάλαμε πριν αγοράσεις:"]
    for c in mine[:8]:
        h = held.get(c["symbol"]) or {}
        now_ = f" {'Με την τελευταία τιμή που έχω' if h.get('price_stale') else 'Αν πουλούσες τώρα'}: {signed(h['unrealized_eur'])} ({pct(h['unrealized_pct'])})." if h.get("unrealized_eur") is not None else ""
        if c["state"] == "stable":
            lines.append(f"• {c['symbol']}: σταθερό νόμισμα, δεν χρειάζεται stop.")
        elif c["stop_eur"] is None:
            lines.append(f"• {c['symbol']}: {'το stop ελέγχεται τώρα, ρώτα με ξανά σε ένα λεπτό' if v['waiting'] else 'δεν έχω ακόμα stop για αυτό'}.{now_}")
        elif c["state"] == "broken":
            when_ = f" στις {c['broken_at'].astimezone(ATHENS):%d/%m}" if c["broken_at"] else ""
            lines.append(f"• {c['symbol']}: το stop ήταν {rate(c['stop_eur'])} και έσπασε{when_}. Ο κανόνας λέει έξοδος.{now_}")
        else:
            at = f" Αν χτυπηθεί, το αποτέλεσμα είναι {pct(c['result_at_stop_pct'])}." if c["result_at_stop_pct"] is not None else ""
            lines.append(f"• {c['symbol']}: το stop στέκει στα {rate(c['stop_eur'])}, {plain_pct(c['room_pct']) + ' κάτω από την τιμή' if c['room_pct'] is not None else 'χωρίς πρόσφατη τιμή για σύγκριση'}.{'' if out else ' Ο κανόνας λέει κράτα ως εκεί.'}{at}{now_}")
    if nlu.says(ctx.plan.tokens, "φοβαμαι|χανω"):
        lines.append("Σταμάτα πρώτα να προσθέτεις χρήματα μέχρι να αποφασίσεις για αυτά που έχεις.")
    if out:
        lines.append("Η μεγάλη τάση είναι πτωτική: το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών. Τότε ο κανόνας βγαίνει από όλα, ακόμα και αν στέκει το stop.")
    lines += _aged([held[c["symbol"]] for c in mine[:8] if c["symbol"] in held])
    if broken:
        lines.append("Μην αγοράσεις κι άλλο για να «ρίξεις τον μέσο όρο»: μεγαλώνει τη ζημιά αν συνεχίσει. Αν κρατήσεις, γράψε στο ημερολόγιο γιατί και σε ποια τιμή θα αλλάξεις γνώμη.")
    if nlu.says(ctx.plan.tokens, "μισα|μισο|μισεσ|μεροσ|λιγα|καποια"):
        lines.append("Το να πουλήσεις ένα μέρος μειώνει τη ζημιά αν πέσει κι άλλο, και αφήνει το υπόλοιπο ανοιχτό. Δεν αλλάζει το τι λέει ο κανόνας.")
    ask = [f"Πόσο πρέπει να ανέβει το {mine[0]['symbol']} για να έρθω στα ίσα;", "Τι παθαίνω αν πέσει το Bitcoin 20%;"]
    return Section("\n".join(lines), [GUARD, FOLIO, ("Ημερολόγιο", "/journal")], ask, [*MINE, "Binance"], True)


def practice(ctx: Ctx) -> Section:
    """How long the two months with virtual money still take, and what else stands before real money."""
    done = next(g for g in goals_svc.goals(ctx.db, ctx.user, utcnow(), []) if g["key"] == "practice")
    lines = [f"Εξάσκηση με εικονικά χρήματα: {done['pct']}%. {done['text']}"]
    lim = sk.limits_facts(ctx.db, ctx.user)
    if lim is None:
        lines.append("Για αληθινά χρήματα χρειάζεται και εγκεκριμένο οικονομικό προφίλ: από εκεί βγαίνουν τα όριά σου.")
    elif stop := sk.sizing.phase_blocker(sk.sizing.build_context(ctx.db, ctx.user).summary):
        lines.append(f"Εκτός από τις ημέρες, το προφίλ σου σταματάει τώρα τα αληθινά χρήματα: {sk.sizing.BLOCKER_EL[stop]}")
    lines.append("Οι ημέρες μόνες τους δεν φτάνουν: κοίτα και αν ο λογαριασμός πήγε καλύτερα από μια απλή μηνιαία αγορά.")
    return Section("\n".join(lines), [("Paper Trading", "/paper"), ("Οικονομικό Προφίλ", "/finance")], ["Πώς πάει το paper trading;", "Νικάμε τη σταθερή μηνιαία αγορά BTC/ETH;"], MINE, True)


def pilot(ctx: Ctx) -> Section:
    """What the pilot of the virtual account does. The assistant cannot switch it."""
    page = ("Paper Trading", "/paper")
    acc = paper.active_account(ctx.db, ctx.user)
    does = "Αγοράζει με εικονικά χρήματα κάθε νέο σήμα της έρευνας, βάζει μόνος του stop και πουλάει όταν το λέει ο κανόνας. Αληθινά χρήματα δεν αγγίζει ποτέ."
    if acc is None:
        return Section(f"Ο αυτόματος πιλότος θέλει πρώτα εικονικό λογαριασμό. {does}", [page], ["Πώς δουλεύει ο κανόνας;"], MINE, True)
    s = autopaper.state(acc)
    trades = [t for t in paper.trades(ctx.db, acc) if t.reason == "auto"]
    lines = [f"Ο αυτόματος πιλότος είναι {'ανοιχτός' if s['on'] else 'κλειστός'}."]
    if not s["on"]:
        lines += [does, "Δεν τον ανοίγω εγώ: πάτα τον διακόπτη στο Paper Trading."]
    if trades:
        view = paper.summary(ctx.db, ctx.user, None, record_snapshot=False) or {}
        syms = {t.symbol for t in trades}
        opened = [p for p in view.get("positions", []) if p["symbol"] in syms]
        lines.append(f"Μέχρι τώρα έκανε {count(len(trades), 'αγορά', 'αγορές')}, η τελευταία {trades[-1].symbol} {when(trades[-1].executed_at)}.")
        if opened:
            lines.append("Ανοιχτά τώρα: " + ", ".join(f"{p['symbol']} {pct(p.get('unrealized_pct'))}" for p in opened) + ".")
        lines.append(f"Όλος ο εικονικός λογαριασμός: {pct(view.get('return_pct'))}.")
    elif s["on"]:
        lines.append("Δεν έχει αγοράσει τίποτα ακόμα." + (" Όσο το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών δεν βγαίνουν σήματα, άρα περιμένει. Αυτό είναι μέρος του κανόνα, όχι βλάβη." if ctx.trend.get("state") == "below" else " Περιμένει το επόμενο σήμα."))
        lines.append(f"Ρισκάρει έως {plain_pct(s['risk_pct'], 1)} του λογαριασμού σε κάθε αγορά και κρατάει έως {s['most_open']} θέσεις.")
    last = s.get("last") or {}
    if s["on"] and isinstance(last, dict) and last.get("why"):
        lines.append(f"Στην τελευταία σάρωση: {last['why']}.")
    return Section("\n".join(lines), [page, ("Κορυφαίες Ευκαιρίες", "/opportunities")], ["Πώς πάει το paper trading;", "Πότε θα ξαναβγούν σήματα;"], MINE, True)


def versus(ctx: Ctx) -> Section:
    """What was bought, against the same euros on the same days in Bitcoin only."""
    c = benchmark.portfolio_comparison(ctx.db, ctx.user, paper.BinancePrices(ctx.live.binance), btc_pct=100)
    links = [("Κέρδη / Ζημιές", "/pnl"), FOLIO]
    if c is None:
        return _empty(ctx)
    if not c["known"]:
        return Section(f"Δεν μπορώ να κάνω τη σύγκριση. {c['reason']}", links, [], MINE, True)
    mine, simple = c["mine"], c["simple"]
    gap = float(mine["value_eur"]) - float(simple["value_eur"])
    lines = [
        f"Με τα ίδια ευρώ, τις ίδιες μέρες ({count(c['days'], 'ημέρα', 'ημέρες')}):",
        f"• Οι αγορές σου: {eur(mine['value_eur'])} ({pct(mine['return_pct'])})",
        f"• Μόνο Bitcoin: {eur(simple['value_eur'])} ({pct(simple['return_pct'])})",
        f"Οι επιλογές σου είναι {'μπροστά' if gap > 0 else 'πίσω'} κατά {eur(abs(round(gap, 2)))}, με τις χρεώσεις μέσα." if abs(gap) >= 0.01 else "Είναι στα ίδια.",
    ]
    if c["days"] < 90:
        lines.append("Με λιγότερες από 90 ημέρες η διαφορά είναι κυρίως τύχη.")
    return Section("\n".join(lines), links, ["Νικάμε τη σταθερή μηνιαία αγορά BTC/ETH;", "Ποιο νόμισμά μου πάει χειρότερα;"], [*MINE, "Binance (ημερήσιες τιμές)"], True)


def last(ctx: Ctx) -> Section:
    """The owner's latest trades, newest first."""
    rows = [x for x in port.transactions(ctx.db, ctx.user) if x.kind in ("buy", "sell")]
    t = ctx.plan.tokens
    only = "buy" if nlu.says(t, "αγορα|αγορεσ") else "sell" if nlu.says(t, "πωληση|πωλησεισ") else None
    rows = [x for x in rows if only is None or x.kind == only][::-1]
    if not rows:
        return _empty(ctx) if only != "sell" else Section("Δεν έχεις γραμμένη καμία πώληση.", [FOLIO], [], MINE, True)
    n = 1 if nlu.says(t, "τελευταια|τελευταιο αγορα|πωληση|κινηση|συναλλαγη", "ποια ηταν") else 6
    lines = [f"• {x.executed_at.astimezone(ATHENS):%d/%m/%Y %H:%M}: {'αγορά' if x.kind == 'buy' else 'πώληση'} {x.symbol}, {eur(x.quantity * x.price_eur)} στα {rate(float(x.price_eur))}" for x in rows[:n]]
    head = "Η τελευταία σου κίνηση:" if n == 1 and only is None else f"Η τελευταία σου {'αγορά' if only == 'buy' else 'πώληση'}:" if n == 1 else f"Οι τελευταίες {len(lines)} από {len(rows)}:"
    return Section("\n".join([head, *lines]), [FOLIO, ("Ημερολόγιο", "/journal")], ["Ποια ήταν η χειρότερη αγορά μου;", "Πόσα πλήρωσα σε χρεώσεις μέχρι τώρα;"], MINE, True)


def day(ctx: Ctx) -> Section:
    """What the last 24 hours did to the owner's money: the same figure as in the digest, so the two never disagree."""
    page = digest.build(ctx.db, ctx.user)
    d = page["day"]
    if d is None:
        return _empty(ctx)
    links = [("Ημερήσια Σύνοψη", "/overview"), ("Κέρδη / Ζημιές", "/pnl")]
    ask = ["Πώς πάει το χαρτοφυλάκιό μου;", "Τι άλλαξε από χθες;"]
    gone = f"{', '.join(d['missing'])}: λείπει η πρόσφατη τιμή ή η μεταβολή 24ώρου."
    if d["eur"] is None:
        return Section(f"Δεν ξέρω τι έγινε στις τελευταίες 24 ώρες. {gone} Θα το ξέρω μετά την επόμενη σάρωση.", links, ask, MINE, True)
    lines = [f"Στις τελευταίες 24 ώρες τα χρήματά σου άλλαξαν {signed(d['eur'])}" + (f" ({pct(d['pct'])})." if d["pct"] is not None else ".")]
    btc = next((c["change_24h_pct"] for c in (page["market"] or {}).get("coins", []) if c["coingecko_id"] == "bitcoin" and not c["stale"]), None)
    if btc is not None:
        lines.append(f"Το Bitcoin στο ίδιο διάστημα: {pct(btc)}.")
    lines += [f"• {c['symbol']}: {signed(c['eur'])}" for c in d["coins"][:6]]
    if len(d["coins"]) > 6:
        lines.append(f"Και άλλα {len(d['coins']) - 6} με μικρότερη κίνηση." if len(d["coins"]) > 7 else "Και άλλο ένα με μικρότερη κίνηση.")
    if d["missing"]:
        lines.append(f"Δεν μετράει το {gone}" if len(d["missing"]) == 1 else f"Δεν μετράνε τα {gone}")
    if any(c["traded"] for c in d["coins"]):
        lines.append("Όσα έβαλες ή πήρες στο 24ωρο δεν μετράνε σαν κέρδος ή ζημιά.")
    lines.append("Μία μέρα δεν λέει τίποτα για την πορεία: κοίτα το σύνολο.")
    return Section("\n".join(lines), links, ask, [*MINE, "Σάρωση"], True)


COUNTED = {"δυο": 2, "δυ": 2, "τρεισ": 3, "τρια": 3, "τεσσερισ": 4, "τεσσερα": 4, "πεντε": 5, "εξι": 6, "επτα": 7, "εφτα": 7, "οκτω": 8, "οχτω": 8, "εννια": 9, "δεκα": 10, "δεκαπεντε": 15, "εικοσι": 20, "τριαντα": 30}
MANY = (  # words, days in one, how to say it, and how many days the bare plural means
    ("χρονια", 365, "Τα τελευταία {} χρόνια", None),
    ("μηνεσ|μηνων", 30, "Τους τελευταίους {} μήνες", 90),
    ("εβδομαδεσ|βδομαδεσ|εβδομαδων", 7, "Τις τελευταίες {} εβδομάδες", 30),
    ("ημερεσ|μερεσ|ημερων|μερων", 1, "Τις τελευταίες {} ημέρες", 7),
)
BEFORE = "προηγουμενη|προηγουμενο|προηγουμενοσ|περασμενη|περασμενο|περασμενοσ"
RECENT = "τελευταιεσ|τελευταιουσ|τελευταιων|αυτεσ|αυτουσ"


@dataclass(frozen=True)
class Span:
    label: str
    since: datetime | None  # None: from the first purchase
    until: datetime | None = None  # None: now

    @property
    def first(self) -> date | None:
        """The day whose close it starts from."""
        if self.since is None:
            return None
        here = self.since.astimezone(ATHENS)
        return here.date() - timedelta(days=1) if (here.hour, here.minute) == (0, 0) else self.since.astimezone(UTC).date()

    @property
    def last(self) -> date | None:
        return None if self.until is None else self.until.astimezone(ATHENS).date() - timedelta(days=1)


def _course_span(t: list[nlu.Token]) -> Span | None:
    """The stretch of time that a question names, by the clock of Athens. None: it names one that is not
    understood, and then no figure is given at all."""
    says = nlu.says
    now = utcnow().astimezone(ATHENS)
    today_ = now.replace(hour=0, minute=0, second=0, microsecond=0)
    this_year, this_month = today_.replace(month=1, day=1), today_.replace(day=1)
    if says(t, "πρωτη|πρωτεσ|πρωτουσ|πρωτο|μεχρι|εωσ|αναμεσα|μεταξυ") and not says(t, "μεχρι|εωσ σημερα|τωρα", "πρωτη αγορα|φορα|μερα|ημερα"):
        return None
    year = rules.year_of(t)
    if year is None and says(t, "περσι|περυσι|περσινη|περσινο|περσινοσ", f"{BEFORE} χρονο|χρονια|ετοσ"):
        year = now.year - 1
    n = next((i for i, m in enumerate(sk.MONTHS, 1) if says(t, f"{m}|{m}σ|{m[:-1]}υ")), None)
    if n is not None:
        since = today_.replace(year=year or (now.year if n <= now.month else now.year - 1), month=n, day=1)
        if since > now:
            return None
        said = f"{sk.SAID[n - 1]}{'' if since.year == now.year else f' του {since.year}'}"
        if says(t, "απο τον|το|την " + sk.MONTHS[n - 1], "απο " + sk.MONTHS[n - 1]):
            return Span(f"Από τον {said}", since)
        end = (since + timedelta(days=32)).replace(day=1)
        return Span(f"Τον {said}", since, end if end <= now else None)
    if year is not None:
        if year > now.year:
            return None
        since = this_year.replace(year=year)
        return Span(f"Το {year}", since, None if year == now.year else since.replace(year=year + 1))
    if says(t, "αρχη τησ|του|τη εβδομαδασ|βδομαδασ"):
        return Span("Από τη Δευτέρα", today_ - timedelta(days=today_.weekday()))
    if says(t, "αρχη του|τησ χρονου|χρονιασ|ετουσ", "φετοσ|φετινη|φετινο"):
        return Span("Φέτος", this_year)
    if says(t, "αρχη του|τον μηνα"):
        return Span("Αυτόν τον μήνα", this_month)
    if says(t, "τελευταιο|τελευταιοσ|τελευταιου μηνα|μηνασ"):
        return Span("Τις τελευταίες 30 ημέρες", now - timedelta(days=30))
    if says(t, "τελευταιο|τελευταιου|τελευταια χρονο|χρονου|χρονια|ετοσ") and not any(x.number or x.folded in COUNTED for x in t):
        return Span("Τους τελευταίους 12 μήνες", now - timedelta(days=365))
    many = next((x.number for x in t if x.number and x.unit is None and float(x.number).is_integer() and 1 < x.number <= 1500), None)
    many = many or next((COUNTED[x.folded] for x in t if x.folded in COUNTED), None)
    for cues, days, words, bare in MANY:
        if not says(t, cues):
            continue
        if many:
            return Span(words.format(int(many)), now - timedelta(days=int(many) * days))
        return Span(f"Τις τελευταίες {bare} ημέρες", now - timedelta(days=bare)) if bare and says(t, RECENT, "εδω και", "λιγεσ|λιγουσ") else None
    if span := sk._span(t, today_):  # noqa: SLF001 - yesterday, the previous week, the previous month
        return Span(*span)
    if says(t, "σημερα"):
        return Span("Σήμερα", today_)
    if says(t, "απο χθεσ|χτεσ"):
        return Span("Από χθες", today_ - timedelta(days=1))
    if says(t, "χρονια|χρονο|ετοσ"):
        return Span("Φέτος", this_year)
    if says(t, "μηνα|μηνασ"):
        return Span("Αυτόν τον μήνα", this_month)
    if says(t, "εβδομαδα|βδομαδα|εβδομαδασ|βδομαδασ"):
        return Span("Τις τελευταίες 7 ημέρες", now - timedelta(days=7))
    return None if says(t, rules.STRETCH) else Span("Συνολικά", None)


def course(ctx: Ctx) -> Section:
    """What a stretch of time did to the owner's coins: the same figures as the course in the portfolio page."""
    p = portfolio_path.build(ctx.db, ctx.user, paper.BinancePrices(ctx.live.binance))
    links, ask = [FOLIO, ("Κέρδη / Ζημιές", "/pnl")], ["Πώς πήγε το χαρτοφυλάκιό μου σήμερα;", "Νικάμε τη σταθερή μηνιαία αγορά BTC/ETH;"]
    if p is None:
        return _empty(ctx)
    span = _course_span(list(ctx.plan.tokens))
    if span is None:
        return Section("Δεν κατάλαβα με σιγουριά ποιες ημέρες εννοείς, και δεν θέλω να σου πω λάθος ποσό. Ρώτα με έναν μήνα, ένα έτος ή «τις τελευταίες 30 ημέρες». Στο Χαρτοφυλάκιο, στο «Η πορεία σου», διαλέγεις διάστημα με ένα πάτημα.", links, ["Πώς πήγε το χαρτοφυλάκιό μου αυτόν τον μήνα;", "Πόσα έχασα τις τελευταίες 30 ημέρες;", "Πώς πήγαν τα λεφτά μου φέτος;"], MINE, True)
    label, first, last_day, at, until = span.label, span.first, span.last, span.since, span.until
    if last_day is not None and last_day < p.days[0]:
        return Section(f"{label} δεν είχες ακόμα κρυπτονομίσματα: η πρώτη σου γραμμένη αγορά είναι στις {p.days[0]:%d/%m/%Y}.", links, ask, MINE, True)
    d = portfolio_path.between(p, first, last_day)
    if d["days"] < 1 and not d["from_start"]:
        return Section(f"{label}: το διάστημα μόλις άρχισε και δεν έχει περάσει ούτε μία ολόκληρη ημέρα. Για τις τελευταίες 24 ώρες ρώτα «τι έκαναν τα λεφτά μου σήμερα;».", links, ["Τι έκαναν τα λεφτά μου σήμερα;", *ask[1:]], MINE, True)
    if d["from_start"]:
        label = f"{label}, από την πρώτη σου αγορά στις {p.days[0]:%d/%m/%Y}," if first is not None else f"Από την πρώτη σου αγορά, στις {p.days[0]:%d/%m/%Y},"
    if d["eur"] is None:
        gone = f"Λείπουν παλιές τιμές για: {', '.join(d['missing'])}." if d["missing"] else "Κάποια τιμή δεν είναι διαθέσιμη αυτή τη στιγμή."
        lines = [f"{label} δεν μπορώ να υπολογίσω το σύνολο. {gone}"]
    else:
        lines = [f"{label} τα κρυπτονομίσματά σου έφεραν {signed(d['eur'])}" + (f" ({pct(d['pct'])})." if d["pct"] is not None else ".")]
    lines += [f"• {c['symbol']}: {signed(c['eur'])}" for c in d["coins"][:8]]
    if len(d["coins"]) > 8:
        lines.append(f"Και άλλα {len(d['coins']) - 8}, στη σελίδα Χαρτοφυλάκιο." if len(d["coins"]) > 9 else "Και άλλο ένα, στη σελίδα Χαρτοφυλάκιο.")
    if float(d["new_money_eur"]) >= 0.01:
        lines.append(f"Στο ίδιο διάστημα έβαλες {eur(d['new_money_eur'])}: δεν μετράνε σαν κέρδος.")
    sold = [e for e in _summary(ctx)["realized_events"] if (at is None or e["at"] >= at) and (until is None or e["at"] < until)]
    if sold:
        lines.append(f"Κλειδωμένο αποτέλεσμα από πωλήσεις: {signed(str(port.shown(sum((Decimal(e['pnl_eur']) for e in sold), Decimal(0)))))}. Τα υπόλοιπα αλλάζουν μαζί με τις τιμές.")
    lines.append("Οι παλιές ημέρες μετριούνται με την τιμή κλεισίματος, χωρίς τη χρέωση που θα είχε μια πώληση.")
    return Section("\n".join(lines), links, ask, [*MINE, "Binance (ημερήσιες τιμές)"], True)


def _kept_since(txs: list[port.Tx], symbol: str, at: datetime) -> Decimal:
    """How much of what was held at that moment is still here: what was bought later never fell from there."""
    left = kept = Decimal(0)
    for x in sorted((x for x in txs if x.symbol == symbol), key=lambda x: (x.executed_at, x.id)):
        left = max(Decimal(0), left + (x.quantity if x.kind == "buy" else -x.quantity))
        kept = left if x.executed_at <= at else min(kept, left)
    return kept


def why_mine(ctx: Ctx) -> Section:
    """What brought the owner's result: the market as a whole, a few coins, or stops that were passed over."""
    s = _summary(ctx)
    held = [h for h in s["holdings"] if h["unrealized_eur"] is not None]
    if not held:
        return _empty(ctx, _missing(s["holdings"]))
    total = sum(float(h["unrealized_eur"]) for h in held)
    lines = [f"Τώρα είσαι {signed(total)} στα ανοιχτά. Από πού έρχεται:"]
    same_way = [h for h in held if float(h["unrealized_eur"]) * total > 0]
    top = sorted(same_way, key=lambda h: -abs(float(h["unrealized_eur"])))[:3]
    if top:
        lines.append("• Τα περισσότερα από " + ", ".join(f"{h['symbol']} ({signed(h['unrealized_eur'])})" for h in top) + ".")
    c = benchmark.portfolio_comparison(ctx.db, ctx.user, paper.BinancePrices(ctx.live.binance), btc_pct=100)
    if c and c["known"] and c["mine"]["return_pct"] is not None and c["simple"]["return_pct"] is not None:
        mine, only = float(c["mine"]["return_pct"]), float(c["simple"]["return_pct"])
        same = (mine < 0) == (only < 0) and abs(mine - only) <= 0.4 * max(abs(mine), abs(only))
        lines.append(f"• Η αγορά: με τα ίδια ευρώ, τις ίδιες μέρες, μόνο το Bitcoin θα ήταν {pct(only)}, εσύ {pct(mine)}. " + ("Άρα το μεγαλύτερο μέρος είναι η αγορά, όχι οι επιλογές σου." if same else "Άρα εδώ μέτρησαν οι δικές σου επιλογές, όχι μόνο η αγορά."))
    broken = [x for x in guard.view(ctx.db, ctx.user)["coins"] if x["state"] == "broken" and x["stop_eur"] and x["price_eur"] and x["price_eur"] < x["stop_eur"]]
    if broken and total < 0:
        txs = port.transactions(ctx.db, ctx.user)
        lost = sum(float(_kept_since(txs, x["symbol"], x["broken_at"])) * (x["stop_eur"] - x["price_eur"]) for x in broken)
        lines.append(f"• Τα stop: {', '.join(x['symbol'] for x in broken)} έσπασαν και κρατήθηκαν." + (f" Όσα είχες τότε έχουν χάσει από εκεί και κάτω περίπου {eur(lost)}." if lost >= 0.01 else ""))
    lines += [_missing(rest)] if (rest := [h for h in s["holdings"] if h["unrealized_eur"] is None]) else []
    lines += _aged(held)
    return Section("\n".join(lines), [GUARD, ("Κέρδη / Ζημιές", "/pnl")], ["Πού είναι τα stop μου;", "Πρέπει να πουλήσω;"], [*MINE, "Binance (ημερήσιες τιμές)"], True)


OWN_PARTS: dict[str, Callable[[Ctx], Section]] = {
    "best": rank, "worst": rank, "best_buy": bought_well, "worst_buy": bought_well, "even": even, "at": at_price, "mix": mix, "since": since,
    "fees": fees_paid, "put": put_in, "keep": keep, "practice": practice, "pilot": pilot, "versus": versus, "sell_all": sell_all, "count": how_many, "last": last, "day": day, "course": course, "why": why_mine,
}  # fmt: skip


def own(ctx: Ctx) -> Section:
    return OWN_PARTS[ctx.plan.about or "put"](ctx)


# ---------------------------------------------------------------- why a coin is, or is not, a candidate


def verdict(ctx: Ctx) -> Section:
    if ctx.cycle is None:
        return sk._no_cycle()  # noqa: SLF001
    if not ctx.assets:
        return sk._which_coin(ctx, "να σου πω τι λέει ο έλεγχος")  # noqa: SLF001
    out = [_verdict(ctx, a) for a in ctx.assets[:2]]
    a = ctx.assets[0]
    return Section("\n\n".join(out), [asset_link(a), ("Κέντρο Έρευνας", "/research")], [f"Στηρίξεις και stop για το {a.symbol}", "Πότε θα ξαναβγούν σήματα;"], ["Σάρωση"])


def _verdict(ctx: Ctx, a: AssetAssessment) -> str:
    ev, reasons = a.evaluation or {}, [REASON_EL.get(r, r) for r in a.reasons or [] if r != OWN]
    head = f"{a.symbol}, από τη σάρωση {ctx.scan_age}:"
    if a.stage == "candidate":
        lines = [head, "Είναι στα υποψήφια: πέρασε όλους τους ελέγχους."]
    elif a.stage == "filtered":
        lines = [head, "Κόπηκε στα πρώτα φίλτρα, πριν από την ανάλυση."]
    else:
        lines = [head, "Πέρασε τα πρώτα φίλτρα, αλλά δεν είναι υποψήφιο."]
    lines += [f"✗ {r}" for r in reasons]
    vetoes = [scoring.veto_label(x) for x in ev.get("vetoes", [])]
    lines += [f"✗ {x}" for x in vetoes if x not in reasons]
    if a.technical_score is not None:
        ok = a.technical_score >= 65
        lines.append(f"{'✓' if ok else '✗'} Τεχνικό σκορ {a.technical_score}/100 (χρειάζεται 65). Βγαίνει από τάση, ορμή, δομή και ρίσκο στο γράφημα.")
    if a.composite_score is not None:
        parts = [f"{scoring.FACTOR_EL.get(k, k)} {v}" if v is not None else f"{scoring.FACTOR_EL.get(k, k)} άγνωστο" for k, v in (ev.get("factors") or {}).items()]
        lines.append(f"{'✓' if a.composite_score >= scoring.POTENTIAL_MIN else '✗'} Σκορ πολλών παραγόντων {a.composite_score}/100 (χρειάζεται {scoring.POTENTIAL_MIN})" + (f": {' · '.join(parts)}." if parts else "."))
    why = scoring.STATUS_REASON_EL.get(ev.get("status_reason") or "")
    if a.stage != "candidate" and why and not vetoes:
        held = entries.TREND & set(a.reasons or [])
        lines.append(f"Χωρίς το Bitcoin: {why}" if held else f"Κατάσταση «{STATUS_EL.get(a.status or '', a.status or '—')}»: {why}")
    trend = ctx.trend.get("state")
    if trend in ("below", "unknown") and not any("μέσο όρο των 200 ημερών" in x and "Bitcoin" in x for x in lines):
        lines.append("✗ Το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών: όσο ισχύει αυτό, δεν βγαίνει σήμα για κανένα νόμισμα." if trend == "below" else "✗ Η τάση του Bitcoin είναι άγνωστη: χωρίς αυτήν δεν βγαίνει σήμα.")
    if a.venue_available is None:
        lines.append("? Δεν ξέρω αν το έχει η πλατφόρμα σου.")
    return "\n".join(lines)


def week_signals(ctx: Ctx, days: int) -> Section:
    """The signals published in the last days, from the ledger that nobody can edit."""
    name = {7: "την εβδομάδα που πέρασε", 30: "τον μήνα που πέρασε", 2: "από χθες"}[days]
    midnight = utcnow().astimezone(ATHENS).replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight - timedelta(days=1) if days == 2 else utcnow() - timedelta(days=days)
    every = list(ctx.db.scalars(select(SignalLedgerEntry)))
    first = outcomes.episode_ids(every)
    rows = sorted((s for s in every if s.id in first and s.created_at >= start), key=lambda s: s.created_at, reverse=True)
    links = [("Πίνακας Αλήθειας", "/truth"), ("Κορυφαίες Ευκαιρίες", "/opportunities")]
    if not rows:
        last = max((s.created_at for s in every), default=None)
        text = f"Δεν βγήκε κανένα σήμα {name}." + (f" Το τελευταίο ήταν στις {last.astimezone(ATHENS):%d/%m/%Y}." if last else " Δεν έχει βγει ακόμα κανένα από τότε που την έχεις.")
        if ctx.trend.get("state") == "below":
            text += " Το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών και ο κανόνας λέει να περιμένουμε."
        return Section(text, links, ["Πότε θα ξαναβγούν σήματα;", "Πόσο ακριβή είναι τα σήματα;"], ["Μητρώο σημάτων"])
    results = {r["id"]: r for r in truth.view(ctx.db)["rows"]}
    lines = [f"Σήματα {name}: {len(rows)}."]
    for s in rows[:8]:
        r = results.get(s.id) or {}
        now_ = f", τώρα {pct(r['return_pct'])}" if r.get("state") == "open" and r.get("return_pct") is not None else f", έκλεισε με {pct(r['return_pct'])}" if r.get("state") == "closed" else ""
        lines.append(f"• {s.symbol}, {s.created_at.astimezone(ATHENS):%d/%m}, στα {rate(s.price_eur_at_publication)}, σκορ {s.technical_score}{now_}")
    if len(rows) > 8:
        lines.append(f"…και άλλα {len(rows) - 8}.")
    lines.append(sk.NO_ADVICE)
    return Section("\n".join(lines), links, [f"Πες μου για το {rows[0].symbol}", "Πόσα σήματα έχασαν;"], ["Μητρώο σημάτων"])


def monthly(ctx: Ctx) -> Section:
    """«αν βάζω 100€ τον μήνα;»: what it would have done until today, never what it will do."""
    a = ctx.assets[0] if ctx.assets else ctx.asset("BTC")
    links = [("Πλατφόρμες Αγοράς", "/venues"), ("Όρια", "/risk")]
    if ctx.plan.unknown or (ctx.plan.coins and not ctx.assets):
        return Section(f"Δεν βρήκα το {(ctx.plan.unknown or ctx.plan.coins)[0]} στη σάρωση, οπότε δεν έχω τις τιμές του για να το μετρήσω.", links, ["Αν βάζω 50€ τον μήνα στο BTC;"])
    span: tuple[int, int] | None = None  # which word is the length of time, and how many months it is
    tk = ctx.plan.tokens
    for i, t in enumerate(tk[:-1]):
        if t.number and t.unit is None and float(t.number).is_integer() and nlu.has(tk[i + 1 : i + 2], "χρον*|ετη|year*|μηνεσ|months"):
            span = i, int(t.number) * (1 if nlu.has(tk[i + 1 : i + 2], "μηνεσ|months") else 12)
    plain = next((t.number for i, t in enumerate(tk) if t.number and t.unit is None and (span is None or i != span[0])), None)
    amount = Decimal(str(ctx.plan.amount_eur or plain or 100))
    asked = span[1] if span else 12 if nlu.says(tk, "για|εναν|σε|ενα χρονο") else 24
    months = max(1, min(asked, 60))
    if a is None or not a.candle_pair:
        return Section("Δεν έχω ιστορικό τιμών για αυτό το νόμισμα, οπότε δεν μπορώ να το μετρήσω.", links)
    now = utcnow()
    first = (now - timedelta(days=round(months * 365 / 12))).date()
    prices = benchmark.Prices(paper.BinancePrices(ctx.live.binance), first, now)
    venue = port.active_venue(ctx.db)
    units = spent = Decimal(0)
    dates = benchmark.monthly_dates(first, now.date())
    for day in dates:
        p = prices.eur(a.candle_pair, day)
        fee = port.venue_svc.side_fee(venue, amount, "limit" if venue.supports_limit_orders else "market") if venue else None
        if p is None or fee is None:
            why = "Δεν υπάρχει ιστορικό τιμής για όλο αυτό το διάστημα." if p is None else "Δεν ξέρω τις χρεώσεις της πλατφόρμας σου."
            return Section(f"Δεν μπορώ να το υπολογίσω. {why}", links)
        units += (amount - min(fee, amount)) / p
        spent += amount
    worth = guard.net_of(units, float(prices.eur(a.candle_pair, now.date()) or 0), venue)
    if worth is None or worth <= 0:
        return Section("Δεν έχω τωρινή τιμή για να το κλείσω. Δοκίμασε σε λίγο.", links)
    many = "έναν χρόνο" if months == 12 else f"{months // 12} χρόνια" if months % 12 == 0 else count(months, "μήνα", "μήνες")
    lines = [
        "Το μέλλον δεν το ξέρω. Μπορώ να σου πω τι θα είχε γίνει ως σήμερα:",
        f"{eur(amount)} τον μήνα στο {a.symbol} επί {many}: {count(len(dates), 'αγορά', 'αγορές')}, σύνολο {eur(spent)}.",
        f"Σήμερα θα άξιζαν {eur(worth)}, δηλαδή {signed(worth - spent)} ({pct(float((worth - spent) / spent * 100))}), με τις χρεώσεις μέσα.",
        "Με σταθερό ποσό δεν ψάχνεις τη στιγμή, αλλά δεν γλιτώνεις και τη μεγάλη πτώση. Τα επόμενα χρόνια μπορεί να βγουν πολύ διαφορετικά.",
    ]
    if asked > months:
        lines.insert(1, "Μετράω έως 5 χρόνια πίσω.")
    return Section("\n".join(lines), [asset_link(a), *links], ["Τι είναι το DCA;", "Πόσα μπορώ να βάλω;"], ["Binance (ημερήσιες τιμές)", "Χρεώσεις πλατφόρμας"])


def group(ctx: Ctx, key: str) -> Section:
    """The scanned coins of one group. Which coin belongs where is asked from CoinGecko now."""
    name = next(n for k, n, _ in rules.GROUPS if k == key)
    if ctx.cycle is None:
        return sk._no_cycle()  # noqa: SLF001
    links = [("Οικοσυστήματα", "/ecosystems"), ("Κέντρο Έρευνας", "/research")]
    try:
        ids = {r.coingecko_id for r in ctx.live.coingecko.markets(sector=key)[0]}
    except ProviderError:
        return Section(f"Το CoinGecko δεν απαντάει τώρα, οπότε δεν ξέρω ποια νομίσματα ανήκουν στην ομάδα «{name}». Δοκίμασε σε λίγο.", links, ["Ποιοι κλάδοι ανεβαίνουν;"])
    rows = [a for a in ctx.rows if a.coingecko_id in ids and a.stage != "filtered"]
    if not rows:
        return Section(f"Κανένα νόμισμα της ομάδας «{name}» δεν πέρασε τα φίλτρα στην τελευταία σάρωση.", links, ["Ποια έχουν το καλύτερο σκορ;"], ["Σάρωση", "CoinGecko"])
    moving = nlu.has(ctx.plan.tokens, "ανεβ*|ανοδ*|πεφτ*|επεσ*")
    down = nlu.has(ctx.plan.tokens, "πεφτ*|επεσ*")
    rows.sort(key=(lambda a: (a.change_7d_pct or 0) * (1 if down else -1)) if moving else (lambda a: (-(a.technical_score if a.technical_score is not None else -1), a.rank or 10**6)))
    lines = [f"Ομάδα «{name}», {'με την κίνηση των 7 ημερών' if moving else 'με το τεχνικό σκορ'} (σάρωση {ctx.scan_age}):"]
    for i, a in enumerate(rows[:8], 1):
        score = f"σκορ {a.technical_score}/100" if a.technical_score is not None else "χωρίς τεχνική ανάλυση"
        lines.append(f"{i}. {a.symbol} ({a.name}): {score}, 7ημ {pct(a.change_7d_pct)}, {STATUS_EL.get(a.status or '', 'δεν αναλύθηκε')}")
    if not any(a.stage == "candidate" for a in rows):
        lines.append("Κανένα δεν είναι υποψήφιο τώρα.")
    lines.append(sk.NO_ADVICE)
    return Section("\n".join(lines), links, [f"Πες μου για το {rows[0].symbol}", "Ποιοι κλάδοι ανεβαίνουν;"], ["Σάρωση", "CoinGecko (κατηγορίες)"])


# ---------------------------------------------------------------- plain questions


def income(ctx: Ctx) -> Section:
    want = ctx.plan.amount_eur or ctx.plan.number
    lines = ["Σταθερό εισόδημα από κρυπτονομίσματα δεν υπάρχει, και όποιος το υπόσχεται πουλάει κάτι. Κάποιοι μήνες βγαίνουν θετικοί και κάποιοι χάνουν."]
    if want and want >= 5:
        lines.append(f"Για μια ιδέα από αριθμούς, {eur(want)} τον μήνα σημαίνει:")
        lines += [f"• με μέσο +{p}% τον μήνα: {eur(round(want / p * 100, 2))} μέσα συνέχεια" for p in (1, 3)]
        lines.append("Και το +1% κάθε μήνα είναι πολύ: ο κανόνας μας, σε παλιές τιμές, έβγαλε +252,9% σε έξι χρόνια (2018–2023) και μετά −0,8% σε σχεδόν τρία (2024–2026).")
    else:
        lines.append("Ο κανόνας μας, σε παλιές τιμές, έβγαλε +252,9% σε έξι χρόνια (2018–2023) και μετά −0,8% σε σχεδόν τρία (2024–2026).")
    lines.append("Αυτό που ελέγχεις: πόσα βάζεις, πόσα χάνεις όταν κάνεις λάθος, και να μη χρειάζεσαι αυτά τα χρήματα. Μη βασίσεις έξοδα του μήνα σε αυτά.")
    return Section("\n".join(lines), [("Διαχείριση Ρίσκου", "/risk"), ("Paper Trading", "/paper")], ["Πόσα μπορώ να βάλω;", "Πώς δουλεύει ο κανόνας;"], ["Μελέτη του κανόνα (με χρεώσεις)"])


def amount(ctx: Ctx) -> Section:
    amt = Decimal(str(ctx.plan.amount_eur or 50))
    lines = []
    venue = port.active_venue(ctx.db)
    cost = port.venue_svc.estimate_round_trip(venue, amt, "limit") if venue else None
    below = ctx.trend.get("state") == "below"
    n = ctx.cycle.candidates if ctx.cycle else 0
    lines.append(f"Με {eur(amt)}, αυτή τη στιγμή: " + ("τίποτα. Το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών και ο κανόνας λέει να μείνουν σε ευρώ." if below else "δες τα υποψήφια, αλλά πρώτα τα όριά σου." if n else "κράτα τα. Κανένα νόμισμα δεν πέρασε όλους τους ελέγχους." if ctx.cycle else "κράτα τα. Δεν έχει γίνει ακόμα σάρωση, οπότε δεν ξέρω τι αξίζει."))
    if venue and cost and cost.known:
        lines.append(f"Η αγορά και η πώληση στο {venue.name} με εντολή limit θα κόστιζε {eur(cost.round_trip_eur)}" + (" συν το spread." if cost.reason == "spread_not_included" else "."))
    if amt > 100:
        lines.append("Πόσα από αυτά μπορούν να πάνε σε crypto το λένε τα όριά σου, όχι το πόσα έχεις: πρώτα το αποθεματικό, μετά λίγα κάθε μήνα και ποτέ όλα μαζί.")
    else:
        lines.append(("Όταν αλλάξει η τάση, ένα" if below else "Ένα") + " τόσο μικρό ποσό πάει καλύτερα σε ένα νόμισμα παρά σε πολλά: κάθε κίνηση έχει έξοδα, και παρακολουθείς ένα stop.")
    lines.append("Στο μεταξύ δοκίμασε το ίδιο ποσό με εικονικά χρήματα.")
    return Section("\n".join(lines), [("Paper Trading", "/paper"), ("Διαχείριση Ρίσκου", "/risk"), ("Κορυφαίες Ευκαιρίες", "/opportunities")], ["Πόσα μπορώ να βάλω;", "Πότε θα ξαναβγούν σήματα;"], ["Σάρωση", "Χρεώσεις πλατφόρμας"])


def custody(ctx: Ctx) -> Section:
    return Section(
        "Υπάρχουν δύο τρόποι:\n"
        "• Στην πλατφόρμα που τα αγόρασες. Είναι απλό και πουλάς αμέσως όταν χτυπήσει το stop. Τα κλειδιά όμως τα κρατάει η εταιρεία: αν κλειδωθεί ο λογαριασμός ή έχει πρόβλημα η ίδια, περιμένεις.\n"
        "• Σε δικό σου πορτοφόλι, κατά προτίμηση συσκευή (hardware wallet). Τα κλειδιά είναι δικά σου. Αν χάσεις τις 12 ή 24 λέξεις, κανείς δεν τα φέρνει πίσω, και κάθε μεταφορά έχει τέλος δικτύου.\n"
        "Για μικρά ποσά που τα προσέχει ένα stop, η πλατφόρμα είναι συνήθως πιο πρακτική. Για μεγαλύτερα που σκοπεύεις να κρατήσεις χρόνια, το δικό σου πορτοφόλι.\n"
        "Όπου κι αν είναι: 2FA με εφαρμογή κωδικών, άλλος κωδικός για κάθε υπηρεσία, και οι λέξεις του πορτοφολιού μόνο σε χαρτί. Δεν τις ζητάω ποτέ, ούτε εγώ ούτε κανένας σωστός άνθρωπος.",
        [("Πορτοφόλια", "/wallets"), ("Πλατφόρμες Αγοράς", "/venues")], ["Τι είναι το seed phrase;", "Είναι ασφαλής ο λογαριασμός μου;"],
    )  # fmt: skip


def account(ctx: Ctx) -> Section:
    s = account_safety.overview(ctx.db, ctx.user)
    lines = [f"Ο λογαριασμός σου εδώ: {s['done']} από {s['of']} κλειδώματα στη θέση τους."]
    lines += [f"{'✓' if c['ok'] else '⚠'} {c['label']}: {c['text']}" for c in s["checks"]]
    if s["locked_until"]:
        lines.append("⚠ Η είσοδος είναι κλειδωμένη για λίγο, από πολλούς λάθος κωδικούς.")
    lines.append(f"⚠ Αποτυχημένες προσπάθειες σύνδεσης σε 7 ημέρες: {s['failed_7d']}." if s["failed_7d"] else "Καμία αποτυχημένη προσπάθεια σύνδεσης τις τελευταίες 7 ημέρες.")
    lines.append(f"Ανοιχτές συνδέσεις: {s['sessions']}" + (f", {s['other_devices']} από άλλη συσκευή." if s["other_devices"] else ", όλες από αυτόν τον υπολογιστή."))
    lines.append("Τα οικονομικά σου είναι κρυπτογραφημένα στον δίσκο. Και να έμπαινε κάποιος, δεν μπορεί να μεταφέρει χρήματα: η εφαρμογή δεν έχει καμία πρόσβαση στην πλατφόρμα σου.")
    return Section("\n".join(lines), [("Ασφάλεια", "/security")], ["Πώς βάζω 2FA;", "Πού να κρατάω τα κρυπτονομίσματά μου;"], ["Ο λογαριασμός σου (μόνο στις δικές σου συσκευές)"], True)


MICA = {"owner_verified": "Έχεις σημειώσει ότι έλεγξες την άδειά της στην Ευρωπαϊκή Ένωση (MiCA).", "not_authorised": "⚠ Είναι σημειωμένη ως χωρίς άδεια στην Ευρωπαϊκή Ένωση (MiCA)."}


def _asked_venue(ctx: Ctx) -> tuple[Any, bool, str]:
    """(the platform in the question, is it the owner's active one, its name). None: named, but not in the app."""
    active = port.active_venue(ctx.db)
    word = _venue_word(ctx)
    if word is None or (active is not None and active.key.startswith(word)):
        return active, True, active.name if active else ""
    v = next((x for x in port.venue_svc.list_venues(ctx.db) if x.key.startswith(word)), None)
    return v, False, v.name if v else word.capitalize()


def _venue_word(ctx: Ctx) -> str | None:
    """How the key of the platform in the question starts."""
    named = next((w for w in ("revolut", "binance", "kraken", "cryptocom", "coinbase") if nlu.says(ctx.plan.tokens, w)), None)
    if named in ("revolut", "cryptocom"):  # two platforms of one company: «app», or «x» / «exchange», says which
        key = "revolut" if named == "revolut" else "crypto_com"
        if nlu.says(ctx.plan.tokens, "app|εφαρμογη"):
            return f"{key}_app"
        return "revolut_x" if key == "revolut" and nlu.says(ctx.plan.tokens, "x") else key
    return named


def venue(ctx: Ctx) -> Section:
    v, own_, called = _asked_venue(ctx)
    links = [("Πλατφόρμες Αγοράς", "/venues"), ("Ειδήσεις", "/news")]
    name = called or "η πλατφόρμα"
    key = v.key if v else _venue_word(ctx) or ""
    key = "crypto.com" if key.startswith("crypto_com") else key.split("_")[0]
    lines = [f"Δεν βάζω βαθμό ασφάλειας σε εταιρείες: δεν έχω τρόπο να τον αποδείξω. Τι ξέρω για {f'την πλατφόρμα σου ({name})' if own_ else f'{name}, που δεν είναι η ενεργή πλατφόρμα σου'}:" if v or not own_ else "Δεν βάζω βαθμό ασφάλειας σε εταιρείες: δεν έχω τρόπο να τον αποδείξω."]
    if v:
        lines.append("• " + MICA.get(v.mica_status, "Την άδειά της στην Ευρωπαϊκή Ένωση (MiCA) δεν την έχω ελέγξει. Φαίνεται δωρεάν στο δημόσιο μητρώο της ESMA."))
    lines.append("• Όσο τα νομίσματα είναι εκεί, τα κρατάει η εταιρεία. Δεν καλύπτονται από την εγγύηση καταθέσεων, όπως τα χρήματα σε τράπεζα.")
    lines.append("• Η εφαρμογή δεν συνδέεται ποτέ με τον λογαριασμό σου εκεί, άρα από εδώ δεν μπορεί να χαθεί τίποτα.")
    if key:
        news = ctx.db.scalars(select(NewsItem).where(NewsItem.title.ilike(f"%{key}%"), NewsItem.published_at >= utcnow() - timedelta(days=30)).order_by(NewsItem.published_at.desc()).limit(3)).all()
        lines += ["Τι γράφτηκε τον τελευταίο μήνα:", *(sk._news_line(n) for n in news)] if news else ["Δεν βρήκα είδηση για αυτήν τον τελευταίο μήνα, στις πηγές που διαβάζω."]  # noqa: SLF001
    lines.append("Από τη δική σου μεριά: 2FA, είσοδος μόνο από την επίσημη εφαρμογή, και κανένα link από μήνυμα.")
    return Section("\n".join(lines), links, ["Πού να κρατάω τα κρυπτονομίσματά μου;", "Τι χρεώσεις έχει η πλατφόρμα μου;"], ["Πλατφόρμες Αγοράς", "Ειδήσεις RSS"])


def venue_list(ctx: Ctx) -> Section:
    v, own_, called = _asked_venue(ctx)
    links = [("Πλατφόρμες Αγοράς", "/venues")]
    if v is None and not own_:
        return Section(f"Την πλατφόρμα {called} δεν την έχω στην εφαρμογή, οπότε δεν ξέρω ποια νομίσματα έχει.", links, ["Τι χρεώσεις έχει η πλατφόρμα μου;"])
    if v is None:
        return Section("Δεν έχεις διαλέξει ενεργή πλατφόρμα.", links)
    have = listings.get_listed(ctx.db, v.key)
    if have is None:
        return Section(f"Δεν ξέρω ποια νομίσματα έχει: {v.name}. Δεν το δημοσιεύει σε μορφή που διαβάζεται, και δεν θα το μαντέψω.\nΓράψε τη λίστα μία φορά στις Πλατφόρμες Αγοράς (μόνο τα σύμβολα, π.χ. BTC, ETH, SOL). Από εκεί και πέρα αφήνω έξω από τα σήματα ό,τι δεν μπορείς να αγοράσεις.", links, ["Τι χρεώσεις έχει η πλατφόρμα μου;"])
    if ctx.assets:
        a = ctx.assets[0]
        return Section(f"Ναι, το {a.symbol} είναι στη λίστα ({v.name})." if a.symbol.upper() in have else f"Όχι, το {a.symbol} δεν είναι στη λίστα που έχω ({v.name}).", [asset_link(a), *links], [f"Πες μου για το {a.symbol}"], ["Λίστα πλατφόρμας"])
    known = sorted((a for a in ctx.rows if a.symbol.upper() in have), key=lambda a: a.rank or 10**6)
    return Section(f"{v.name}: {count(len(have), 'νόμισμα', 'νομίσματα')} στη λίστα. Τα μεγαλύτερα που σαρώνω: " + ", ".join(a.symbol for a in known[:20]) + ".", links, ["Ποια έχουν το καλύτερο σκορ;"], ["Λίστα πλατφόρμας"])


def _backup(ctx: Ctx) -> Section:
    checks = {c["key"]: c for c in health.report(ctx.db)["checks"]}
    b, d = checks.get("backup"), checks.get("drill")
    lines = [("Ναι. " if b["status"] == "ok" else "⚠ ") + b["detail"]] if b else ["Δεν ξέρω, δεν διαβάστηκε ο φάκελος των backups."]
    if d:
        lines.append(("" if d["status"] == "ok" else "⚠ ") + f"{d['title']}: {d['detail']}")
    every = {"daily": "Γίνεται μόνο του κάθε μέρα. ", "weekly": "Γίνεται μόνο του κάθε εβδομάδα. "}.get(backups.config(ctx.db)["schedule"], "")
    lines.append(every + "Κράτα και το κλειδί ανάκτησης έξω από τον υπολογιστή: χωρίς αυτό δεν ανοίγει αλλού.")
    return Section("\n".join(lines), [("Backups", "/security#backups")], ["Είναι ασφαλής ο λογαριασμός μου;"], ["Έλεγχοι συστήματος"])


def brief(ctx: Ctx) -> Section:
    """«Τι νέα;»: the day in a few lines."""
    page = digest.build(ctx.db, ctx.user)
    must = [t for t in page["folded"] if t["level"] in ("urgent", "important")]
    lines = [page["verdict"]["text"], *([closed] if (closed := digest.closed_el(page)) else []), *page["brief"]]
    d = page["day"]
    if d and d["eur"] is not None:
        lines.append(f"Τα χρήματά σου στις 24 ώρες: {signed(d['eur'])}" + (f" ({pct(d['pct'])})" if d["pct"] is not None else "") + (f", χωρίς {', '.join(d['missing'])}." if d["missing"] else "."))
    if must:
        lines += ["Πρώτα αυτά:", *(f"• {t['title'].rstrip('.')}." for t in must[:4])]
    heads = [n for n in page["news"][:3]]
    if heads:
        lines += ["Στις ειδήσεις:", *(f"• «{n['title']}»" for n in heads)]
    return Section("\n".join(lines), [("Ημερήσια Σύνοψη", "/overview"), ("Ειδήσεις", "/news")], ["Τι να κάνω σήμερα;", "Τι άλλαξε από χθες;"], ["Ημερήσια Σύνοψη (μόνο στις δικές σου συσκευές)"], True)


def _unlist(ctx: Ctx) -> Section:
    a = ctx.assets[0] if ctx.assets else None
    sym = ctx.plan.coins[0]
    links = [("Παρακολούθηση", "/watchlist")]
    if a is None or not any(i["coingecko_id"] == a.coingecko_id for i in watchlist.items(ctx.db, ctx.user)):
        return Section(f"Το {sym} δεν είναι στη λίστα παρακολούθησης.", links, ["Δείξε τη λίστα παρακολούθησης"], [], True)
    return Section(f"Δεν αλλάζω τίποτα μόνος μου. Άνοιξε τη λίστα παρακολούθησης και βγάλε το {sym} από εκεί.", [*links, asset_link(a)], [], [], True)


def _sorry(ctx: Ctx) -> Section:
    return Section("Συγγνώμη που δεν βοήθησα. Πες μου τι ήθελες με άλλα λόγια, ή πάτα παρακάτω για να γράψω καθαρά τι πρέπει να διορθωθεί.", [], ["Τι μπορείς να κάνεις;", "Τι έγινε με τα αιτήματά μου;"], offer="missing")


PLAIN: dict[str, tuple[str, list[tuple[str, str]], list[str]]] = {
    "maker": ("Είμαι κομμάτι του GoldSeeker, μιας εφαρμογής που φτιάχτηκε για προσωπική χρήση και τρέχει μόνο στις δικές σου συσκευές. Τον κώδικά μου τον γράφει το Claude της Anthropic, με τις οδηγίες που παίρνει. Δεν ανήκω σε πλατφόρμα και δεν κερδίζει κανείς αν αγοράσεις.", [], ["Τι μπορείς να κάνεις;"]),
    "ai": ("Πρόγραμμα είμαι, όχι άνθρωπος. Διαβάζω την ερώτησή σου και απαντάω με κανόνες και μετρήσεις πάνω στα δεδομένα της εφαρμογής, χωρίς γλωσσικό μοντέλο. Γι' αυτό δεν εφευρίσκω αριθμούς, αλλά μπορεί να μην καταλάβω κάτι.\nΓια ελεύθερη συζήτηση μπορείς να συνδέσεις ένα μοντέλο από τις Ρυθμίσεις μου: το Ollama είναι δωρεάν, το Claude πληρώνεται και θέλει πρώτα το ΟΚ σου.", [("Ρυθμίσεις μου", "/agent")], ["Πόσο κοστίζεις;", "Τι μπορείς να κάνεις;"]),
    "rename": ("Το όνομά μου αλλάζει από εσένα: στη σελίδα μου πάτα «Ρυθμίσεις» και γράψε το στο πεδίο «Όνομα βοηθού».", [("Σελίδα του βοηθού", "/agent")], []),
    "scam": ("Κατά πάσα πιθανότητα ναι, είναι απάτη. Κανείς δεν χαρίζει κρυπτονομίσματα.\n• Μη στείλεις τίποτα «για να ξεκλειδώσει» το ποσό.\n• Μην πατήσεις το link και μη συνδέσεις πορτοφόλι.\n• Μη δώσεις ποτέ κωδικό, κωδικό 2FA ή τις λέξεις του πορτοφολιού σου, ούτε σε «υποστήριξη».\nΑν έχεις ήδη δώσει κάτι: άλλαξε αμέσως τον κωδικό από την επίσημη εφαρμογή, κλείσε τις ανοιχτές συνδέσεις και μίλα με την πλατφόρμα από τη δική της σελίδα.", [("Ασφάλεια", "/security")], ["Είναι ασφαλής ο λογαριασμός μου;"]),
    "hype": ("Όταν κάτι «θα κάνει x100» και το ακούς σε βίντεο ή από γνωστό, οι πρώτοι έχουν ήδη αγοράσει και χρειάζονται κάποιον να τους το πάρει ακριβότερα.\nΤα μικρά νομίσματα μπορεί να μηδενιστούν ή να μην μπορείς να τα πουλήσεις. Γι' αυτό σαρώνω μόνο τα 250 μεγαλύτερα και κόβω όσα έχουν μικρό όγκο.\nΠες μου το σύμβολό του και σου λέω τι δείχνουν τα δεδομένα.", [("Πριν αγοράσεις", "/check")], ["Τι είναι το rug pull;", "Τι βρήκες σήμερα;"]),
    "bored": ("Το καταλαβαίνω. Όταν δεν βγαίνει σήμα, η αναμονή είναι η κίνηση: στις μεγάλες πτώσεις οι περισσότεροι χάνουν από τις αγορές που έκαναν από ανία.\nΣτο μεταξύ κερδίζεις κάτι χωρίς ρίσκο: δοκίμασε μια ιδέα στο Backtesting, άσε τον αυτόματο πιλότο να κάνει τις εικονικές αγορές, ή δες ποιες αποφάσεις σου βγήκαν σωστές.", [("Backtesting Lab", "/backtesting"), ("Paper Trading", "/paper"), ("Ημερολόγιο", "/journal")], ["Πότε θα ξαναβγούν σήματα;", "Τι κάνει ο αυτόματος πιλότος;"]),
    "scan": ("Τη σάρωση δεν την ξεκινάω εγώ: πάτα «Νέα σάρωση τώρα» στο Κέντρο Έρευνας. Παίρνει λίγα λεπτά. Αλλιώς γίνεται μόνη της κάθε 3 ώρες.", [("Κέντρο Έρευνας", "/research")], ["Πότε είναι η επόμενη σάρωση;"]),
    "silent": ("Δες με τη σειρά:\n1. Στις «Ειδοποιήσεις» αν υπάρχει το μήνυμα στη λίστα. Αν υπάρχει, δεν έφτασε μόνο στη συσκευή.\n2. Αν ήταν ώρες ησυχίας: τότε περιμένει και έρχεται μετά.\n3. Αν είναι ανοιχτό το κανάλι (κινητό, Telegram, email) και τι έχεις διαλέξει να σου στέλνω. Πάτα «Στείλε δοκιμαστικό».\n4. Στο κινητό, αν το σύστημα επιτρέπει ειδοποιήσεις. Στο iPhone χρειάζεται πρώτα το εικονίδιο στην οθόνη Αφετηρίας.\nΜε κλειστό υπολογιστή δεν στέλνω τίποτα.", [("Ειδοποιήσεις", "/notifications")], ["Έχω ειδοποιήσεις;", "Κάτι χάλασε"]),
    "what_is": ("Το GoldSeeker είναι η εφαρμογή που έχεις ανοιχτή: ψάχνει κάθε 3 ώρες 250 κρυπτονομίσματα, κρατάει το χαρτοφυλάκιο και τα έξοδά σου, και σου λέει πότε κάτι δεν αξίζει το ρίσκο.\nΤρέχει στις δικές σου συσκευές και τα οικονομικά σου στοιχεία δεν τα βλέπει κανείς άλλος. Δεν αγοράζει τίποτα μόνο του: αγορά κάνεις μόνο εσύ, στην πλατφόρμα σου.\nΕγώ είμαι ο βοηθός του. Ρώτα με με δικά σου λόγια.", [("Ημερήσια Σύνοψη", "/")], ["Τι μπορείς να κάνεις;", "Από πού να ξεκινήσω;"]),
    "lost_2fa": ("Αν οι 6 αριθμοί δεν γίνονται δεκτοί, φταίει σχεδόν πάντα η ώρα: βάλε αυτόματη ώρα και στο κινητό και στον υπολογιστή και δοκίμασε τον επόμενο κωδικό.\nΑν έχασες το κινητό ή έσβησες την εφαρμογή κωδικών, πρόσθεσε ξανά τον λογαριασμό με το κλειδί που έγραψες σε χαρτί όταν το άνοιξες. Μόνο αυτό σε ξαναβάζει μέσα· δεν υπάρχει άλλος δρόμος, ούτε για μένα.\nΌσο είσαι ακόμα μέσα και δεν έχεις το χαρτί: κλείσε το 2FA με τον κωδικό σου και ένα 6ψήφιο, και άνοιξέ το από την αρχή.", [("Ασφάλεια", "/security")], ["Πώς βάζω 2FA;", "Είναι ασφαλής ο λογαριασμός μου;"]),
    "lost_password": ("Επαναφορά κωδικού δεν υπάρχει, επίτηδες: όποιος έπιανε τον υπολογιστή σου θα έμπαινε με αυτήν. Και εγώ δεν τον ξέρω, φυλάσσεται μόνο το αποτύπωμά του.\nΌσο είσαι ακόμα μέσα, κάνε τώρα δύο πράγματα:\n1. Κατέβασε τις κινήσεις σου σε αρχείο από το Χαρτοφυλάκιο.\n2. Ψάξε τον κωδικό στους αποθηκευμένους του browser ή στο πρόγραμμα κωδικών σου.\nΌταν τον βρεις, άλλαξέ τον στην «Ασφάλεια»: η αλλαγή ζητάει τον τωρινό. Τα νομίσματά σου δεν κινδυνεύουν, είναι στην πλατφόρμα σου.", [("Ασφάλεια", "/security"), ("Χαρτοφυλάκιο", "/portfolio")], ["Είναι ασφαλής ο λογαριασμός μου;"]),
    "lost_key": ("Όσο η εφαρμογή ανοίγει σε αυτόν τον υπολογιστή, δεν χάθηκε: στη σελίδα «Ασφάλεια», στα κρυπτογραφημένα backups, γράφεις τον κωδικό σου και βλέπεις ή κατεβάζεις ξανά το κλειδί ανάκτησης. Κάν' το τώρα και κράτα το έξω από τον υπολογιστή.\nΑν ο υπολογιστής χάθηκε και το κλειδί δεν υπάρχει πουθενά, τα backups δεν ανοίγουν. Τότε ξεκινάς από την αρχή και ανεβάζεις τις κινήσεις σου από το αρχείο της πλατφόρμας.", [("Backups", "/security#backups")], ["Έκανες backup;"]),
    "broken_pc": ("Για να ξαναστηθούν όλα σε άλλον υπολογιστή χρειάζονται δύο πράγματα, και τα δύο έξω από αυτόν:\n1. ένα αντίγραφο (backup) σε άλλον δίσκο ή USB\n2. το κλειδί ανάκτησης\nΕγκαθιστάς την εφαρμογή, διαλέγεις επαναφορά, δίνεις το αντίγραφο και το κλειδί. Χωρίς το κλειδί, το αντίγραφο δεν ανοίγει.\nΤα νομίσματά σου δεν κινδυνεύουν: είναι στην πλατφόρμα σου, όχι εδώ.", [("Backups", "/security#backups")], ["Έκανες backup;"]),
    "delete": ("Εγώ δεν σβήνω και δεν αλλάζω τίποτα. Στο Χαρτοφυλάκιο, στη λίστα με τις κινήσεις, κάθε γραμμή έχει κουμπί «Διαγραφή». Για διόρθωση σβήνεις τη γραμμή και τη γράφεις ξανά σωστά. Η διαγραφή δεν αναιρείται και αλλάζει τα κέρδη και την ετήσια κατάσταση.", [("Χαρτοφυλάκιο", "/portfolio")], ["Έκανες backup;"]),
    "add": ("Στο Χαρτοφυλάκιο έχεις δύο τρόπους:\n• Με το χέρι: νόμισμα, ποσότητα, τιμή ή ποσό, χρέωση και ημερομηνία.\n• Από αρχείο: ανεβάζεις το CSV της πλατφόρμας σου και τα γράφει όλα μαζί. Όσα υπάρχουν ήδη δεν ξαναμπαίνουν.\nΜόλις γραφτεί μια αγορά, βάζω μόνος μου το stop της στον Φύλακα.", [("Χαρτοφυλάκιο", "/portfolio")], ["Πώς βάζω τις συναλλαγές μου από αρχείο;"]),
    "raise_limit": ("Τα όρια δεν τα αλλάζω εγώ, και δεν τα παρακάμπτω. Βγαίνουν από το εισόδημα, τα έξοδα και το αποθεματικό σου. Αν άλλαξε κάτι από αυτά, γράψ' το στο Οικονομικό Προφίλ και έγκρινέ το: τα όρια ξαναϋπολογίζονται.\nΑν θέλεις μεγαλύτερο όριο επειδή κάτι «ανεβαίνει τώρα», αυτή ακριβώς τη στιγμή σε προστατεύει.", [("Οικονομικό Προφίλ", "/finance"), ("Διαχείριση Ρίσκου", "/risk")], ["Ποια είναι τα όριά μου;"]),
    "mute": ("Διαλέγεις εσύ τι θα σου έρχεται: στις «Ειδοποιήσεις», στις ρυθμίσεις, κλείνεις ένα είδος ή ένα κανάλι (κινητό, Telegram, email) και ορίζεις ώρες ησυχίας.\nΠρότασή μου: άφησε ανοιχτά όσα αφορούν τα νομίσματα που έχεις αγοράσει. Εκεί μετράει η ώρα.", [("Ειδοποιήσεις", "/notifications")], ["Γιατί μου έστειλες ειδοποίηση;"]),
    "theme": ("Υπάρχει μόνο το σκούρο θέμα που βλέπεις. Αν θέλεις και ανοιχτό, πάτα από κάτω και το γράφω ως αίτημα.", [("Αιτήματα βελτίωσης", "/improvements")], []),
    "hours": ("Ποτέ: το crypto αγοράζεται και πουλιέται όλο το 24ωρο, Σαββατοκύριακα και αργίες μαζί. Η ημέρα του γραφήματος κλείνει στις 02:00 τον χειμώνα και στις 03:00 το καλοκαίρι, ώρα Ελλάδας, και τότε μετράνε τα stop και ο EMA200.\nΤα Σαββατοκύριακα ο όγκος είναι συνήθως μικρότερος, άρα οι απότομες κινήσεις πιο εύκολες.", [("Αγορά", "/market")], ["Πότε είναι η επόμενη σάρωση;"]),
    "how_trade": ("Αγορά και πώληση κάνεις εσύ, στην πλατφόρμα σου: ανοίγεις την εφαρμογή της, διαλέγεις το νόμισμα και το ποσό και επιβεβαιώνεις. Εγώ δεν στέλνω εντολές.\nΠριν από κάθε αγορά πέρασε από το «Πριν αγοράσεις»: δείχνει αν το ποσό χωράει στα όριά σου και αν κάτι τη σταματάει. Μετά γράψε την κίνηση στο Χαρτοφυλάκιο.", [("Πριν αγοράσεις", "/check"), ("Χαρτοφυλάκιο", "/portfolio")], ["Πώς προσθέτω αγορά;", "Τι χρεώσεις έχει η πλατφόρμα μου;"]),
    "legal": ("Ναι, η αγορά κρυπτονομισμάτων είναι νόμιμη στην Ελλάδα και σε όλη την ΕΕ. Οι πλατφόρμες χρειάζονται άδεια με τον κανονισμό MiCA: για τη δική σου το βλέπεις στις Πλατφόρμες Αγοράς.\nΑπό το 2027 τα κέρδη από πωλήσεις φορολογούνται όταν περάσουν τα 500 € τον χρόνο. Δεν είμαι φοροτεχνικός: η σελίδα «Φόρος & αποδεικτικά» κάνει μόνο εκτίμηση.", [("Πλατφόρμες Αγοράς", "/venues"), ("Φόρος & αποδεικτικά", "/tax")], ["Πόσο φόρο θα πληρώσω;", "Είναι ασφαλής η πλατφόρμα μου;"]),
    "fast": ("Γρήγορο κέρδος χωρίς μεγάλο ρίσκο δεν υπάρχει, και όποιος το υπόσχεται πουλάει κάτι. Στη μελέτη μου ακόμα και ο κανόνας που κράτησα πετυχαίνει περίπου 3 στις 10 φορές.\nΑυτό που μπορεί να γίνει γρήγορα είναι να μη χάσεις: μικρά ποσά, stop σε κάθε αγορά, και καμία αγορά όταν το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών.", [("Πίνακας Αλήθειας", "/truth"), ("Διαχείριση Ρίσκου", "/risk")], ["Πώς θα βγάλω 200 ευρώ τον μήνα;", "Τι βρήκες σήμερα;"]),
    "set_stop": ("Δεν βάζω εντολές στην πλατφόρμα σου. Το stop του Φύλακα το υπολογίζω μόνος μου από τις τιμές, για να μην κατεβαίνει ποτέ πάνω στην ένταση.\nΑν θέλεις δικό σου επίπεδο:\n• στην Παρακολούθηση βάζεις ειδοποίηση κάτω από μια τιμή και σου το λέω μόλις φτάσει εκεί\n• αν η πλατφόρμα σου έχει εντολή stop, βάλ' τη εκεί: δουλεύει και με κλειστό υπολογιστή.", [("Παρακολούθηση", "/watchlist"), ("Φύλακας", "/guard")], ["Πού είναι τα stop μου;"]),
    "stop_moves": ("Μία φορά τη μέρα, όταν κλείνει η ημέρα της αγοράς (στις 02:00 τον χειμώνα, 03:00 το καλοκαίρι). Αν το νόμισμα έκανε νέο ψηλό, το stop ανεβαίνει· αλλιώς μένει εκεί που είναι. Δεν κατεβαίνει ποτέ.\nΑν η τιμή πέσει κάτω από το stop, στο λέω μέσα σε λίγα λεπτά, όσο τρέχει η εφαρμογή.", [("Φύλακας", "/guard")], ["Πού είναι τα stop μου;"]),
    "halving": ("Το τελευταίο halving έγινε στις 20 Απριλίου 2024. Το επόμενο έρχεται στο μπλοκ 1.050.000, γύρω στην άνοιξη του 2028. Η ακριβής μέρα εξαρτάται από το πόσο γρήγορα βγαίνουν τα μπλοκ.\nΣτο παρελθόν ακολούθησε άνοδος μέσα στον επόμενο χρόνο, αλλά έγινε μόνο τέσσερις φορές: πολύ λίγες για να στηριχτείς.", [], ["Τι είναι το halving;", "Πώς πάει το Bitcoin;"]),
}  # fmt: skip


def _wishes(ctx: Ctx) -> Section:
    back = "Καλά Χριστούγεννα!" if nlu.says(ctx.plan.tokens, "χριστουγεννα") else "Καλή χρονιά!" if nlu.says(ctx.plan.tokens, "χρονια|πρωτοχρονια") and not nlu.says(ctx.plan.tokens, "πολλα") else "Χρόνια πολλά!"
    return Section(f"{back} Η αγορά δεν κλείνει στις γιορτές, εσύ όμως μπορείς: τα stop τα προσέχω εγώ όσο τρέχει η εφαρμογή.", ask=["Τι νέα;", "Πού είναι τα stop μου;"])


def _bare(v: dict[str, Any]) -> list[str]:
    """What is held and has no stop yet: a loss «if every stop is hit» would leave it out."""
    return [c["symbol"] for c in v["coins"] if c["stop_eur"] is None and c["state"] != "stable"]


def _how_falls(v: dict[str, Any]) -> list[str]:
    if not v["falls"]:
        return ["Δεν υπολογίζω τι θα γίνει αν πέσει το Bitcoin: λείπει κάποια τιμή."]
    unknown = [c["symbol"] for c in v["coins"] if c["beta"] is None and c["state"] != "stable"]
    text = "Οι πτώσεις του Bitcoin είναι εκτίμηση από τις τελευταίες 90 ημέρες, όχι πρόβλεψη."
    return [text + (f" Για {', '.join(unknown)} δεν έχω αρκετό ιστορικό: μετράει σαν να πέφτει διπλά." if unknown else "")]


def exposed(ctx: Ctx) -> Section:
    """«τι κινδύνους έχω τώρα;»: the money at stake, and what the news says about the coins held."""
    v = guard.view(ctx.db, ctx.user)
    if not v["coins"]:
        return Section("Σε νομίσματα, κανέναν τώρα: δεν έχεις ανοιχτές αγορές.", [("Πριν αγοράσεις", "/check")], ["Πόσα μπορώ να βάλω;"], MINE, True)
    lines, stops = ["Με αυτά που έχεις τώρα:"], v["at_stops"]
    bare = _bare(v)
    if all(c["state"] == "broken" for c in v["coins"]) and stops.get("loss_eur") is not None:
        lines.append(f"• Κανένα stop δεν στέκει πια. Αν τα πουλούσες τώρα, θα έκλεινες με ζημιά περίπου {eur(stops['loss_eur'])}." if float(stops["loss_eur"]) > 0 else "• Κανένα stop δεν στέκει πια.")
    elif bare:
        lines.append(f"• Τα stop ελέγχονται τώρα ({', '.join(bare)}). Ρώτα με ξανά σε ένα λεπτό." if v["waiting"] else f"• Χωρίς stop ακόμα: {', '.join(bare)}. Το βάζω στον επόμενο έλεγχο, αν υπάρχει ιστορικό τιμών.")
    elif stops.get("loss_eur") is not None:
        lines.append(f"• Αν χτυπηθούν όλα τα stop, η ζημιά φτάνει {eur(stops['loss_eur'])}." + (" Είναι πάνω από όσα σου μένουν να χάσεις αυτόν τον μήνα." if stops["over"] else ""))
    lines += [f"• Αν το Bitcoin πέσει {plain_pct(abs(f['btc_pct']), 0)}: περίπου {signed(-f['loss_eur'])}." for f in v["falls"][:3]]
    broken = [c["symbol"] for c in v["coins"] if c["state"] == "broken"]
    if broken:
        lines.append(f"• Χωρίς προστασία: {', '.join(broken)}. {'Το stop τους έσπασε και τα' if len(broken) > 1 else 'Το stop του έσπασε και το'} κρατάς ακόμα.")
    big = max(v["coins"], key=lambda c: float(c["value_eur"] or 0))
    whole = sum(float(c["value_eur"] or 0) for c in v["coins"])
    if len(v["coins"]) > 1 and whole and all(c["value_eur"] is not None for c in v["coins"]) and float(big["value_eur"] or 0) / whole > 0.4:
        lines.append(f"• Το {plain_pct(float(big['value_eur']) / whole * 100, 0)} είναι σε ένα νόμισμα, το {big['symbol']}.")
    names = {a.coingecko_id: a.name for a in ctx.rows}
    mine = [news.CoinAlias(c["symbol"], names.get(c["coingecko_id"], c["symbol"])) for c in v["coins"]]
    since = utcnow() - news.RISK_WINDOW
    fresh = ctx.db.scalars(select(NewsItem).where(NewsItem.fetched_at >= since).order_by(NewsItem.id.desc()).limit(400))
    bad = [n for n in fresh if n.flags and (n.published_at is None or n.published_at >= since) and any(news.about_coin(n, a) for a in mine)]  # the title itself says so
    lines += [f"• Στις ειδήσεις: «{n.title}»" for n in bad[:2]]
    lines += _how_falls(v)
    return Section("\n".join(lines), [GUARD, ("Διαχείριση Ρίσκου", "/risk")], ["Πρέπει να πουλήσω;", "Έχω πολλά νομίσματα;"], [*MINE, "Ειδήσεις"], True)


def my_place(ctx: Ctx) -> Section:
    """Not advice: what the written rule would do today with what the owner has."""
    v = guard.view(ctx.db, ctx.user)
    lines = ["Εγώ δεν έχω λεφτά ούτε αγωνία, οπότε θα ακολουθούσα απλώς τον κανόνα. Σήμερα λέει:"]
    state = ctx.trend.get("state")
    n = ctx.cycle.candidates if ctx.cycle else 0
    lines.append("• Νέες αγορές: καμία. Το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών." if state == "below" else "• Νέες αγορές: καμία, γιατί δεν ξέρω την τάση του Bitcoin." if state != "above" else f"• Νέες αγορές: {'έλεγχος στα υποψήφια, μέσα στα όριά σου.' if n else 'καμία, δεν πέρασε κανένα νόμισμα.'}")
    broken = [c["symbol"] for c in v["coins"] if c["state"] == "broken"]
    fine = [c["symbol"] for c in v["coins"] if c["state"] in ("ok", "near")]
    if broken:
        lines.append(f"• {', '.join(broken)}: έσπασε το stop, άρα έξοδος.")
    if fine and state == "below":
        lines.append(f"• {', '.join(fine)}: έξοδος κι εδώ, ακόμα και αν στέκει το stop. Κάτω από τον μέσο όρο των 200 ημερών ο κανόνας δεν κρατάει θέσεις.")
    elif fine:
        lines.append(f"• {', '.join(fine)}: {'μένουν' if len(fine) > 1 else 'μένει'}, με το stop του Φύλακα.")
    rest = [c["symbol"] for c in v["coins"] if c["state"] in ("unknown", "stale")]
    if rest:
        lines.append(f"• {', '.join(rest)}: δεν ξέρω, λείπει stop ή πρόσφατη τιμή.")
    lines.append("Ο κανόνας έχει δοκιμαστεί και πέφτει έξω περίπου 7 στις 10 φορές, με μικρές ζημιές. Τα λεφτά και η απόφαση είναι δικά σου.")
    return Section("\n".join(lines), [GUARD, ("Κορυφαίες Ευκαιρίες", "/opportunities")], ["Πρέπει να πουλήσω;", "Μπορώ να σε εμπιστευτώ;"], [*MINE, "Σάρωση"], True)


def minimum(ctx: Ctx) -> Section:
    v = port.active_venue(ctx.db)
    lines = ["Για να μάθεις: τίποτα. Ο εικονικός λογαριασμός κάνει τα ίδια με ψεύτικα χρήματα."]
    if v is None:
        lines.append("Για αληθινή αγορά το ελάχιστο το ορίζει η πλατφόρμα σου. Δεν έχεις διαλέξει ακόμα.")
    else:
        lines.append(f"Για αληθινή αγορά, το ελάχιστο ποσό το ορίζει το {v.name} και το βλέπεις στην οθόνη αγοράς του. Δεν το έχω γραμμένο, οπότε δεν το μαντεύω.")
        if v.min_fee_eur:
            lines.append(f"Πρόσεξε την ελάχιστη χρέωση {eur(v.min_fee_eur)} ανά κίνηση: σε αγορά 20 € η αγορά και η πώληση μαζί κοστίζουν {plain_pct(float(v.min_fee_eur) * 2 / 20 * 100)}.")
    lines.append("Το ποσό που έχει σημασία δεν είναι το ελάχιστο, αλλά όσο μπορείς να χάσεις ολόκληρο χωρίς να αλλάξει κάτι στη ζωή σου.")
    return Section("\n".join(lines), [("Paper Trading", "/paper"), ("Πλατφόρμες Αγοράς", "/venues")], ["Πόσα μπορώ να βάλω;", "Από πού να ξεκινήσω;"], ["Χρεώσεις πλατφόρμας"])


def notes(ctx: Ctx) -> Section:
    rows = sk.notifications.items(ctx.db, ctx.user, 3)
    links = [("Ειδοποιήσεις", "/notifications")]
    if not rows:
        return Section("Δεν σου έχω στείλει καμία ειδοποίηση ακόμα.", links, [], [], True)
    lines = ["Οι πιο πρόσφατες, με τον λόγο τους:", *(f"• {x.title} ({sk.ago(x.created_at)})\n  {x.body.splitlines()[0] if x.body else ''}".rstrip() for x in rows)]
    lines.append("Τι θέλεις να σου στέλνω και ποιες ώρες το αλλάζεις στις ρυθμίσεις των ειδοποιήσεων.")
    return Section("\n".join(lines), links, ["Πώς βάζω ώρες ησυχίας;"], [], True)


def bye(ctx: Ctx) -> Section:
    on = "Συνεχίζω να παρακολουθώ και με κλειστό παράθυρο." if sk.background.current else "Συνεχίζω να παρακολουθώ όσο τρέχει η εφαρμογή."
    return Section(f"Γεια σου! {on} Αν γίνει κάτι σημαντικό, θα σε ειδοποιήσω.", [], [])


def units(v: float) -> str:
    return sk.big(v).replace(" €", "")


def unit_price(ctx: Ctx) -> Section:
    """One coin's price says nothing: how many of them exist decides what it means."""
    rows = [a for a in ctx.assets if a.price_eur and a.market_cap_eur][:3]
    lines = ["Η τιμή του ενός νομίσματος δεν δείχνει αν κάτι είναι ακριβό ή φθηνό. Εξαρτάται από το πόσα κυκλοφορούν: με λίγα νομίσματα βγαίνει μεγάλη τιμή, με πολλά μικρή."]
    lines += [f"• {a.symbol}: {rate(a.price_eur)} το ένα, περίπου {units(a.market_cap_eur / a.price_eur)} νομίσματα, αξία όλων μαζί {sk.big(a.market_cap_eur)} €" for a in sorted(rows, key=lambda a: -a.market_cap_eur)]
    lines.append("Αυτό που συγκρίνεις είναι η αξία όλων μαζί (κεφαλαιοποίηση). Και μπορείς να αγοράσεις κομμάτι: με 20 € παίρνεις και Bitcoin.")
    return Section("\n".join(lines), [asset_link(a) for a in rows], ["Τι είναι το market cap;"], ["Σάρωση"])


def fear(ctx: Ctx) -> Section:
    """Worry deserves the owner's own numbers, not a forecast."""
    v = guard.view(ctx.db, ctx.user)
    lines = ["Λογικό είναι. Δεν ξέρω αν θα πέσει κι άλλο, ξέρω όμως πόσα διακυβεύονται:"]
    if not v["coins"]:
        return Section("Λογικό είναι. Δεν έχεις όμως ανοιχτές αγορές, άρα μια πτώση τώρα δεν σου κοστίζει τίποτα. Μη νιώθεις ότι πρέπει να αγοράσεις.", [("Paper Trading", "/paper")], ["Πότε θα ξαναβγούν σήματα;"], MINE, True)
    broken = [c["symbol"] for c in v["coins"] if c["state"] == "broken"]
    stops = v["at_stops"]
    if bare := _bare(v):
        lines.append(f"• Τα stop ελέγχονται τώρα ({', '.join(bare)}). Ρώτα με ξανά σε ένα λεπτό." if v["waiting"] else f"• Χωρίς stop ακόμα: {', '.join(bare)}.")
    elif stops.get("loss_eur") is not None:
        lines.append(f"• Αν χτυπηθούν όλα τα stop σου, η ζημιά απέναντι σε όσα έβαλες φτάνει {eur(stops['loss_eur'])} (όσα έσπασαν ήδη μετράνε με την τωρινή τιμή).")
    lines += [f"• Αν το Bitcoin πέσει {plain_pct(abs(f['btc_pct']), 0)}, το χαρτοφυλάκιο πάει περίπου {pct(f['portfolio_pct'])}, δηλαδή {signed(-f['loss_eur'])}." for f in v["falls"][:1]]
    lines += _how_falls(v)
    if broken:
        lines.append(f"• Έχουν ήδη σπάσει το stop: {', '.join(broken)}. Εκεί ο κανόνας λέει έξοδος, και η αναμονή είναι που φέρνει το άγχος.")
    lines.append("Αν αυτά τα ποσά σε ξαγρυπνούν, έχεις μέσα περισσότερα από όσα αντέχεις. Το μικρότερο ποσό λύνει το πρόβλημα καλύτερα από οποιαδήποτε πρόβλεψη. Και μην αποφασίζεις πάνω στην ένταση: γράψε τη σκέψη σου στο ημερολόγιο και ξαναδιάβασέ την αύριο.")
    return Section("\n".join(lines), [GUARD, ("Ημερολόγιο", "/journal")], ["Να πουλήσω;", "Τι παθαίνω αν πέσει το Bitcoin 20%;"], MINE, True)


def new_here(ctx: Ctx) -> Section:
    from app.api.system import APP_VERSION

    return Section(f"Τρέχει η έκδοση {APP_VERSION}. Ό,τι μπήκε σε κάθε έκδοση είναι γραμμένο στον Οδικό Χάρτη, με το πιο πρόσφατο κάτω κάτω.", [("Οδικός Χάρτης", "/roadmap")], ["Πώς βάζω νέα έκδοση;", "Τι μπορείς να κάνεις;"])


def where_is(ctx: Ctx, path: str) -> Section:
    page = next(p for p in agent_pages.PAGES if p.path == path)
    return Section(f"Στη σελίδα «{page.label}». {page.does}", [(page.label, page.path)], ["Τι μπορείς να κάνεις;"], ["Οδηγίες της εφαρμογής"])


def cash(ctx: Ctx) -> Section:
    """How much to leave out of crypto: from the owner's own limits, never a general percentage."""
    sc = sk.sizing.build_context(ctx.db, ctx.user)
    s = sc.summary
    trend = ((ctx.cycle.market if ctx.cycle else None) or {}).get("btc_trend") or {}
    lines = []
    if s is not None:
        lines.append(f"Πρώτα το αποθεματικό: {eur(s.emergency_target)} για έκτακτες ανάγκες, έξω από crypto. Έχεις {eur(s.emergency_savings)}" + (f", λείπουν {eur(s.emergency_gap)}." if s.emergency_gap > 0 else "."))
        lines.append(f"Σε crypto πάνε το πολύ {eur(s.crypto_monthly_cap)} τον μήνα. Ό,τι περισσεύει μένει ρευστό.")
    else:
        lines.append("Πρώτα ένα αποθεματικό για έκτακτες ανάγκες, έξω από crypto. Πόσο ακριβώς στο λέω μόλις συμπληρώσεις το Οικονομικό Προφίλ.")
    if trend.get("state") == "below":
        lines.append("Τώρα που το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών, ο κανόνας δεν κάνει νέες αγορές: ό,τι προορίζεται για crypto περιμένει κι αυτό σε ρευστό.")
    return Section("\n".join(lines), [("Διαχείριση Ρίσκου", "/risk"), ("Οικονομικό Προφίλ", "/finance")], ["Πόσα μπορώ να βάλω;", "Πότε θα ξαναβγούν σήματα;"], ["Το προφίλ σου (μόνο στις δικές σου συσκευές)"], True)


def long_run(ctx: Ctx) -> Section:
    """«αξίζει για 5 χρόνια;»: nobody knows, and what was measured says so."""
    lines = []
    if ctx.assets:
        a = ctx.assets[0]
        lines.append(f"Για το {a.symbol} σε βάθος χρόνων δεν μπορώ να πω: ό,τι μετράω αφορά εβδομάδες έως λίγους μήνες.")
    else:
        lines.append("Δεν μπορώ να διαλέξω νόμισμα για χρόνια: ό,τι μετράω αφορά εβδομάδες έως λίγους μήνες.")
    lines += [
        "Τι ξέρουμε από το παρελθόν: από τα μικρά νομίσματα κάθε κύκλου τα περισσότερα δεν ξαναείδαν το ψηλό τους. Το Bitcoin και το Ethereum άντεξαν, αλλά έχουν πέσει πάνω από 70% παραπάνω από μία φορά.",
        "Αν το σκέφτεσαι για χρόνια, μετράνε περισσότερο το ποσό και η υπομονή παρά η στιγμή: λίγα κάθε μήνα, μέσα στα όριά σου, και ποτέ λεφτά που θα χρειαστείς.",
        "Δίπλα στον κανόνα μας τρέχω στα χαρτιά τον ίδιο κανόνα χωρίς να περιμένει το Bitcoin, και μια αργή τάση μόνο με BTC και ETH, για να δούμε αν αξίζουν.",
    ]
    sym = ctx.assets[0].symbol if ctx.assets else "BTC"
    return Section("\n".join(lines), [*([asset_link(ctx.assets[0])] if ctx.assets else []), ("Δύο κανόνες", "/race")], [f"Αν έβαζα 50€ τον μήνα στο {sym} για 2 χρόνια;", "Πόσα μπορώ να βάλω;"], ["Μελέτη σημάτων", "Ιστορικό τιμών"])


def start(ctx: Ctx) -> Section:
    """The first steps, and which of them are already done."""
    done_profile = sk.sizing.build_context(ctx.db, ctx.user).summary is not None
    steps = [
        ("Συμπλήρωσε το Οικονομικό Προφίλ. Από εκεί βγαίνει πόσα επιτρέπεται να βάλεις.", done_profile),
        *([] if on_phone() else [("Άνοιξε 2FA και γράψε το κλειδί του σε χαρτί.", bool(ctx.user.totp_enabled))]),
        ("Άνοιξε εικονικό λογαριασμό και εξασκήσου δύο μήνες. Τα λάθη εκεί είναι δωρεάν.", paper.active_account(ctx.db, ctx.user) is not None),
        ("Αν έχεις ήδη αγορές, γράψ' τες στο Χαρτοφυλάκιο για να τις φυλάει ο Φύλακας.", bool(port.transactions(ctx.db, ctx.user))),
    ]
    lines = ["Με αυτή τη σειρά:", *(f"{'✓' if ok else i}{'' if ok else '.'} {text}" for i, (text, ok) in enumerate(steps, 1))]
    lines.append("Μετά αρκεί μια ματιά στην Ημερήσια Σύνοψη το πρωί. Όταν κάτι είναι επείγον, σε ειδοποιώ." if all(ok for _, ok in steps) else "Μέχρι να γίνουν αυτά, καμία βιασύνη: η αγορά θα είναι εκεί.")
    links = [("Οικονομικό Προφίλ", "/finance")] if not done_profile else [("Ημερήσια Σύνοψη", "/")]
    return Section("\n".join(lines), [*links, ("Paper Trading", "/paper"), ("Ασφάλεια", "/security")], ["Τι να κάνω σήμερα;", "Τι είναι το paper trading;"], ["Η εφαρμογή σου"], True)


def wait(ctx: Ctx) -> Section:
    s = sk.btc_trend(ctx)
    s.text = "Δεν βγαίνει σε μέρες, γιατί κανείς δεν ξέρει πότε θα γυρίσει η αγορά. Ξέρω όμως τι περιμένω:\n" + s.text
    return s


def rule_result(ctx: Ctx) -> Section:
    """What the study measured. Its figures are fixed: docs/SIGNAL_STUDY.md."""
    text = (
        "Στη μελέτη, από 1/1/2024 έως 20/12/2026, ο κανόνας έβγαλε συνολικά −0,8%. Κατά μέσο όρο κάθε κίνηση έδωσε +3,0% το 2024, −2,6% το 2025 και −1,0% το 2026. Το 2024 δηλαδή πήγε καλά, η ζημιά ήρθε μετά.\n"
        "Γιατί: ακολουθεί την τάση. Κερδίζει λίγες φορές πολύ και χάνει πολλές φορές λίγο. Όταν η αγορά πηγαίνει πάνω κάτω χωρίς κατεύθυνση, τα stop χτυπιούνται το ένα μετά το άλλο και δεν έρχεται η μεγάλη άνοδος που τα πληρώνει.\n"
        "Δεν τον αλλάζω κοιτώντας προς τα πίσω: θα έβγαινε ωραίος στα χαρτιά και θα αποτύγχανε στην πράξη. Μετράω τα νέα σήματα ένα ένα στον Πίνακα Αλήθειας."
    )
    return Section(text, [("Πίνακας Αλήθειας", "/truth"), ("Δύο κανόνες", "/race")], ["Μπορώ να σε εμπιστευτώ;", "Ποιος κανόνας πάει καλύτερα;"], ["Μελέτη σημάτων"])


MACRO = re.compile(r"\b(?:Fed|FOMC|Federal Reserve|ECB|interest rates?|rate (?:cut|hike)s?|inflation|CPI|Trump|tariffs?|Powell)\b", re.IGNORECASE)


def macro(ctx: Ctx) -> Section:
    since = utcnow() - timedelta(days=10)
    rows = ctx.db.scalars(select(NewsItem).where(NewsItem.fetched_at >= since).order_by(NewsItem.published_at.desc().nulls_last(), NewsItem.id.desc()).limit(1500))
    found = [n for n in rows if MACRO.search(n.title) and (n.published_at is None or n.published_at >= since)][:4]
    links = [("Ειδήσεις", "/news")]
    if not found:
        return Section("Δεν γράφτηκε κάτι για επιτόκια, πληθωρισμό ή κεντρικές τράπεζες στις πηγές μου τις τελευταίες 10 ημέρες. Διαβάζω μόνο μέσα για crypto, όχι γενικές οικονομικές ειδήσεις.", links, ["Τι νέα;", "Πώς πάει η αγορά;"], ["Ειδήσεις"])
    lines = ["Τι έγραψαν οι πηγές μου τις τελευταίες 10 ημέρες:", *(f"• «{n.title}»" + (f" ({sk.ago(n.published_at)})" if n.published_at else "") for n in found)]
    if coming := next(iter(events.upcoming(None, 60, ("fed", "cpi", "ecb"))), None):
        lines.append(f"Το επόμενο στο ημερολόγιο: {events.said(coming, utcnow())}.")
    lines.append("Όταν ανεβαίνουν τα επιτόκια, τα ριψοκίνδυνα όπως το crypto συνήθως πιέζονται, και το αντίστροφο. Δεν μπαίνει στον κανόνα: δεν το έχω μετρήσει.")
    return Section("\n".join(lines), links, ["Πότε έχει Fed;", "Πώς πάει η αγορά;"], ["Ειδήσεις (τίτλοι όπως δημοσιεύτηκαν)"])


def fx(ctx: Ctx) -> Section:
    v = ctx.live.binance_price(sk.history.EURUSDT)
    if not v:
        return Section("Δεν απάντησε η Binance τώρα, οπότε δεν έχω ισοτιμία. Δοκίμασε ξανά σε λίγο.", [], [], ["Binance"])
    shown = f"{v:.4f}".replace(".", ",")
    text = f"1 € = {shown} $ τώρα, και 1 $ = {f'{1 / v:.4f}'.replace('.', ',')} €."
    tk = ctx.plan.tokens
    usd = next((t.number for i, t in enumerate(tk) if t.number and (t.unit == "$" or nlu.has(tk[i + 1 : i + 2], "δολαριο|δολαρια|usd|dollar*"))), None)
    if usd and usd != 1:
        text += f"\n{sk._usd(usd)} = {eur(usd / v)}."  # noqa: SLF001
    elif ctx.plan.amount_eur and ctx.plan.amount_eur != 1:
        text += f"\n{eur(ctx.plan.amount_eur)} = {sk._usd(ctx.plan.amount_eur * v)}."  # noqa: SLF001
    return Section(text + "\nΕίναι η τιμή του ευρώ σε USDT, που ακολουθεί το δολάριο. Η τράπεζα δίνει λίγο λιγότερα.", [], ["Πόσο έχει το Bitcoin;"], ["Binance (ζωντανά)"])


OFFER = {"silent": "broken", "theme": "idea"}  # where a request to the developers fits under the answer

TELLS: dict[str, Callable[[Ctx], Section]] = {
    "income": income, "amount": amount, "custody": custody, "account": account, "venue": venue, "venue_list": venue_list, "venue_has": venue_list,
    "backup": _backup, "brief": brief, "unlist": _unlist, "sorry": _sorry, "fear": fear, "new_here": new_here, "wishes": _wishes,
    "cash": cash, "long": long_run, "start": start, "wait": wait, "rule_result": rule_result, "macro": macro, "fx": fx,
    "exposed": exposed, "my_place": my_place, "minimum": minimum, "notes": notes, "bye": bye, "unit_price": unit_price,
}  # fmt: skip


def tell(ctx: Ctx) -> Section:
    about = ctx.plan.about or "brief"
    if about.startswith("group:"):
        return group(ctx, about.split(":", 1)[1])
    if about.startswith("where:"):
        return where_is(ctx, about.split(":", 1)[1])
    if about in PLAIN:
        text, links, ask = PLAIN[about]
        return Section(text, list(links), list(ask), ["Οδηγίες της εφαρμογής"] if about in ("scan", "silent", "rename", "how_trade", "add", "delete", "lost_2fa", "lost_key", "broken_pc", "stop_moves") else [],
                       offer=OFFER.get(about))
    return TELLS[about](ctx)


sk.SKILLS.update({"own": own, "tell": tell, "verdict": verdict})
sk.EXAMPLE.update({"own": "Ποιο νόμισμά μου πάει καλύτερα;", "tell": "Είναι ασφαλής ο λογαριασμός μου;", "verdict": "Γιατί δεν είναι υποψήφιο το {coin};"})


from app.services import agent_ahead, agent_care  # noqa: E402, F401 - they add their topics to OWN_PARTS and TELLS
