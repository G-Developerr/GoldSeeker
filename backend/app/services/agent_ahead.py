# ruff: noqa: E501
"""The assistant's answers of 0.32: a sale before it is made, reminders, what the calendar holds, the owner's
best month and sale, and what was said before.

A reminder is only prepared here: the owner checks it and saves it. Nothing is sold and nothing is stored.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from app.core.db import utcnow
from app.core.timeutil import month_key, month_start_utc
from app.models import AgentMessage, Notification
from app.services import actuals, digest, events, history, presell, reminders, rule
from app.services import agent_answers as an
from app.services import agent_nlu as nlu
from app.services import agent_rules as rules
from app.services import agent_skills as sk
from app.services import portfolio as port
from app.services.agent_skills import ATHENS, Ctx, Section, count, eur, pct, plain_pct, rate, when

BELL = ("Υπενθυμίσεις", "/notifications#reminders")
CALENDAR = "Επίσημα ημερολόγια: Federal Reserve, BLS, ΕΚΤ, Deribit"
MONTH_EL = ("Ιανουάριος", "Φεβρουάριος", "Μάρτιος", "Απρίλιος", "Μάιος", "Ιούνιος", "Ιούλιος", "Αύγουστος", "Σεπτέμβριος", "Οκτώβριος", "Νοέμβριος", "Δεκέμβριος")
MONTH_OF = ("τον Ιανουάριο", "τον Φεβρουάριο", "τον Μάρτιο", "τον Απρίλιο", "τον Μάιο", "τον Ιούνιο", "τον Ιούλιο", "τον Αύγουστο", "τον Σεπτέμβριο", "τον Οκτώβριο", "τον Νοέμβριο", "τον Δεκέμβριο")
ALL_OF_THEM = 6
ZERO = Decimal(0)


# ---------------------------------------------------------------- selling


class Unclear(ValueError):
    """What to ask back: «όλο» must never be the answer to a figure that was not understood."""


_TIME_UNITS = ("μερ", "ημερ", "εβδομ", "βδομ", "μην", "ωρ", "λεπτ", "χρον", "ετ")


def _loose(t: Any) -> float | None:
    """A figure of the question that is neither a day nor a year."""
    for i, x in enumerate(t):
        after = t[i + 1].folded if i + 1 < len(t) else ""
        if x.number is not None and not (x.unit is None and (2000 <= x.number <= 2100 and x.number == int(x.number) or after.startswith((*_TIME_UNITS, *nlu._MONTH_NAMES)))):  # noqa: SLF001
            return float(x.number)
    return None


def _how_much(ctx: Ctx) -> dict[str, Decimal]:
    p, t = ctx.plan, ctx.plan.tokens
    dollars = next((x.number for i, x in enumerate(t) if x.number and (x.unit == "$" or x.unit is None and i + 1 < len(t) and t[i + 1].folded in ("δολαρια", "δολαριο", "δολαριων", "usd", "usdt", "dollars"))), None)
    if dollars:
        per_euro = ctx.live.binance_price(sk.history.EURUSDT)
        if not per_euro:
            raise Unclear("Το είπες σε δολάρια και δεν έχω τώρα την ισοτιμία. Γράψε μου το ποσό σε ευρώ.")
        return {"amount_eur": port.money(Decimal(str(dollars / per_euro)))}
    if p.percent:
        return {"percent": Decimal(str(abs(p.percent)))}
    if p.amount_eur:
        return {"amount_eur": Decimal(str(p.amount_eur))}
    if nlu.says(t, "μισα|μισο|μισεσ"):
        return {"percent": Decimal(50)}
    if p.quantity:
        return {"quantity": Decimal(str(p.quantity))}
    if (n := _loose(t)) is not None:
        said = f"{n:g}".replace(".", ",")
        raise Unclear(f"Δεν κατάλαβα το {said}: είναι ευρώ, ποσοστό ή κομμάτια; Γράψε μου π.χ. «αν πουλήσω {said} €» ή «αν πουλήσω {said}%».")
    return {"percent": Decimal(100)}


def _own_quantity(ctx: Ctx, symbol: str) -> Decimal | None:
    """«αν πουλήσω 2 SOL και 0,1 ETH»: each with its own figure."""
    t = ctx.plan.tokens
    return next((Decimal(str(x.number)) for i, x in enumerate(t) if x.number and x.unit is None and i + 1 < len(t) and t[i + 1].raw.upper() == symbol), None)


def _units(q: Any) -> str:
    """0,5 and not 0,500000."""
    return re.sub(r",?0+$", "", said) if "," in (said := sk.num(float(q), 6)) else said


def _sale(r: dict[str, Any]) -> list[str]:
    what = f"Αν πουλήσεις {'όλο το' if r['everything'] else ''} {r['symbol']}".replace("  ", " ") if r["everything"] else f"Αν πουλήσεις {_units(r['quantity'])} {r['symbol']} ({plain_pct(r['share_pct'], 0)} από όσα έχεις)"
    at = f"στα {rate(r['price_eur'])}"
    if r["net_eur"] is None:
        lines = [f"{what} {at}, η αξία τους είναι {eur(r['gross_eur'])}. Τι θα σου μείνει δεν το ξέρω."]
    else:
        lines = [f"{what} {at}, θα πάρεις περίπου {eur(r['net_eur'])} (οι χρεώσεις, {eur(r['costs_eur'])}, έχουν αφαιρεθεί).",
                 f"Αυτό το κομμάτι σου είχε κοστίσει {eur(r['cost_eur'])}, άρα {'κερδίζεις' if float(r['result_eur']) > 0 else 'χάνεις' if float(r['result_eur']) < 0 else 'βγαίνεις στα ίσα:'} {eur(abs(float(r['result_eur'])))}" + (f" ({pct(r['result_pct'])})." if r["result_pct"] is not None else ".")]
    if not r["everything"]:
        lines.append(f"Θα σου μείνουν {_units(r['left']['quantity'])} {r['symbol']}, αξίας {eur(r['left']['value_eur'])}.")
    if r["month_after_eur"] is not None and float(r["month_eur"]):
        lines.append(f"Το αποτέλεσμα των πωλήσεων του μήνα θα γίνει {an.signed(r['month_after_eur'])} (τώρα είναι {an.signed(r['month_eur'])}).")
    return lines + [p["text"] for p in r["points"]]


def sale(ctx: Ctx) -> Section:
    """«πόσα θα πάρω αν πουλήσω τα μισά;»: arithmetic, not advice."""
    links = [("Πριν πουλήσεις", "/check?sell="), an.FOLIO]
    ask = ["Πού είναι τα stop μου;", "Ποιο νόμισμά μου πάει χειρότερα;"]
    if ctx.plan.unknown and not ctx.plan.coins:
        return Section(f"Δεν έχεις γράψει αγορά {ctx.plan.unknown[0].upper()}.", links, ask, an.MINE, True)
    held = presell.coins(ctx.db, ctx.user)
    if not held:
        return an._empty(ctx)  # noqa: SLF001
    try:
        much = _how_much(ctx)
    except Unclear as e:
        return Section(str(e), links, ask, an.MINE, True)
    if much.get("percent", ZERO) > 100:
        return Section("Το ποσοστό είναι από 1 έως 100: δεν γίνεται να πουλήσεις περισσότερα από όσα έχεις.", links, ask, an.MINE, True)
    old = ["Για παλιότερη τιμή δεν κάνω αυτόν τον υπολογισμό. Με την τωρινή:"] if nlu.says(ctx.plan.tokens, "πουλουσα|πουλαγα") and (nlu.says(ctx.plan.tokens, rules.PAST) or any(x.folded.startswith(nlu._MONTH_NAMES) for x in ctx.plan.tokens)) else []  # noqa: SLF001
    names = ctx.plan.coins[:3] or [h["symbol"] for h in held]
    if not ctx.plan.coins and len(held) > 1 and "percent" not in much:
        return Section("Από ποιο νόμισμα; Έχεις " + ", ".join(names[:8]) + ". Γράψε μου π.χ. «αν πουλήσω 20 € από το " + names[0] + "».", links, [f"Πόσα θα πάρω αν πουλήσω το μισό {names[0]};"], an.MINE, True)
    if len(names) == 1 or ctx.plan.coins:
        lines: list[str] = [*old]
        counted: list[str] = []
        for s in names:
            try:
                each = {"quantity": q} if len(names) > 1 and (q := _own_quantity(ctx, s)) else much
                lines += _sale(presell.check(ctx.db, ctx.user, s, **each))  # type: ignore[arg-type]
                counted.append(s)
            except presell.PresellError as e:
                lines.append(f"{e}.")
        if counted:
            lines.append("Είναι υπολογισμός με την τελευταία τιμή που ξέρω, όχι πρόταση να πουλήσεις.")
        return Section("\n".join(lines), [("Πριν πουλήσεις", f"/check?sell={counted[0] if counted else ''}"), an.FOLIO], ask, an.MINE, True)
    rows, missing = [], []
    for s in names:
        try:
            r = presell.check(ctx.db, ctx.user, s, **much)  # type: ignore[arg-type]
        except presell.PresellError:
            missing.append(s)
            continue
        (rows if r["net_eur"] is not None else missing).append(r if r["net_eur"] is not None else s)
    if not rows:
        return Section(f"Δεν μπορώ να το υπολογίσω: λείπει η τιμή ή η χρέωση πώλησης για {', '.join(missing)}.", links, ask, an.MINE, True)
    net, res = sum(Decimal(r["net_eur"]) for r in rows), sum(Decimal(r["result_eur"]) for r in rows)
    head = f"Αν πουλήσεις το {plain_pct(float(much['percent']), 0)} από το καθένα, θα πάρεις περίπου {eur(net)}, με τις χρεώσεις αφαιρεμένες."
    lines = [*old, head, f"Σε σχέση με όσα κόστισαν: {an.signed(res)}."]
    lines += [f"• {r['symbol']}: {eur(r['net_eur'])} ({an.signed(r['result_eur'])})" for r in sorted(rows, key=lambda r: -float(r["net_eur"]))[:ALL_OF_THEM]]
    if len(rows) > ALL_OF_THEM:
        lines.append(f"…και άλλα {len(rows) - ALL_OF_THEM}.")
    if missing:
        lines.append(f"Χωρίς {', '.join(missing)}: λείπει η τιμή ή η χρέωση.")
    if stale := [r["symbol"] for r in rows if r["price_stale"]]:
        lines.append(f"Η τιμή είναι παλιά για {', '.join(stale)}. Κοίτα τις τιμές στην πλατφόρμα σου πριν αποφασίσεις.")
    lines += list(dict.fromkeys(p["text"] for r in rows for p in r["points"] if p["level"] == "unknown"))
    lines.append("Είναι υπολογισμός με τις τελευταίες τιμές που ξέρω, όχι πρόταση να πουλήσεις.")
    return Section("\n".join(lines), links, [f"Πόσα θα πάρω αν πουλήσω το μισό {rows[0]['symbol']};", *ask[:1]], an.MINE, True)


# ---------------------------------------------------------------- reminders


def remind(ctx: Ctx) -> Section:
    """Prepared, not saved: the form under the answer holds the same day and words."""
    w = reminders.read(ctx.plan.wish)
    what = f"«{w.text}»" if w.text else "αυτό που θέλεις"
    if w.note:
        text = f"{w.note}. Διάλεξε από κάτω μέρα, ώρα και επανάληψη για {what}."
    elif w.due is None:
        text = f"Πότε να σου θυμίσω {what}; Διάλεξε μέρα και ώρα από κάτω, ή γράψε μου π.χ. «αύριο το πρωί»."
    elif w.past:
        text = "Αυτή η ώρα πέρασε. Διάλεξε μια επόμενη από κάτω."
    else:
        again = "" if w.repeat == "none" else f", και μετά {reminders.REPEAT_EL[w.repeat].lower()}"
        text = f"Θα σου θυμίσω {what} {when(w.due)}{again}. Δες αν το κατάλαβα σωστά και πάτα «Βάλε την υπενθύμιση». Πριν το πατήσεις δεν μπαίνει τίποτα."
    return Section(text, [BELL], ["Ποιες υπενθυμίσεις έχω;"], [], True, remind=True)


def my_reminders(ctx: Ctx) -> Section:
    rows = reminders.items(ctx.db, ctx.user)
    if not rows:
        return Section("Δεν έχεις καμία υπενθύμιση. Γράψε μου π.χ. «θύμισέ μου αύριο το πρωί να δω τα stop μου» και την ετοιμάζω.", [BELL], ["Θύμισέ μου αύριο το πρωί να δω τα stop μου"], [], True)
    lines = [f"Έχεις {count(len(rows), 'υπενθύμιση', 'υπενθυμίσεις')}:"]
    for r in rows[:8]:
        state = "περιμένει να πεις ότι έγινε" if reminders.waiting(r) else when(r.due_at) + ("" if r.repeat == "none" else f", {reminders.REPEAT_EL[r.repeat].lower()}")
        lines.append(f"• {r.data['text']} ({state})")
    if len(rows) > 8:
        lines.append(f"…και άλλες {len(rows) - 8}.")
    lines.append("Τις αλλάζεις και τις σβήνεις στις Ειδοποιήσεις.")
    return Section("\n".join(lines), [BELL], [], [], True)


# ---------------------------------------------------------------- what is coming

ASKED = (("fed", "fed|φεντ|fomc|αμερικη"), ("cpi", "cpi|πληθωρισμοσ|πληθωρισμο|πληθωρισμου"), ("ecb", "εκτ|ecb|ευρωπη|ευρωπαικη"), ("options", "options"))


def _ends(kinds: tuple[str, ...]) -> str:
    return f"Το ημερολόγιό μου φτάνει έως {events.LAST_DAY:%d/%m/%Y} και τις ημερομηνίες τις διάβασα στις {events.READ_ON:%d/%m/%Y}. Μπορεί να αλλάξουν." if kinds else ""


def calendar(ctx: Ctx) -> Section:
    """«πότε έχει Fed;»: the next dates of what was asked."""
    now = utcnow()
    kinds = tuple(k for k, cue in ASKED if nlu.says(ctx.plan.tokens, cue)) or ("fed", "ecb")  # «πότε ανακοινώνονται τα επιτόκια;»
    found = events.upcoming(now, 400, kinds)
    links = [("Ημερήσια Σύνοψη", "/"), ("Ειδήσεις", "/news")]
    if not found:
        return Section(f"Δεν έχω επόμενη ημερομηνία. {_ends(kinds)}", links, ["Τι ειδήσεις υπάρχουν;"], [CALENDAR])
    lines = []
    for k in kinds:
        own = [e for e in found if e.kind == k][:3]
        if not own:
            lines.append(f"{events.KINDS[k]['title']}: δεν έχω επόμενη ημερομηνία.")
            continue
        lines.append(f"{events.KINDS[k]['title']}: {events.day_word(own[0].at, now)} στις {own[0].at.astimezone(ATHENS):%H:%M} ώρα Ελλάδας." + (" Μετά: " + ", ".join(f"{e.at.astimezone(ATHENS):%d/%m/%Y}" for e in own[1:]) + "." if len(own) > 1 else ""))
        lines.append(events.KINDS[k]["text"])
    return Section("\n".join([*lines, _ends(kinds)]), links, ["Τι έρχεται αυτή την εβδομάδα;", "Πώς πάει η αγορά;"], [CALENDAR])


def ahead(ctx: Ctx) -> Section:
    """«τι πρέπει να προσέξω αυτή την εβδομάδα;»: the calendar, the reminders and what already asks for care."""
    now = utcnow()
    page = digest.build(ctx.db, ctx.user, now)
    a = page["ahead"]
    lines = [f"Οι επόμενες {a['days']} ημέρες:"]
    lines += [f"• {e['title']}: {e['when']}. {e['text']}" for e in a["events"]]
    lines += [f"• Υπενθύμισή σου {when(r['due_at'])}: {r['text']}" for r in a["reminders"][:5]]
    if len(lines) == 1:
        lines = [f"Τις επόμενες {a['days']} ημέρες δεν έχω καμία μεγάλη ανακοίνωση στο ημερολόγιο." if a["known"] else _ends(("fed",))]
        if a["next"]:
            lines.append(f"Η επόμενη: {a['next']['title']}, {a['next']['when']}.")
    must = [t for t in page["top"] if t["level"] in ("urgent", "important") and t["area"] != "reminder"]
    if must:
        lines += ["Και από τώρα θέλουν προσοχή:", *(f"• {t['title'].rstrip('.')}." for t in must[:4])]
    return Section("\n".join(lines), [("Ημερήσια Σύνοψη", "/"), BELL], ["Πότε έχει Fed;", "Πού είναι τα stop μου;"], [CALENDAR, "Ημερήσια Σύνοψη"], True)


# ---------------------------------------------------------------- the owner's past


def months(ctx: Ctx) -> Section:
    rows = an._summary(ctx)["realized_by_month"]  # noqa: SLF001
    if not rows:
        return Section("Δεν έχεις γραμμένη καμία πώληση, άρα κανένας μήνας δεν έχει κλεισμένο αποτέλεσμα ακόμα.", [("Κέρδη / Ζημιές", "/pnl")], ["Πώς πάει το χαρτοφυλάκιό μου;"], an.MINE, True)
    worst = nlu.says(ctx.plan.tokens, "χειροτεροσ|χειροτερο|κακοσ")
    rows = sorted(rows, key=lambda r: float(r["pnl_eur"]), reverse=not worst)
    name = lambda m: f"{MONTH_EL[int(m[5:]) - 1]} {m[:4]}"  # noqa: E731
    lines = [f"{'Ο χειρότερος' if worst else 'Ο καλύτερος'} μήνας σου ήταν ο {name(rows[0]['month'])}: {an.signed(rows[0]['pnl_eur'])} από πωλήσεις."]
    if len(rows) > 1:
        lines.append("Με τη σειρά: " + " · ".join(f"{name(r['month'])} {an.signed(r['pnl_eur'])}" for r in rows[:6]) + ".")
    lines.append(f"Μετράνε μόνο οι πωλήσεις που έκανες, {'από έναν μήνα' if len(rows) == 1 else f'από {len(rows)} μήνες'}. Όσα έχεις ακόμα δεν μπαίνουν εδώ.")
    return Section("\n".join(lines), [("Κέρδη / Ζημιές", "/pnl")], ["Ποια ήταν η καλύτερη πώλησή μου;"], an.MINE, True)


def best_sale(ctx: Ctx) -> Section:
    rows = an._summary(ctx)["realized_events"]  # noqa: SLF001
    if not rows:
        return Section("Δεν έχεις γραμμένη καμία πώληση ακόμα.", [an.FOLIO], ["Πώς πάει το χαρτοφυλάκιό μου;"], an.MINE, True)
    worst = nlu.says(ctx.plan.tokens, "χειροτερη|χειροτερεσ")
    rows = sorted(rows, key=lambda r: float(r["pnl_eur"]), reverse=not worst)

    def line(r: dict[str, Any]) -> str:
        cost = float(r["cost_eur"] or 0)
        return f"{r['symbol']} στις {r['at'].astimezone(ATHENS):%d/%m/%Y}, {an.signed(r['pnl_eur'])}" + (f" ({pct(float(r['pnl_eur']) / cost * 100)})" if cost else "")

    lines = [f"Η {'χειρότερη' if worst else 'καλύτερη'} σου πώληση: {line(rows[0])}."]
    if len(rows) > 1:
        lines.append("Μετά: " + " · ".join(line(r) for r in rows[1:4]) + ".")
    return Section("\n".join(lines), [("Κέρδη / Ζημιές", "/pnl")], ["Ποιος μήνας μου ήταν ο καλύτερος;"], an.MINE, True)


def saved(ctx: Ctx) -> Section:
    """«πόσα έβαλα στην άκρη;»: from the real months the owner wrote down, never from the plan."""
    links = [("Οικονομικό Προφίλ", "/finance")]
    rows = actuals.overview(ctx.db, ctx.user)
    done = [m for m in rows["months"] if m["left"] is not None]
    t = list(ctx.plan.tokens)
    label, since, until = an._stretch(t)  # noqa: SLF001
    if nlu.says(t, "προηγουμενο|προηγουμενοσ|περασμενο|περασμενοσ|τελευταιο μηνα|μηνασ"):
        label, since, until = "", month_start_utc(rows["last"]), month_start_utc(rows["current"])
    if since is not None and not nlu.says(t, "εβδομαδα|βδομαδα|χθεσ|χτεσ|σημερα"):
        first, end = month_key(since), month_key(until - timedelta(days=1)) if until else rows["current"]
        wanted = [m for m in done if first <= m["month"] <= end]
        if first == end:
            name = f"{MONTH_EL[int(first[5:]) - 1]} {first[:4]}"
            if wanted:
                return Section(f"{name}: από όσα μπήκαν περίσσεψαν {eur(wanted[0]['left'])}." + (" Ο μήνας τρέχει ακόμα." if wanted[0]["running"] else ""), links, ["Πόσο αποθεματικό έχω;"], ["Οι μήνες που έγραψες"], True)
            return Section(f"Δεν έχεις συμπληρώσει τα πραγματικά έσοδα και έξοδα για {MONTH_OF[int(first[5:]) - 1]} του {first[:4]}, οπότε δεν το ξέρω. Γράψ' τα στο Οικονομικό Προφίλ.", links, ["Πόσο αποθεματικό έχω;"], ["Οι μήνες που έγραψες"], True)
        if not wanted:
            return Section(f"{label} δεν έχεις γράψει κάποιον ολόκληρο μήνα με πραγματικά έσοδα και έξοδα, οπότε δεν το ξέρω.", links, ["Πόσο αποθεματικό έχω;"], ["Οι μήνες που έγραψες"], True)
        total = sum(Decimal(m["left"]) for m in wanted)
        return Section(f"{label}, σε {count(len(wanted), 'μήνα', 'μήνες')} που έγραψες, περίσσεψαν συνολικά {eur(total)}.", links, ["Πόσο αποθεματικό έχω;"], ["Οι μήνες που έγραψες"], True)
    if not done:
        return Section("Δεν έχεις γράψει ακόμα κάποιον ολόκληρο μήνα με πραγματικά έσοδα και έξοδα, οπότε δεν το ξέρω.", links, ["Πόσο αποθεματικό έχω;"], ["Οι μήνες που έγραψες"], True)
    total = sum(Decimal(m["left"]) for m in done)
    return Section(f"Σε {count(len(done), 'μήνα', 'μήνες')} που έγραψες περίσσεψαν συνολικά {eur(total)}.", links, ["Πόσο αποθεματικό έχω;"], ["Οι μήνες που έγραψες"], True)


def broke(ctx: Ctx) -> Section:
    """How often a trailing stop broke, from the messages that were sent (kept for 180 days)."""
    rows = ctx.db.execute(select(Notification.title, Notification.created_at).where(Notification.user_id == ctx.user.id, Notification.dedup_key.like("guard:broken:%")).order_by(Notification.id.desc())).all()
    since = ctx.db.scalar(select(func.min(Notification.created_at)).where(Notification.user_id == ctx.user.id))
    src = ["Οι ειδοποιήσεις σου (μόνο στις δικές σου συσκευές)", *an.MINE]
    # What is broken now may have broken before the first message was kept.
    now = [x["symbol"] for x in digest.build(ctx.db, ctx.user)["coins"] if x["stop_broken"]]
    still = f"\nΑυτή τη στιγμή είναι κάτω από το stop {'το' if len(now) == 1 else 'τα'}: {', '.join(now)}." if now else ""
    if not rows:
        return Section("Δεν έχει σταλεί καμία ειδοποίηση για σπασμένο stop" + (f" από τις {since.astimezone(ATHENS):%d/%m/%Y}, όσο πίσω φτάνουν οι ειδοποιήσεις." if since else ".") + still, [an.GUARD], ["Πού είναι τα stop μου;"], src, True)
    lines = [f"Έσπασε {count(len(rows), 'φορά', 'φορές')} (κρατάω ειδοποιήσεις έως 180 ημέρες πίσω):", *(f"• {at.astimezone(ATHENS):%d/%m/%Y}: {title.rstrip('.')}." for title, at in rows[:5])]
    return Section("\n".join(lines) + still, [an.GUARD, ("Ειδοποιήσεις", "/notifications")], ["Πού είναι τα stop μου;"], src, True)


# ---------------------------------------------------------------- the market's trend and strength


def trend_days(ctx: Ctx) -> Section:
    """For how long Bitcoin has been on this side of its EMA200, from daily closes."""
    links = [("Κέντρο Έρευνας", "/research")]
    if ctx.plan.coins and ctx.plan.coins != ["BTC"]:
        return Section("Τις μέρες τις μετράω μόνο για το Bitcoin, γιατί από αυτό εξαρτάται ο κανόνας. Για άλλο νόμισμα δες το γράφημά του.", links, ["Πόσες μέρες είμαστε κάτω από τον μέσο όρο των 200 ημερών;"], [])
    end = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    fetch = history.binance_source(ctx.live.binance)
    candles = history.safe(lambda: fetch("BTCUSDT", "1d", end - timedelta(days=900), end)) if ctx.live.binance is not None else None
    days = sorted(rule.regime_by_day(candles or []).items())
    if not days:
        s = sk.btc_trend(ctx)
        s.text = "Δεν ήρθε τώρα το ιστορικό του Bitcoin, οπότε δεν μπορώ να μετρήσω ημέρες.\n" + s.text
        return s
    up = days[-1][1]
    n = next((i for i, (_, state) in enumerate(reversed(days)) if state != up), None)
    side = "πάνω από" if up else "κάτω από"
    if n is None:
        text = f"Το Bitcoin κλείνει {side} τον μέσο όρο των 200 ημερών όλες τις {len(days)} ημέρες που μέτρησα."
    else:
        first = days[-n][0]
        text = f"Το Bitcoin κλείνει {side} τον μέσο όρο των 200 ημερών {'εδώ και ' + count(n, 'ημέρα', 'ημέρες') if n > 1 else 'από χθες'}, από τις {first:%d/%m/%Y}."
    spells: list[int] = []
    for i, (_, state) in enumerate(days):
        if i and state == days[i - 1][1]:
            spells[-1] += 1
        else:
            spells.append(1)
    past = [x for x, s in list(zip(spells, _sides(days), strict=True))[1:-1] if s == up]  # the first one began before the count
    if len(past) >= 3:
        text += f"\nΣτις {len(past)} προηγούμενες φορές από τις {days[0][0]:%d/%m/%Y} η πιο μεγάλη κράτησε {count(max(past), 'ημέρα', 'ημέρες')} και οι μισές έως {count(sorted(past)[(len(past) - 1) // 2], 'ημέρα', 'ημέρες')}. Αυτό δεν λέει πότε θα τελειώσει η τωρινή."
    text += "\nΘα σου έρθει ειδοποίηση την ημέρα που θα αλλάξει."
    return Section(text, links, ["Πόσο πρέπει να ανέβει το Bitcoin για να βγουν σήματα;"], ["Binance (ημερήσια κλεισίματα)"])


def _sides(days: list[tuple[Any, bool]]) -> list[bool]:
    return [s for i, (_, s) in enumerate(days) if not i or s != days[i - 1][1]]


def trend_told(ctx: Ctx) -> Section:
    s = sk.btc_trend(ctx)
    return Section("Γίνεται ήδη μόνο του: την ημέρα που το Bitcoin θα κλείσει από την άλλη πλευρά του μέσου όρου των 200 ημερών σου έρχεται ειδοποίηση. Δεν χρειάζεται να ρυθμίσεις κάτι.\n" + s.text.split("\n")[0], [("Ειδοποιήσεις", "/notifications"), *s.links[:1]], ["Πόσες μέρες είμαστε κάτω από τον μέσο όρο των 200 ημερών;"], s.sources)


def stronger(ctx: Ctx) -> Section:
    """Which coins did better than Bitcoin, out of those that passed the safety filters."""
    if ctx.cycle is None:
        return sk._no_cycle()  # noqa: SLF001
    t = ctx.plan.tokens
    key, label = (("change_24h_pct", "σε 24 ώρες") if nlu.says(t, "σημερα|24ωρο|χθεσ|χτεσ") else ("change_30d_pct", "σε 30 ημέρες") if nlu.says(t, "μηνα|μηνασ|30") else ("change_7d_pct", "σε 7 ημέρες"))

    def of(a: Any) -> float | None:
        return (a.technical or {}).get(key) if key == "change_30d_pct" else getattr(a, key)

    btc = ctx.asset("BTC")
    base = of(btc) if btc else None
    fall = nlu.says(t, "πτωση|επεσε|επεσαν|πεφτει|πεφτουν")
    if fall and base is not None and base >= 0 and key == "change_7d_pct" and btc is not None and ((btc.technical or {}).get("change_30d_pct") or 0) < 0:
        key, label = "change_30d_pct", "σε 30 ημέρες"  # it rose this week: the fall that was asked about is the month's
        base = of(btc)
    links = [("Κέντρο Έρευνας", "/research")]
    if base is None:
        return Section("Δεν ξέρω πόσο κινήθηκε το Bitcoin στην τελευταία σάρωση, οπότε δεν μπορώ να συγκρίνω.", links, ["Πώς πάει η αγορά;"], ["Σάρωση"])
    pool = [a for a in ctx.rows if a.stage != "filtered" and a.symbol != "BTC" and of(a) is not None]
    better = sorted((a for a in pool if (of(a) or 0) > base), key=lambda a: -(of(a) or 0))
    head = f"Το Bitcoin έκανε {pct(base)} {label}. "
    if not better:
        return Section(head + f"Κανένα από τα {len(pool)} νομίσματα που πέρασαν τα φίλτρα δεν πήγε καλύτερα (σάρωση {ctx.scan_age}).", links, ["Πώς πάει η αγορά;"], ["Σάρωση"])
    lines = [head + f"Καλύτερα πήγαν {len(better)} από τα {len(pool)} που πέρασαν τα φίλτρα (σάρωση {ctx.scan_age}):"]
    lines += [f"{i}. {a.symbol} ({a.name}): {pct(of(a) or 0)}" + (" ⚠ υψηλό ρίσκο" if a.status == "HIGH RISK" else "") for i, a in enumerate(better[:6], 1)]
    lines.append("Δείχνει τι έγινε, όχι τι θα γίνει: όποιο άντεξε μέχρι τώρα μπορεί να πέσει τελευταίο.")
    return Section("\n".join(lines), links, [f"Πες μου για το {better[0].symbol}", "Ποια έχουν το καλύτερο σκορ;"], ["Σάρωση"])


def team(ctx: Ctx) -> Section:
    s = ctx.plan.coins[0] if ctx.plan.coins else None
    return Section("Για τις ομάδες δεν έχω στοιχεία: δεν υπάρχει δωρεάν πηγή που να λέει με σιγουριά ποιοι είναι πίσω από κάθε έργο, και δεν θα το μαντέψω.\nΑυτό που μετράω είναι η δουλειά που φαίνεται: πόσο συχνά αλλάζει ο κώδικας στο GitHub και πόσα χρήματα είναι κλειδωμένα στο έργο.",
                   [("Κέντρο Έρευνας", "/research")], [f"Τι κάνει το {s} και ποια είναι τα θεμελιώδη του;" if s else "Ποια έχουν το καλύτερο σκορ;"], [])


# ---------------------------------------------------------------- the conversation


def talk(ctx: Ctx) -> Section:
    """The owner's last questions. Private: they may hold anything."""
    rows = list(ctx.db.scalars(select(AgentMessage).where(AgentMessage.role == "user").order_by(AgentMessage.id.desc()).limit(200)))
    label, since, until = an._stretch(list(ctx.plan.tokens))  # noqa: SLF001
    named = since is not None
    rows = [m for m in rows if m.text and (not named or (since and m.created_at >= since and (until is None or m.created_at < until)))]
    if not rows:
        return Section(f"{label} δεν με ρώτησες κάτι." if named else "Αυτή είναι η πρώτη σου ερώτηση.", [], ["Τι νέα;"], ["Η κουβέντα μας (μόνο στις δικές σου συσκευές)"], True)
    shown = rows[:6][::-1]
    head = f"{label} με ρώτησες" if named else "Οι τελευταίες σου ερωτήσεις"
    lines = [f"{head}{f' ({len(shown)} από {len(rows)})' if named and len(rows) > len(shown) else ''}:", *(f"• {m.created_at.astimezone(ATHENS):%d/%m %H:%M}: «{m.text[:140]}{'…' if len(m.text) > 140 else ''}»" for m in shown)]
    lines.append("Όλη η κουβέντα είναι εδώ πάνω.")
    return Section("\n".join(lines), [], ["Τι άλλαξε από χθες;", "Τι νέα;"], ["Η κουβέντα μας (μόνο στις δικές σου συσκευές)"], True)


