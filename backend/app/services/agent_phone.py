# ruff: noqa: E501
"""What the assistant says differently inside the phone (core/device.py). There the phone's own lock guards the data;
the account, the backups, the keys and the messages outside the app belong to the computer."""

from __future__ import annotations

from collections.abc import Callable

from app.services import agent_nlu as nlu
from app.services import agent_pages
from app.services.agent_skills import SKILLS, WINDOW_CLOSED, Ctx, Section

HIDDEN = ("/security", "/health")  # not in the phone's menu (frontend/src/components/nav.ts)
GUIDE = ["Οδηγίες της εφαρμογής"]
DEVICES = ("Κινητό & τάμπλετ", "/devices")
THERE = "\nΑυτά γίνονται στον υπολογιστή, όχι από εδώ."
ON_COMPUTER = {"2fa", "password", "recovery", "telegram", "email", "lost_2fa", "lost_password", "lost_key"}
NEW_PHONE = "Σε άλλη συσκευή ανοίγεις την ίδια διεύθυνση και σκανάρεις τον κωδικό που δείχνει ο υπολογιστής στο «Κινητό & τάμπλετ»."


def closed(ctx: Ctx) -> Section:
    """Does it work when it is closed, or when the computer is?"""
    text = ("Ο υπολογιστής δεν χρειάζεται να είναι ανοιχτός: εδώ τρέχω μόνος μου. Θέλω όμως την εφαρμογή ανοιχτή μπροστά σου, γιατί το κινητό σταματάει ό,τι κλείνει.\n"
            "Μόλις με ανοίξεις, παίρνω ό,τι νεότερο έφτιαξε ο υπολογιστής και κάνω σάρωση, αν έχουν περάσει 3 ώρες από την τελευταία.")
    return Section(text, [DEVICES], ["Πότε είναι η επόμενη σάρωση;"], GUIDE)


def devices(ctx: Ctx) -> Section:
    t = ctx.plan.tokens
    if nlu.lost_phone(t) or nlu.has(t, "2fa"):
        return _computer(ctx, "devices")
    if nlu.has(t, "ειδοποι*"):
        return Section("Στο κινητό τις βλέπεις μέσα στην εφαρμογή, μόλις την ανοίξεις. Με κλειστή εφαρμογή δεν μπορώ να στείλω τίποτα από εδώ. "
                       "Όσο είναι ανοιχτός ο υπολογιστής, μπορεί να στέλνει εκείνος με Telegram ή email, δωρεάν: ρυθμίζεται εκεί, στις «Ειδοποιήσεις».",
                       [("Ειδοποιήσεις", "/notifications")], ["Έχω ειδοποιήσεις;"], GUIDE)
    return Section("Το έχεις ήδη: τρέχω μέσα σε αυτό το κινητό με τα δεδομένα του υπολογιστή, και με κλειστό υπολογιστή.\n"
                   f"Ό,τι γράφεις εδώ φτάνει εκεί κλειδωμένο και μπαίνει μόνο αφού πεις ναι. {NEW_PHONE}", [DEVICES], ["Δουλεύεις με κλειστό υπολογιστή;"], GUIDE)


def newer(ctx: Ctx) -> Section:
    from app.api.system import APP_VERSION

    return Section(f"Τρέχει η έκδοση {APP_VERSION}. Στο κινητό η νέα έκδοση κατεβαίνει μόνη της όσο είναι ανοιχτή η εφαρμογή. Μετά σου βγάζω «Reload» πάνω δεξιά: ένα πάτημα και άνοιξε.\n"
                   "Τα δεδομένα σου μένουν όπως είναι. Στον υπολογιστή η ενημέρωση γίνεται χωριστά, με το ίδιο κουμπί.", [DEVICES], ["Δουλεύουν όλα κανονικά;"], GUIDE)


def account(ctx: Ctx) -> Section:
    return Section("Εδώ δεν έχω δικό μου κωδικό: σε φυλάει το κλείδωμα του κινητού. Κράτα το με Face ID ή κωδικό, γιατί μέσα είναι όλα τα δεδομένα σου.\n"
                   "Ό,τι ταξιδεύει προς τον υπολογιστή είναι κλειδωμένο, και το κλειδί το έχουν μόνο οι δικές σου συσκευές. Κωδικό, 2FA και ανοιχτές συνδέσεις τα βλέπεις στον υπολογιστή, στην «Ασφάλεια».\n"
                   "Και να έμπαινε κάποιος, δεν μπορεί να μεταφέρει χρήματα: η εφαρμογή δεν έχει καμία πρόσβαση στην πλατφόρμα σου.",
                   [DEVICES], ["Έχασα το κινητό, τι κάνω;", "Πού να κρατάω τα κρυπτονομίσματά μου;"], GUIDE)


