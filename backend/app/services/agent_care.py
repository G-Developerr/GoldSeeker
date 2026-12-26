# ruff: noqa: E501
"""The assistant's answers of 0.33: the tax from 2027, the papers of the purchases, the monthly plan, the 24-hour wait
and the read-only connection with Revolut X. It explains and counts; it never buys, sells, connects or files anything.
"""

from __future__ import annotations

from decimal import Decimal

from app.core.db import utcnow
from app.core.timeutil import athens_local
from app.services import agent_answers as an
from app.services import agent_nlu as nlu
from app.services import cooling, monthly_plan, presell, proofs, revolut_link, tax
from app.services.agent_skills import Ctx, Section, count, eur, pct, plain_pct, when

TAX = ("Φόρος & αποδεικτικά", "/tax")
PLAN = ("Μηνιαίο πλάνο", "/plan")
CHECK = ("Πριν αγοράσεις", "/check")
LINK = ("Σύνδεση με Revolut X", "/portfolio#revolut")
LAW = [f"{tax.LAW[0].upper()}{tax.LAW[1:]}"]
NOT_ADVICE = "Είναι εκτίμηση από τις κινήσεις που έχεις γράψει, όχι φορολογική συμβουλή. Επιβεβαίωσέ την με τον λογιστή σου."
RULE = (f"Από 1/1/{tax.START_YEAR} το καθαρό κέρδος από πωλήσεις κρυπτονομισμάτων φορολογείται με {int(tax.RATE * 100)}%. Έως {eur(tax.FREE)} τον χρόνο δεν πληρώνεις τίποτα· "
        "αν τα περάσεις, φορολογείται όλο το κέρδος και όχι μόνο το παραπάνω. Μετράει η ημέρα που πουλάς, όχι η ημέρα που αγόρασες.")  # fmt: skip


LOSS = "χασω|εχασα|εχασεσ|ζημια|ζημιεσ|χανω|χασαμε"
NOT_COINS = "μετοχη|μετοχεσ|μετοχων|ομολογα|ομολογο|ακινητο|ακινητα|ακινητων|σπιτι|αυτοκινητο|στοιχημα|τζοκερ|λοταρια"


def _part(ctx: Ctx) -> Decimal | None:
    """How much of the coin the question is about. «θα πληρώσω 10% φόρο;» speaks of the tax, not of a part of the coin."""
    t = ctx.plan.tokens
    if nlu.says(t, "μισα|μισο|μισεσ"):
        return Decimal(50)
    said = [Decimal(str(x.number)) for i, x in enumerate(t) if x.unit == "%" and x.number and not (x.number == int(tax.RATE * 100) and any(y.folded.startswith("φορ") for y in t[max(0, i - 2) : i + 3]))]
    return said[0] if said and 0 < said[0] <= 100 else None


