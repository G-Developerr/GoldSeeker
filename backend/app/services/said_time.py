# ruff: noqa: E501
"""The time inside the owner's words: «θύμισέ μου κάθε Δευτέρα στις 8 παρά τέταρτο να δω το ETH».

A wrong time is worse than a question. What is not understood gives no time at all, and the owner picks it.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core.db import utcnow
from app.core.timeutil import athens_local, athens_to_utc
from app.services.agent_nlu import fold

TEXT_MAX = 300
MORNING = 9  # when no hour was said
ASK = r"(?:θυμισ|θυμησ|υπενθυμ|thimis|thymis|thumis|ypenthim)\w*"
NO_SUCH_REPEAT = "Αυτή την επανάληψη δεν την έχω σε μία υπενθύμιση: υπάρχει κάθε μέρα, κάθε εβδομάδα (μία μέρα της) και κάθε μήνα"

_WEEK = ("δευτερασ?", "τριτησ?", "τεταρτησ?", "πεμπτησ?", "παρασκευησ?", "σαββατου?", "κυριακησ?")
_WEEK_MANY = ("δευτερεσ", "τριτεσ", "τεταρτεσ", "πεμπτεσ", "παρασκευεσ", "σαββατα", "κυριακεσ")
_WD = "(" + "|".join(_WEEK) + ")"
_MONTHS = ("ιανουαρι", "φεβρουαρι", "μαρτι", "απριλι", "μαι", "ιουνι", "ιουλι", "αυγουστ", "σεπτεμβρι", "οκτωβρι", "νοεμβρι", "δεκεμβρι")
_COUNT: dict[str, float] = {
    "ενα": 1, "εναν": 1, "ενασ": 1, "μια": 1, "καμια": 1, "κανενα": 1, "κανεναν": 1, "δυο": 2, "τρια": 3, "τρεισ": 3, "τεσσερα": 4, "τεσσερισ": 4,
    "πεντε": 5, "εξι": 6, "επτα": 7, "εφτα": 7, "οκτω": 8, "οχτω": 8, "εννεα": 9, "εννια": 9, "δεκα": 10, "ενδεκα": 11, "εντεκα": 11, "δωδεκα": 12,
    "δεκαπεντε": 15, "εικοσι": 20, "εικοσιπεντε": 25, "τριαντα": 30, "σαραντα": 40, "σαρανταπεντε": 45, "πενηντα": 50, "εξηντα": 60,
    "μιση": 0.5, "μισο": 0.5, "μιαμιση": 1.5, "εναμιση": 1.5, "δυομισι": 2.5, "τρεισημισι": 3.5, "τρισημισι": 3.5, "τριαμισι": 3.5,
}  # fmt: skip
_N = r"(\d{1,3}(?:[.,]\d)?|" + "|".join(sorted(_COUNT, key=len, reverse=True)) + ")"
_UNIT = r"(λεπτα|λεπτο|ωρα|ωρεσ|μερα|μερεσ|ημερα|ημερεσ|εβδομαδα|εβδομαδεσ|βδομαδα|βδομαδεσ|μηνα|μηνεσ|χρονο|χρονια)"
_HOURS = {w: int(n) for w, n in _COUNT.items() if n == int(n) and 1 <= n <= 12 and w not in ("ενα", "εναν", "ενασ", "καμια", "κανενα", "κανεναν")}
_PART = {"πρωι": 9, "πρωινο": 9, "μεσημερι": 13, "απογευμα": 18, "βραδυ": 21, "βραδακι": 20, "νυχτα": 22, "μεσανυχτα": 24, "ξημερωματα": 6, "χαραματα": 6}
_NIGHT = ("βραδυ", "βραδακι", "νυχτα", "μεσανυχτα")
_PARTS = "|".join(_PART)
_ON = r"(?:(?:την|τη|το|τον|του|τησ|στισ|στην|στη|στο|τισ|για|απο|αυτη|αυτην|αυτο|επομενη|επομενο|ερχομενη|ερχομενο|αλλη|αλλο)\s+)*"
_AT = r"(?:(?:για|απο|κατα|γυρω|μετα|πριν)\s+)?(?:στισ|στη|στην|τισ)"
_MARK = r"(?:\s*(πμ|μμ|π\.μ\.?|μ\.μ\.?|pm|am))?"
_PAST = r"(?:\s+(και|παρα)\s+(μιση|τεταρτο|πεντε|δεκα|εικοσι|εικοσιπεντε|5|10|15|20|25))?"
_MONTH_WORD = r"(?:μηνα|μηνοσ)"
_THINGS = r"αγορεσ|θεσεισ|πλατφορμεσ|πωλησεισ|κινησεισ|μερεσ|ημερεσ|εβδομαδεσ|ωρεσ|φορεσ|λιστεσ|ειδησεισ|χρεωσεισ|" + "|".join(rf"{m}\w*" for m in _MONTHS)
_EVERY = rf"καθε\s+(?:{_WD}|μερα|ημερα|{_PARTS}|εβδομαδα|βδομαδα|μηνα)"
# Said as a day or an hour, with no rule for it here: ask.
_VAGUE = (
    r"του\s+χρονου|μεθεπομεν\w+|σαββατοκυριακ\w+|αργοτερα|σε\s+λιγο|καποια\s+στιγμη|παραμονη|πασχα|καθαρα\s+δευτερα|τελοσ|τελη|αρχεσ|"
    rf"{_N}\s+{_UNIT}\s+(?:πριν|μετα|νωριτερα|αργοτερα)|(?:τον|του|μεσα)\s+(?:{'|'.join(_MONTHS)})\w*"
)
_NO_REPEAT = (
    rf"καθε\s+(?:αλλη\s+|αλλο\s+|δευτερη\s+|δευτερο\s+|τριτη\s+(?={_UNIT})|τριτο\s+|{_N}\s+)(?:{_UNIT}|{_WD})|"
    r"καθε\s+(?:χρονο|ετοσ|ωρα|λεπτο|μισαωρο|εξαμηνο|τριμηνο|διμηνο|δεκαπενθημερο|σαββατοκυριακο)|(?:τα\s+)?σαββατοκυριακα|(?:τισ\s+)?καθημερινεσ|"
    rf"καθε\s+{_WD}(?:\s*,|\s+και|\s+η)\s+(?:καθε\s+|την\s+|τη\s+|το\s+)?{_WD}|(?:τισ|τα)\s+(?:{'|'.join(_WEEK_MANY)})(?:\s*,|\s+και)\s+(?:τισ\s+|τα\s+)?(?:{'|'.join(_WEEK_MANY)})|"
    rf"καθε\s+(?:{_PARTS})\s+και\s+(?:καθε\s+|το\s+)?(?:{_PARTS})|(?:δυο|τρεισ|\d)\s+φορεσ\s+(?:τη|την|τον|το)\s+(?:μερα|ημερα|εβδομαδα|βδομαδα|μηνα|χρονο)|μια\s+φορα\s+τον?\s+χρονο"
)

# Greek written with Latin letters. Only the words of time: the rest stays as the owner wrote it.
_LATIN = {
    "αύριο": "avrio aurio ayrio", "μεθαύριο": "methavrio methaurio methayrio", "σήμερα": "simera shmera", "απόψε": "apopse", "Δευτέρα": "deftera deutera devtera", "Τρίτη": "triti trith",
    "Τετάρτη": "tetarti tetarth", "Πέμπτη": "pempti pempth", "Παρασκευή": "paraskevi paraskeui paraskeyi", "Σάββατο": "savvato savato sabbato sabato", "Κυριακή": "kiriaki kyriaki kuriaki",
    "Ιανουαρίου": "ianouariou ianuariou", "Φεβρουαρίου": "fevrouariou febrouariou", "Μαρτίου": "martiou", "Απριλίου": "apriliou", "Μαΐου": "maiou", "Ιουνίου": "iouniou", "Ιουλίου": "iouliou",
    "Αυγούστου": "avgoustou augoustou", "Σεπτεμβρίου": "septemvriou septembriou", "Οκτωβρίου": "oktovriou oktobriou", "Νοεμβρίου": "noemvriou noembriou", "Δεκεμβρίου": "dekemvriou dekembriou",
    "κάθε": "kathe", "μέρα": "mera imera", "μέρες": "meres imeres", "εβδομάδα": "evdomada ebdomada vdomada bdomada", "εβδομάδες": "evdomades ebdomades vdomades", "μήνα": "mina mhna", "μήνες": "mines mhnes",
    "ώρα": "ora wra", "ώρες": "ores wres", "λεπτά": "lepta", "πρωί": "proi prwi", "μεσημέρι": "mesimeri meshmeri", "απόγευμα": "apogevma apogeuma apogeyma", "βράδυ": "vradi bradi vrady brady vradu",
    "νύχτα": "nixta nychta nihta nuxta", "μεσάνυχτα": "mesanixta mesanychta", "ξημερώματα": "ksimeromata xhmerwmata ximeromata", "επόμενη": "epomeni", "άλλη": "alli allh", "άλλο": "allo", "μισή": "misi mish", "τέταρτο": "tetarto",
}  # fmt: skip
_LATIN_WORD = {x: g for g, xs in _LATIN.items() for x in xs.split()}
_LATIN_SMALL = {"stis": "στις", "sths": "στις", "sti": "στη", "stin": "στην", "tin": "την", "thn": "την", "ti": "τη", "tis": "τις", "to": "το", "ton": "τον", "ta": "τα", "se": "σε", "meta": "μετά", "apo": "από", "kai": "και", "para": "παρά", "mia": "μία", "ena": "ένα", "dyo": "δύο", "dio": "δύο"}


@dataclass(frozen=True)
class Wish:
    due: datetime | None  # UTC; None = no time was said, or it was not understood
    text: str
    repeat: str = "none"
    past: bool = False  # the time that was said is over
    day: int | None = None  # «κάθε μήνα στις 31»: the day it was made for, also when the first month is shorter
    note: str = ""  # why there is no time


def greek(text: str) -> str:
    """«avrio stis 9» -> «αύριο στις 9», when nothing in the sentence is written in Greek."""
    if re.search(r"[α-ωά-ώ]", text, re.IGNORECASE):
        return text
    words = text.split(" ")
    out = [_LATIN_WORD.get(w.lower().strip(",.;!?"), w) for w in words]
    for i in range(len(words) - 2, -1, -1):
        after = out[i + 1]
        if words[i].lower() in _LATIN_SMALL and (after[:1].isdigit() or re.match(r"[α-ωά-ώΑ-Ω]", after)):
            out[i] = _LATIN_SMALL[words[i].lower()]
    return " ".join(out)


def flat_of(raw: str) -> str:
    """Folded letter by letter, so that every place is the same in both."""
    return "".join((fold(c) or " ")[0] for c in raw)


def read(question: str, now: datetime | None = None) -> Wish:
    """The time and the words of a wish. An hour from 1 to 6 with nothing next to it is taken for the afternoon."""
    at_utc = (now or utcnow()).astimezone(UTC).replace(second=0, microsecond=0)
    here = athens_local(at_utc)
    raw = greek(" ".join(question.split()))
    flat = flat_of(raw)
    cut: list[tuple[int, int]] = []

    def take(pattern: str) -> re.Match[str] | None:
        for m in re.finditer(rf"(?<!\w)(?:{pattern})(?!\w)", flat):
            if all(m.end() <= a or m.start() >= b for a, b in cut):
                cut.append(m.span())
                return m
        return None

    def number(s: str) -> float:
        return _COUNT[s] if s in _COUNT else float(s.replace(",", "."))

    def weekday(s: str) -> int:
        return next(i for i, w in enumerate(_WEEK) if re.fullmatch(w, s))

    repeat, day, moved, note, part = "none", None, None, "", None
    on: int | None = None
    today = said_part_only = False

    if take(_NO_REPEAT):
        note = NO_SUCH_REPEAT

    # --- «σε 2 ώρες και 15 λεπτά», «σε δύο εβδομάδες τη Δευτέρα»
    if m := take(rf"(?:σε|μετα\s+απο|επειτα\s+απο|μετα)\s+(?:(?:{_N}\s+)?{_UNIT}(?:\s+και\s+(?:(μιση)|{_N}\s+λεπτα|(τεταρτο)))?|(?:ενα|κανενα)\s+(μισαωρο|τεταρτο)|(μισαωρο)|(τρια\s+τεταρτα))"):
        n, unit = number(m[1]) if m[1] else 1.0, m[2] or ""
        more = 30 if m[3] else number(m[4]) if m[4] else 15 if m[5] else 0
        if not unit:
            moved = at_utc + timedelta(minutes=45 if m[8] else 15 if m[6] == "τεταρτο" else 30)
        elif unit.startswith("λεπτ"):
            moved = at_utc + timedelta(minutes=n)
        elif unit.startswith("ωρ"):
            moved = at_utc + timedelta(hours=n, minutes=more)
        elif n != int(n):
            moved = at_utc + timedelta(hours=12) if n == 0.5 and "μερ" in unit else None
            note = note if moved else " "
        elif unit.startswith(("μην", "χρον")):
            day = add_months(here, int(n) * (12 if unit.startswith("χρον") else 1))
        elif "βδομαδ" in unit:
            day = here + timedelta(days=7 * int(n))
            if w := take(rf"{_ON}{_WD}"):
                day = here + timedelta(days=7 * int(n) - here.weekday() + weekday(w[1]))
        else:
            day = here + timedelta(days=int(n))
    # --- what comes again
    elif m := take(rf"καθε\s+{_WD}|(?:τισ|τα)\s+({'|'.join(_WEEK_MANY)})"):
        repeat = "week"
        day = here + timedelta(days=((weekday(m[1]) if m[1] else _WEEK_MANY.index(m[2])) - here.weekday()) % 7)
    elif m := take(rf"καθε\s+(?:(\d{{1,2}})η?|πρωτη)\s+(?:του\s+)?{_MONTH_WORD}|(?:στισ|την|στην)\s+(?:(\d{{1,2}})η?|πρωτη)\s+(?:του\s+)?καθε\s+{_MONTH_WORD}"):
        repeat, on = "month", int(m[1] or m[2] or 1)
    elif m := take(rf"καθε\s+(μερα|ημερα|{_PARTS}|εβδομαδα|βδομαδα|μηνα)|(καθημερινα)|(μια φορα την? (?:εβδομαδα|βδομαδα))|(μια φορα τον? μηνα)"):
        word = m[1] or ("εβδομαδα" if m[3] else "μηνα" if m[4] else "μερα")
        repeat = "week" if "βδομαδα" in word else "month" if word == "μηνα" else "day"
        part = word if word in _PART else None
        if repeat == "week" and (w := take(rf"{_ON}{_WD}")):
            day = here + timedelta(days=(weekday(w[1]) - here.weekday()) % 7)
        if repeat == "month" and (d := take(rf"(?:στισ|την|στην)\s+(?:(\d{{1,2}})η?|πρωτη)(?![:.]\d)(?!\s*(?:πμ|μμ|και μιση|(?:το|τα|τη)\s+(?:{_PARTS})))(?:\s+του\s+{_MONTH_WORD})?")):
            on = int(d[1] or 1)
    if repeat == "month":
        on = min(max(on or here.day, 1), 31)
        day = here.replace(day=min(on, calendar.monthrange(here.year, here.month)[1]))

    # --- which day
    edge = None  # where the day ends: «αύριο 8.30»
    if day is None and moved is None and repeat == "none":
        if m := take(rf"{_ON}(σημερα|αποψε|μεθαυριο|αυριο)"):
            day = here + timedelta(days={"αυριο": 1, "μεθαυριο": 2}.get(m[1], 0))
            part, today = "βραδυ" if m[1] == "αποψε" else None, m[1] in ("σημερα", "αποψε")
            said_part_only = m[1] == "αποψε"
        elif m := take(rf"{_ON}(?:(\d{{1,2}})η?|(πρωτη))\s+(?:του\s+)?(?:(αλλου|επομενου|ερχομενου)\s+)?{_MONTH_WORD}"):
            day = _in_month(here, int(m[1] or 1), bool(m[3]))
        elif m := take(rf"(?:στο\s+)?τελοσ\s+(?:του\s+)?(?:(αλλου|επομενου|ερχομενου)\s+)?{_MONTH_WORD}"):
            day = add_months(here, 1 if m[1] else 0, 31)
        elif m := take(rf"{_ON}(?:αλλο|επομενο|ερχομενο)\s+μηνα(?:\s+(?:στισ|την)\s+(?:(\d{{1,2}})η?|πρωτη)(?![:.]\d)(?!\s*(?:πμ|μμ|(?:το|τα|τη)\s+(?:{_PARTS}))))?"):
            said_day = int(m[1]) if m[1] else 1 if "πρωτη" in m[0] else here.day
            day = add_months(here, 1, max(said_day, 1))
        elif m := take(rf"{_ON}(?:αλλη|επομενη|ερχομενη)\s+(?:εβδομαδα|βδομαδα)"):
            day = here + timedelta(days=7)
            if w := take(rf"{_ON}{_WD}"):
                day = here + timedelta(days=7 - here.weekday() + weekday(w[1]))
        elif m := _date(take):
            wd, d, month = m
            year = int(d[1] or here.year)
            try:
                day = here.replace(year=year + 2000 if year < 100 else year, month=month, day=int(d[0]))
                if not d[1] and day.date() < here.date():
                    day = day.replace(year=day.year + 1)
                if wd and weekday(wd) != day.weekday():
                    note = f"Η {day:%d/%m/%Y} δεν πέφτει τη μέρα που έγραψες"
            except ValueError:
                note = "Αυτή η ημερομηνία δεν υπάρχει"
        elif take(rf"{_ON}(?:ανημερα\s+)?(?:τα\s+)?χριστουγενν\w+") and not re.search(r"παραμονη", flat):
            day = _next_date(here, 12, 25)
        elif take(rf"{_ON}(?:ανημερα\s+)?(?:την\s+)?πρωτοχρονια\w*") and not re.search(r"παραμονη", flat):
            day = _next_date(here, 1, 1)
        elif m := take(rf"{_ON}(μεθεπομενη\s+|μεθεπομενο\s+)?{_WD}"):
            day = here + timedelta(days=(weekday(m[2]) - here.weekday() - 1) % 7 + (8 if m[1] else 1))
        elif m := take(r"στισ\s+(2[4-9]|3[01])(?![\d:%€$]|[.,/]\d|\s*[%€$])"):
            day = _in_month(here, int(m[1]), False)
        edge = cut[-1][1] if day is not None else None

    # --- which hour
    hour, minute = None, 0
    if moved is None:
        mark, clock24 = None, False
        if edge is not None and (m := re.match(r"\s+(\d{1,2})[:.](\d{2})(?![\w%€$]|[.,]\d)", flat[edge:])) and int(m[1]) < 24 and int(m[2]) < 60:
            cut.append((edge, edge + m.end()))
            hour, minute, clock24 = int(m[1]), int(m[2]), m[1][0] == "0"
        elif m := (
            take(rf"{_AT}\s+(\d{{1,2}})(?:[:.](\d{{2}}))?(?!\d|[.,]\d|\s*[%€$])(?!\s+(?:{_THINGS})){_PAST}{_MARK}")
            or take(rf"(?<!στα )(\d{{1,2}}):(\d{{2}}){_PAST}{_MARK}")
            or take(rf"(\d{{1,2}})(?:[:.](\d{{2}}))?()()(?:\s*(πμ|μμ|π\.μ\.?|μ\.μ\.?|pm|am)|(?=\s+(?:το|τα|τη)\s+(?:{_PARTS})))")
        ):  # fmt: skip
            hour, minute, mark, clock24 = int(m[1]), int(m[2] or 0), m[5], m[1][0] == "0" and len(m[1]) == 2
            hour, minute = _past_hour(hour, minute, m[3], m[4])
        elif m := take(rf"{_AT}\s+({'|'.join(sorted(_HOURS, key=len, reverse=True))})(μισι)?{_PAST}{_MARK}(?=\s*(?:$|[,.;!]|(?:να|οτι|πωσ|ακριβωσ|το|τα|τη|την|αυριο|μεθαυριο|σημερα|αποψε|καθε)(?!\w)))"):
            hour, minute = _past_hour(_HOURS[m[1]], 30 if m[2] else 0, m[3], m[4])
            mark = m[5]
        if hour is not None and not (0 <= hour <= 24 and 0 <= minute < 60):
            hour, note = None, note or " "
        if m := take(rf"(?:(?:το|τα|τη|την|του|απο|για|νωρισ|αργα)\s+)*({_PARTS})"):
            part, said_part_only = m[1], False
        if hour is None:
            hour = _PART[part] if part else None
        elif not clock24:
            hour = _of_day(hour, (mark or "").replace(".", ""), part)

    left = "".join(" " if any(a <= i < b for a, b in cut) else c for i, c in enumerate(raw))
    rest = flat_of(left)
    if re.search(rf"(?<!\w)(?:{_NO_REPEAT}|{_EVERY})(?!\w)", rest):
        note = NO_SUCH_REPEAT
    text = words_of(left)
    if note:
        return Wish(None, text, note=note.strip())
    if moved is not None:
        return Wish(moved, text)
    if day is None and re.search(rf"(?<!\w)(?:{_VAGUE})(?!\w)", rest) and repeat == "none":
        return Wish(None, text)
    if day is None and hour is None and repeat == "none":
        return Wish(None, text)
    h = MORNING if hour is None else hour
    when = (day or here).replace(hour=h % 24, minute=minute) + timedelta(days=h // 24)
    past = False
    if when <= here:
        if repeat != "none" or day is None:
            when = following(when, repeat if repeat != "none" else "day", on or when.day, here)
        elif today and (hour is None or said_part_only) and here.hour < 23:
            when = here.replace(minute=0) + timedelta(hours=1)  # «σήμερα», with no hour: within the next one
        elif today and part in _NIGHT and h < 6:
            when += timedelta(days=1)  # «σήμερα στις 2 τη νύχτα»: the night that comes
        else:
            past = True
    return Wish(athens_to_utc(when), text, repeat, past, on)


def _past_hour(hour: int, minute: int, sign: str | None, much: str | None) -> tuple[int, int]:
    if not much:
        return hour, minute
    n = {"μιση": 30, "τεταρτο": 15}.get(much) or int(_COUNT.get(much) or int(much))
    return (hour, n) if sign == "και" else ((hour - 1) or 12, 60 - n)


def _of_day(h: int, mark: str, part: str | None) -> int:
    """The hour of the clock for «12 το βράδυ», «5 τα ξημερώματα», «2 το μεσημέρι»."""
    if mark in ("πμ", "am") or (not mark and part in ("ξημερωματα", "χαραματα")):
        return 0 if h == 12 else h
    if mark in ("μμ", "pm") or (not mark and part == "απογευμα"):
        return h + 12 if h < 12 else h
    if part in _NIGHT:
        return 24 if h in (0, 12) else h if h < 5 or (part == "νυχτα" and h < 6) or h > 12 else h + 12
    if part == "μεσημερι":
        return h + 12 if 1 <= h <= 4 else h
    if part is None and 1 <= h <= 6:
        return h + 12
    return h


def _date(take):  # type: ignore[no-untyped-def]
    """A date with its weekday, if one was said. «το 1/2 του SOL», «1.5 ETH» and «3-4 νομίσματα» are not dates."""
    wd = rf"(?:{_ON}{_WD}\s*,?\s+)?"
    if m := take(rf"{wd}{_ON}(?:(\d{{1,2}})η?|(πρωτη))\s+(?:του\s+)?({'|'.join(_MONTHS)})\w*(?:\s+(?:του\s+)?(\d{{4}}))?"):
        return m[1], (m[2] or "1", m[5]), next(i for i, x in enumerate(_MONTHS, 1) if x == m[4])
    if m := take(rf"{wd}{_ON}(\d{{1,2}})[/.-](\d{{1,2}})[/.-](\d{{4}}|\d{{2}})"):
        return (m[1], (m[2], m[4]), int(m[3])) if 1 <= int(m[3]) <= 12 else (None, ("99", None), 1)
    if m := take(rf"{_ON}{_WD}\s*,?\s+(?:στισ\s+)?(\d{{1,2}})/(\d{{1,2}})|(?:(?:για\s+)?(?:στισ|τισ|την)\s+)(\d{{1,2}})/(\d{{1,2}})|(\d{{1,2}})/(\d{{1,2}})(?=\s*(?:$|,|(?:να|οτι|στισ|στη|το πρωι|το μεσημερι|το απογευμα|το βραδυ|\d{{1,2}}:\d{{2}})(?!\w)))"):
        d, mo = (m[2], m[3]) if m[2] else (m[4], m[5]) if m[4] else (m[6], m[7])
        return (m[1], (d, None), int(mo)) if 1 <= int(mo) <= 12 else (None, ("99", None), 1)
    return None


def _in_month(here: datetime, n: int, following_month: bool) -> datetime:
    """«στις 31 του μήνα»: the next month that has such a day."""
    n = min(max(n, 1), 31)
    at = add_months(here.replace(day=1), 1) if following_month else here.replace(day=1)
    while calendar.monthrange(at.year, at.month)[1] < n or at.replace(day=n).date() < here.date():
        at = add_months(at, 1)
    return at.replace(day=n)


def _next_date(here: datetime, month: int, day: int) -> datetime:
    at = here.replace(month=month, day=day)
    return at if at.date() >= here.date() else at.replace(year=at.year + 1)


def words_of(s: str) -> str:
    """What is left once the asking and the time are out: «να κοιτάξω το ETH»."""
    s = " ".join(s.split())
    lead = re.match(rf"(?:.*?(?<!\w))?{ASK}(?:\s+(?:μου|με|mou))?(?:\s*[:,;-])?\s*", flat_of(s))
    if lead and lead.end() <= 60:
        s = s[lead.end():]
    s = re.sub(r"\s+([,.;!?])", r"\1", s).strip(" ,.;:!?-")
    s = re.sub(r"^(?:ότι|οτι|πως|για)\s+", "", s)
    return s[:TEXT_MAX].strip()


# ---------------------------------------------------------------- the clock


def add_months(at: datetime, n: int, day: int | None = None) -> datetime:
    month = at.month - 1 + n
    year, month = at.year + month // 12, month % 12 + 1
    return at.replace(year=year, month=month, day=min(day or at.day, calendar.monthrange(year, month)[1]))


def following(at: datetime, repeat: str, day: int, after: datetime) -> datetime:
    """The first time later than `after`, by the wall clock. `day`: the day of the month it was made for (31 stays 31)."""
    n = 0
    base = at
    while at <= after:
        n += 1
        at = base + timedelta(days=n) if repeat == "day" else base + timedelta(weeks=n) if repeat == "week" else add_months(base, n, day)
    return at