def backup(ctx: Ctx) -> Section:
    return Section("Τα backups τα κάνει ο υπολογιστής, μόνος του. Εδώ έχεις ένα πλήρες αντίγραφο των δεδομένων του, για να δουλεύεις και χωρίς αυτόν.\n"
                   "Πριν μπει εκεί κάτι που έγραψες στο κινητό, κρατάει πρώτα αντίγραφο ασφαλείας. Αν έγινε το σημερινό, το βλέπεις στον υπολογιστή, στην «Ασφάλεια».", [DEVICES], ["Έχασα το κινητό, τι κάνω;"], GUIDE)


def broken_computer(ctx: Ctx) -> Section:
    return Section("Τα δεδομένα σου δεν χάθηκαν: εδώ έχεις ό,τι είχε ο υπολογιστής στο τελευταίο αντίγραφο, και δουλεύω κανονικά και χωρίς αυτόν.\n"
                   "Για να ξαναστηθούν όλα σε άλλον υπολογιστή χρειάζονται ένα backup που κράτησες έξω από αυτόν και το κλειδί ανάκτησης. "
                   "Αν δεν τα έχεις, μην πατήσεις «Αποσύνδεση» στο κινητό: είναι το μόνο αντίγραφο που έμεινε. Κατέβασε από εδώ και τις κινήσεις σου σε αρχείο, από το Χαρτοφυλάκιο.\n"
                   "Τα νομίσματά σου δεν κινδυνεύουν: είναι στην πλατφόρμα σου, όχι εδώ.", [("Χαρτοφυλάκιο", "/portfolio"), DEVICES], ["Δουλεύεις με κλειστό υπολογιστή;"], GUIDE)


TELL: dict[str, Callable[[Ctx], Section]] = {
    "broken_pc": broken_computer,
    "account": account,
    "backup": backup,
    "silent": lambda ctx: Section("Δες με τη σειρά:\n1. Στις «Ειδοποιήσεις» αν υπάρχει το μήνυμα στη λίστα.\n2. Αν ήταν ώρες ησυχίας: τότε περιμένει και έρχεται μετά.\n3. Τι έχεις διαλέξει να βγαίνει μπροστά σου.\n"
                                  "Με κλειστή εφαρμογή το κινητό δεν με αφήνει να στείλω τίποτα· τα βρίσκεις μόλις με ανοίξεις.", [("Ειδοποιήσεις", "/notifications")], ["Έχω ειδοποιήσεις;", "Κάτι χάλασε"], GUIDE, offer="broken"),
    "mute": lambda ctx: Section("Διαλέγεις εσύ: στις «Ειδοποιήσεις» κλείνεις ένα είδος και ορίζεις ώρες ησυχίας. Ισχύει μόνο για αυτό το κινητό· ο υπολογιστής έχει τις δικές του ρυθμίσεις.\n"
                                "Πρότασή μου: άφησε ανοιχτά όσα αφορούν τα νομίσματα που έχεις αγοράσει. Εκεί μετράει η ώρα.", [("Ειδοποιήσεις", "/notifications")], ["Γιατί μου έστειλες ειδοποίηση;"]),
    "rename": lambda ctx: Section("Το όνομά μου αλλάζει στον υπολογιστή: στη σελίδα μου πάτα «Ρυθμίσεις» και γράψε το. Μετά έρχεται και εδώ μόνο του.", [DEVICES], [], GUIDE),
    "ai": lambda ctx: Section("Πρόγραμμα είμαι, όχι άνθρωπος. Διαβάζω την ερώτησή σου και απαντάω με κανόνες και μετρήσεις πάνω στα δεδομένα της εφαρμογής, χωρίς γλωσσικό μοντέλο. Γι' αυτό δεν εφευρίσκω αριθμούς, αλλά μπορεί να μην καταλάβω κάτι.\n"
                              "Μοντέλο για ελεύθερη συζήτηση συνδέεται μόνο στον υπολογιστή.", [], ["Τι μπορείς να κάνεις;"]),
}  # fmt: skip


def _computer(ctx: Ctx, intent: str) -> Section:
    s = SKILLS[intent](ctx)
    return Section(s.text + THERE, s.links, s.ask, s.sources, s.private, s.offer, s.remind, s.request)


def instead(ctx: Ctx, intent: str) -> Section | None:
    """The phone's own answer, when the computer's would be wrong here."""
    about = ctx.plan.about or ""
    if intent == "health" and nlu.has(ctx.plan.tokens, *WINDOW_CLOSED):
        return closed(ctx)
    if intent == "devices":
        return devices(ctx)
    if intent == "upgrade":
        return newer(ctx)
    if intent == "howto" and about != "unread" and (about or "2fa") in ON_COMPUTER:
        return _computer(ctx, intent)
    if intent == "tell":
        if about in TELL:
            return TELL[about](ctx)
        if about in ON_COMPUTER:
            return _computer(ctx, intent)
        page = next((p for p in agent_pages.PAGES if f"where:{p.path}" == about and p.path in HIDDEN), None)
        if page:
            return Section(f"Η σελίδα «{page.label}» είναι μόνο στον υπολογιστή. {page.does}", [DEVICES], ["Τι μπορείς να κάνεις;"], GUIDE)
    return None


def links(found: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(label, href) for label, href in found if href.split("#")[0] not in HIDDEN]