def tax_of(ctx: Ctx) -> Section:
    """«πόσο φόρο θα πληρώσω;», and with a coin in it «αν πουλήσω το SOL πόσο φόρο θα έχω;»."""
    t = ctx.plan.tokens
    ask = ["Τι αποδεικτικά χρειάζομαι;", "Φορολογείται η ανταλλαγή νομισμάτων;", "Βγάλε κατάσταση για τον λογιστή"]
    typed = ctx.plan.amount_eur is not None or ctx.plan.quantity is not None  # the owner's numbers stay on this computer
    if ctx.plan.coins and nlu.says(t, "πουλησω|πουλαω|πουλουσα|πουλαγα|ρευστοποιησω|πωληση"):
        s = ctx.plan.coins[0]
        try:
            much = _part(ctx) or Decimal(100)
            r = presell.check(ctx.db, ctx.user, s, **({"amount_eur": Decimal(str(ctx.plan.amount_eur))} if ctx.plan.amount_eur else {"percent": much}))
        except presell.PresellError as e:
            return Section(f"{e}.\n{RULE}", [TAX], ask, LAW, True)
        said = [x["text"] for x in tax.words(r["tax"])] or (["Δεν ξέρω τι θα σου μείνει από την πώληση, άρα ούτε τον φόρο."] if r["net_eur"] is None else ["Ο φόρος της χρονιάς δεν αλλάζει."])
        part = f"όλο το {s}" if r["everything"] else f"{plain_pct(r['share_pct'], 0)} του {s} σου"
        return Section("\n".join([f"Αν πουλήσεις {part} στην τελευταία τιμή που ξέρω:", *said, NOT_ADVICE]), [("Πριν πουλήσεις", f"/check?sell={s}"), TAX], ask, [*LAW, *an.MINE], True)
    if nlu.says(t, "staking|στεικινγκ|τοκουσ|τοκοι|airdrop|airdrops|εξορυξη|mining|nft|nfts|δωρεα|κληρονομια") or any(u.startswith("airdrop") for u in ctx.plan.unknown):
        return Section(f"Για αυτό υπάρχουν άλλοι κανόνες και δεν θα τους μαντέψω: ρώτα τον λογιστή σου. Εγώ υπολογίζω μόνο αγορές και πωλήσεις.\n{RULE}", [TAX], ask, LAW, typed)
    if nlu.says(t, NOT_COINS):
        return Section(f"Ξέρω μόνο τον κανόνα για τα κρυπτονομίσματα. Για οτιδήποτε άλλο ρώτα τον λογιστή σου.\n{RULE}", [TAX], ask, LAW, True)
    lost = nlu.says(t, LOSS)
    older = [x.folded for x in t if x.folded.isdigit() and 2009 <= int(x.folded) < tax.START_YEAR]
    if older:
        return Section(f"Πωλήσεις του {older[0]} δεν πιάνονται από αυτόν τον κανόνα. Για παλιότερα κέρδη υπάρχει δήλωση χωρίς πρόστιμα έως {tax.AMNESTY}: ρώτα τον λογιστή σου.\n{RULE}\n{NOT_ADVICE}", [TAX, ("Ετήσια κατάσταση", "/statement")], ask, LAW, True)
    if nlu.says(t, "κρατησω|κραταω|κρατω|κραταμε", "δεν πουλησω|πουλαω|πουλαμε", "χωρισ να πουλησω|πουλαω"):
        return Section(f"Όσο κρατάς ένα νόμισμα δεν υπάρχει φόρος από αυτόν τον κανόνα, όσο κι αν ανέβει. Μετράει όταν πουλήσεις σε ευρώ ή πληρώσεις κάτι με αυτό.\n{RULE}\n{NOT_ADVICE}", [TAX], ask, LAW, typed)
    if ctx.plan.amount_eur and not lost and not nlu.says(t, "απεχω|απεχουμε|500"):
        net = Decimal(str(ctx.plan.amount_eur))
        said = f"Για καθαρό κέρδος {eur(net)} σε έναν χρόνο ο φόρος είναι περίπου {eur(tax.due(net))} και σου μένουν {eur(net - tax.due(net))}." if net > tax.FREE else f"Για καθαρό κέρδος {eur(net)} σε έναν χρόνο δεν πληρώνεις φόρο: είναι έως το όριο των {eur(tax.FREE)}."
        return Section(f"{said} Αυτό ισχύει αν είναι όλο το κέρδος της χρονιάς.\n{RULE}\n{NOT_ADVICE}", [TAX], ask, LAW, True)
    v = tax.build(ctx.db, ctx.user)
    lines = [RULE]
    if lost:
        lines.append(f"Με ζημιά δεν πληρώνεις φόρο. Ζημιά πάνω από {eur(tax.FREE)} μειώνει τα κέρδη των επόμενων {tax.CARRY_YEARS} ετών.")
    if not v["started"]:
        lines.append(f"Πωλήσεις του {tax.START_YEAR - 1} δεν πιάνονται από αυτόν τον κανόνα. Για παλιότερα κέρδη υπάρχει δήλωση χωρίς πρόστιμα έως {tax.AMNESTY}: ρώτα τον λογιστή σου.")
    elif not v["sales"]:
        lines.append(f"Το {v['year']} δεν έχεις γράψει πώληση, άρα ούτε φόρο ως τώρα.")
    else:
        lines.append(f"Το {v['year']} είσαι {an.signed(v['gain_eur'])} από πωλήσεις." + (f" Απομένουν {eur(v['room_eur'])} ως το όριο." if v["state"] != "over" else f" Ο φόρος ως τώρα είναι περίπου {eur(v['tax_eur'])}."))
        if v["without_papers"]["differs"]:
            lines.append(f"Με όσες αγορές έχουν αποδεικτικό στον φάκελο ο φόρος θα έβγαινε {eur(v['without_papers']['tax_eur'])}: αγορά που δεν αποδεικνύεται μετράει σαν να κόστισε μηδέν.")
    return Section("\n".join([*lines, NOT_ADVICE]), [TAX, ("Ετήσια κατάσταση", "/statement")], ask, [*LAW, *an.MINE], True)