def one_line(ctx: Ctx) -> Section:
    s = port.summary(ctx.db, ctx.user, record_snapshot=False)
    t = s["totals"]
    page = digest.build(ctx.db, ctx.user)
    must = [x for x in page["top"] if x["level"] in ("urgent", "important")]
    if not s["holdings"]:
        mine = "Δεν έχεις ανοιχτές αγορές"
    elif t["unrealized_eur"] is None:
        mine = "Το αποτέλεσμά σου δεν βγαίνει τώρα, λείπει τιμή ή χρέωση"
    else:
        cost = float(t["cost_eur"] or 0)
        mine = f"Είσαι {an.signed(t['unrealized_eur'])}" + (f" ({pct(float(t['unrealized_eur']) / cost * 100)})" if cost else "") + " σε όσα έχεις"
    first = must[0]["title"].rstrip(".") if must else ""
    then = f"και πρώτο θέλει προσοχή {'το ' if re.match(r'[A-Z0-9]+: ', first) else 'αυτό: '}{first}" if must else "και ό,τι θέλει προσοχή το έχεις κλείσει από τη Σύνοψη" if digest.closed_el(page) else "και τίποτα δεν χρειάζεται κάτι από εσένα τώρα"
    return Section(f"{mine}, {then}.", [("Ημερήσια Σύνοψη", "/"), an.FOLIO], ["Τι νέα;", "Τι να κάνω σήμερα;"], an.MINE, True)


def note(ctx: Ctx) -> Section:
    return Section("Δεν γράφω εγώ στις εγγραφές σου. Για μια απόφαση ή έναν φόβο που θέλεις να θυμάσαι, γράψ' το στο Ημερολόγιο αποφάσεων: εκεί σου δείχνω μετά τι έγινε. Αν θέλεις να σου έρθει μήνυμα, πες μου «θύμισέ μου αύριο να …».",
                   [("Ημερολόγιο αποφάσεων", "/journal"), BELL], ["Τι έμαθα από τα λάθη μου;"], [], True)


an.OWN_PARTS.update({"sale": sale, "months": months, "best_sale": best_sale, "saved": saved})
an.TELLS.update({
    "remind": remind, "reminders": my_reminders, "events": calendar, "ahead": ahead, "broke": broke, "trend_days": trend_days, "trend_told": trend_told,
    "stronger": stronger, "team": team, "talk": talk, "one_line": one_line, "note": note,
})  # fmt: skip