def swap(ctx: Ctx) -> Section:
    text = ("Ναι, η ανταλλαγή ενός κρυπτονομίσματος με άλλο μετράει σαν πώληση στην αξία εκείνης της ώρας." if tax.SWAPS_TAXED else
            "Όχι τη στιγμή της ανταλλαγής: το νέο νόμισμα παίρνει το κόστος του παλιού, και ο φόρος βγαίνει όταν πουλήσεις σε ευρώ.")
    return Section(f"{text} Γράψε και τις δύο κινήσεις: πρώτα την πώληση του παλιού, μετά την αγορά του νέου με την ίδια ώρα και το κουτάκι «Το πλήρωσα με άλλο νόμισμα». Έτσι βγαίνει σωστά το κόστος.\n{NOT_ADVICE}", [TAX], ["Πόσο φόρο θα πληρώσω;", "Τι αποδεικτικά χρειάζομαι;"], LAW)


def papers(ctx: Ctx) -> Section:
    v = proofs.view(ctx.db, ctx.user)
    without = sum(not b["covered"] for b in v["buys"])
    lines = ["Για κάθε αγορά κράτα κάτι που δείχνει ημερομηνία, ποσότητα και τι πλήρωσες μαζί με τη χρέωση: το statement της πλατφόρμας (PDF ή CSV) και την κίνηση της τράπεζας ή της κάρτας.",
             f"Από το {tax.START_YEAR} αγορά που δεν αποδεικνύεται μετράει σαν να κόστισε μηδέν, άρα φορολογείται όλο το ποσό της πώλησης."]  # fmt: skip
    if v["buys"]:
        lines.append("Όλες οι αγορές σου έχουν αποδεικτικό στον φάκελο." if not without else f"{count(without, 'αγορά σου δεν έχει', 'αγορές σου δεν έχουν')} ακόμα αποδεικτικό στον φάκελο.")
    lines.append("Στη σελίδα «Φόρος & αποδεικτικά» τα ανεβάζεις κρυπτογραφημένα και τα κατεβάζεις όλα μαζί για τον λογιστή. Αν ένα χαρτί αρκεί, το κρίνει εκείνος.")
    return Section("\n".join(lines), [TAX], ["Πόσο φόρο θα πληρώσω;", "Βγάλε κατάσταση για τον λογιστή"], an.MINE, True)


def plan(ctx: Ctx) -> Section:
    v = monthly_plan.view(ctx.db, ctx.user)
    s, p = v["study"], v["plan"]
    past = (f"Στο παρελθόν (μισά Bitcoin, μισά Ethereum, {monthly_plan.thousands(s['starts'])} ημέρες έναρξης από το 2018), οι 12 μηνιαίες δόσεις κέρδισαν την αγορά με τη μία μόνο στο {s['beats_pct']}% των περιπτώσεων. "
            f"Στη χειρότερη χρονιά όμως έχασαν {plain_pct(-s['monthly']['worst_pct'], 0)} αντί για {plain_pct(-s['once']['worst_pct'], 0)}. Μικραίνουν τη ζημιά, δεν υπόσχονται κέρδος.")  # fmt: skip
    ask = ["Πόσα μπορώ να βάλω;", "Νικάμε τη σταθερή μηνιαία αγορά;"]
    src = ["Το πλάνο και τα όριά σου (μόνο στις δικές σου συσκευές)", "Binance (ημερήσιες τιμές)"]
    if p is None:
        return Section(f"Δεν έχεις φτιάξει μηνιαίο πλάνο. Διαλέγεις σταθερό ποσό για Bitcoin και Ethereum και ημέρα του μήνα, και σου θυμίζω. Δεν αγοράζω εγώ.\n{past}", [PLAN], ask, src, True)
    n = p["now"]
    lines = [f"Το πλάνο σου: {eur(p['monthly_eur'])} κάθε μήνα, {p['btc_pct']}% Bitcoin και {100 - p['btc_pct']}% Ethereum, στις {p['day']} του μήνα." + ("" if p["active"] else " Είναι σε παύση.")]
    if n["stopped"]:
        lines.append(f"Τώρα δεν χωράει αγορά: {'. '.join(x.rstrip('.') for x in n['stopped'])}.")
    elif n["done"]:
        lines.append("Η αγορά αυτού του μήνα έγινε.")
    elif Decimal(n["fits_eur"]) > 0:
        lines.append("Με τα σημερινά όρια χωράνε " + " και ".join(f"{eur(x['fits_eur'])} {x['symbol']}" for x in n["parts"] if Decimal(x["fits_eur"]) > 0) + ".")
        lines += [f"{x['symbol']}: {'. '.join(w.rstrip('.') for w in x['why'])}." for x in n["parts"] if x["why"]]
    else:
        lines.append("Με τα σημερινά όρια δεν χωράει αγορά. " + " ".join(f"{x['symbol']}: {'. '.join(w.rstrip('.') for w in x['why'])}." for x in n["parts"] if x["why"]))
    if p["next_at"]:
        lines.append(f"Επόμενη υπενθύμιση: {athens_local(p['next_at']):%d/%m/%Y}.")
    lines.append(past)
    return Section("\n".join(lines), [PLAN], ask, src, True)


def patience(ctx: Ctx) -> Section:
    now = utcnow()
    v = cooling.view(ctx.db, ctx.user, now)
    s = v["study"]
    waiting = [w for w in v["items"] if w["status"] == "waiting"]
    lines = []
    if waiting:
        lines.append("Περιμένεις για " + ", ".join(f"{w['symbol']} (έως {when(w['until'])})" for w in waiting) + ".")
    if v["measured"]:
        lines.append(f"Από {count(v['measured'], 'αναμονή', 'αναμονές')} που μέτρησα, η τιμή ήταν χαμηλότερη μετά σε {v['cheaper']} και υψηλότερη σε {v['dearer']}. Κατά μέσο όρο {pct(v['mean_pct'])}.")
        if v["measured"] < 20:
            lines.append("Το δείγμα είναι μικρό για συμπέρασμα.")
    elif not waiting:
        lines.append("Δεν έχεις κάνει ακόμα αναμονή. Όταν ένα νόμισμα έχει ήδη ανέβει απότομα, το «Πριν αγοράσεις» σου προτείνει να περιμένεις 24 ώρες.")
    lines.append(f"Σε {monthly_plan.thousands(s['events'])} απότομες ανόδους {s['coins']} νομισμάτων από το 2018, την επόμενη μέρα η τιμή ήταν χαμηλότερη στο {s['cheaper_pct']}%. "
                 f"Η διαφορά είναι μικρή (διάμεσος {pct(s['median_pct'])}) και κάποιες φορές χάθηκε μεγάλη άνοδος. Είναι φρένο στη βιασύνη, όχι τρόπος να βρεις καλύτερη τιμή.")
    return Section("\n".join(lines), [CHECK], ["Πόσα μπορώ να βάλω;", "Τι είναι το FOMO;"], ["Οι αναμονές σου (μόνο στις δικές σου συσκευές)", "Binance (ωριαίες τιμές)"], True)


def connection(ctx: Ctx) -> Section:
    v = revolut_link.view(ctx.db)
    if v["linked"]:
        lines = ["Το Revolut X είναι συνδεδεμένο, μόνο για ανάγνωση." + (f" Το διάβασα τελευταία φορά {when(v['last_ok_at'])}." if v["last_ok_at"] else "")]
        if v["error"]:
            lines.append(f"Τώρα έχει πρόβλημα: {v['error']}")
        if v["waiting"]:
            lines.append(f"{count(v['waiting'], 'κίνηση περιμένει', 'κινήσεις περιμένουν')} το ναι σου στο Χαρτοφυλάκιο.")
        lines.append("Οι σίγουρες κινήσεις μπαίνουν μόνες τους." if v["auto"] else "Καμία κίνηση δεν μπαίνει χωρίς να τη διαλέξεις.")
    else:
        lines = ["Ναι, το Revolut X συνδέεται μόνο για ανάγνωση, με κλειδί που φτιάχνεις στο Revolut X. Οι αγορές και οι πωλήσεις σου έρχονται χωρίς να τις γράφεις.",
                 "Στο Χαρτοφυλάκιο, στη «Σύνδεση με Revolut X», σε πάω βήμα βήμα. Εντολή αγοράς ή πώλησης δεν μπορώ να στείλω: δεν υπάρχει τέτοιος κώδικας εδώ.",
                 "Αφορά την πλατφόρμα Revolut X, όχι τα κρυπτονομίσματα μέσα στην απλή εφαρμογή Revolut."]  # fmt: skip
    return Section("\n".join(lines), [LINK], ["Πώς περνάω τις αγορές μου από αρχείο;"], ["Οι ρυθμίσεις σου (μόνο στις δικές σου συσκευές)"], True)


an.TELLS.update({"tax": tax_of, "swap_tax": swap, "papers": papers, "plan": plan, "patience": patience, "revolut_link": connection})
