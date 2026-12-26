# ruff: noqa: E501  (Greek texts)
"""From «δεν το ξέρω» and «χάλασε» to a request that a developer can act on.

The assistant (or the app, when something fails by itself) writes a draft: what was asked, what happened, what has to
be done, and the technical facts that help. The owner reads it, may change it, and sends it as a GitHub issue of
the app's own repository; Claude Code works from there. The reply comes back here.

What leaves this computer is exactly the text on the screen, and only when the owner asks for it: with the button, or by
writing «στείλ' το» to the assistant. What could not leave then (no internet, a key without the right) is kept as wanted
and leaves by itself later. "Sent" is said only when the request was seen on GitHub, or nobody could look:
- amounts, coin quantities, long numbers, emails, keys, addresses and the user name are taken out of the draft;
- the assistant's answer is never in it, nor anything from the financial profile or the portfolio;
- an error is described by its type and the place in the code, not by the data it was working on.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import traceback
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import background
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.device import on_phone
from app.models import AgentMessage, ImprovementRequest, JobStatus, ProviderSecret, User
from app.providers.github_issues import LABEL, TOKEN_RE, Issues, IssuesError, IssuesRefused, IssuesUnavailable
from app.services import agent_nlu as nlu
from app.services import audit, channels, jobs, notifications
from app.services.app_settings import get_setting, set_setting
from app.services.wallets import REFUSED_EL, secret_in

log = logging.getLogger("goldseeker.improvements")

TOKEN_KEY = "github_issues"  # noqa: S105 - the name of the row, not a key
KINDS = {"missing": "Δεν το ξέρει", "broken": "Χάλασε", "idea": "Ιδέα"}
OPEN = ("draft", "sent")
TITLE_MAX, TEXT_MAX, WORDS_MAX = 120, 6000, 2000
URL_TEXT_MAX = 3500  # Greek letters take six characters each in an address
MAX_AUTO_DRAFTS = 20
CHECK_EVERY = timedelta(minutes=15)
BROKEN_AFTER = 3  # a background job that failed this many times in a row

IssuesFactory = Callable[[str | None], Issues]


def default_issues(token: str | None) -> Issues:
    return Issues(get_settings().improvements_repo, token)


class ImprovementError(Exception):
    """Greek, safe to show."""


# ---------------------------------------------------------------- what must not leave

_KEYS = re.compile(
    r"(?:sk-[A-Za-z0-9_\-]{10,}|github_pat_\w+|gh[pousr]_\w{20,}|\d{6,}:[A-Za-z0-9_\-]{30,}|0x[0-9a-fA-F]{20,}"
    r"|(?=[A-Za-z0-9_\-+/]*\d)(?=[A-Za-z0-9_\-+/]*[A-Za-z])[A-Za-z0-9_\-+/]{26,}={0,2})"
)
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")
_FOLDER = re.compile(r"(?:[A-Za-z]:\\+Users\\+|/home/|/Users/)[^\\/\s'\"]+")
_N = r"\d+(?:[.,\s\u00a0\u202f]\d{3})*(?:[.,]\d+)?"
_MONEY = re.compile(rf"(?:[€$]\s?{_N}|{_N}\s?(?:κ|k|χιλ\w*)?\s?(?:€|\$|ευρ[ωώ]\w*|eur\b|euros?\b|usd\w?\b|δολ[αά]ρι\w*|δολλ[αά]ρι\w*))", re.IGNORECASE)
_NOT_COINS = "gb|mb|kb|tb|ms|px|rsi|ema|atr|macd|sma|fps|min|mins|sec|day|days|pro|max|am|pm|http|utc"
_QUANTITY = re.compile(rf"(?<![\w.,]){_N}\s?(?!(?:{_NOT_COINS})\b)[A-Za-z]{{2,6}}\b")
_LONG_NUMBER = re.compile(r"(?<![\w.,])\d{1,3}(?:[.,\s\u00a0]\d{3})+(?:[.,]\d+)?(?![\w])|(?<![\w.,])\d{3,}(?:[.,]\d+)?(?![\w])|(?<![\w.,])\d+[.,]\d+(?![\w%]|[.,]\d)")


def _strip(text: str, user: User | None) -> str:
    """Secrets, addresses, amounts and names: never needed to fix anything."""
    for pattern, mark in ((_EMAIL, "[email]"), (_IBAN, "[λογαριασμός]"), (_KEYS, "[κλειδί]"), (_FOLDER, "[φάκελος]"), (_MONEY, "[ποσό]")):
        text = pattern.sub(mark, text)
    if user is not None and len(user.username) >= 3:
        text = re.sub(rf"(?<!\w){re.escape(user.username)}(?!\w)", "[όνομα]", text, flags=re.IGNORECASE)
    return text


def clean_words(text: str, user: User | None = None) -> str:
    """The owner's own sentence: any figure in it may be theirs, so only years and small numbers stay."""
    text = _QUANTITY.sub("[ποσότητα]", _strip(text, user))
    return _LONG_NUMBER.sub(lambda m: m.group(0) if re.fullmatch(r"20[0-4]\d", m.group(0)) else "[αριθμός]", text).strip()


def findings(text: str, user: User | None = None, theirs: str = "") -> list[str]:
    """What an edited text still holds that should not be sent. `theirs`: the lines the owner wrote,
    where any larger number may be a salary, a phone or a holding, not a version or a line of code."""
    out = []
    if _FOLDER.search(text):
        out.append("φάκελο με το όνομά σου")
    if _QUANTITY.search(theirs):
        out.append("ποσότητα νομίσματος")
    if any(not re.fullmatch(r"20[0-4]\d", m.group(0)) for m in _LONG_NUMBER.finditer(theirs)):
        out.append("αριθμό που ίσως είναι προσωπικός (από 100 και πάνω ή με δεκαδικά)")
    for name, pattern in (("διεύθυνση email", _EMAIL), ("αριθμό λογαριασμού", _IBAN), ("κλειδί ή κωδικό", _KEYS), ("ποσό χρημάτων", _MONEY)):
        if pattern.search(text.split(MARK)[0]):
            out.append(name)
    if user is not None and len(user.username) >= 3 and re.search(rf"(?<!\w){re.escape(user.username)}(?!\w)", text, re.IGNORECASE):
        out.append("το όνομα χρήστη σου")
    return out


def left_in(row: ImprovementRequest, user: User) -> list[str]:
    """`findings` for a request. The app's own lines are known: they are the ones of the first draft."""
    title, text = row.data["title"], row.data["text"].split(MARK)[0]
    own = set((row.data.get("first") or "").splitlines())
    if own:
        theirs = [x for x in (title, *text.splitlines()) if x.strip() and x not in own]
    else:  # not edited, or by a version that did not note it: what was asked is cleaned either way
        theirs = [x for x in text.splitlines() if x.startswith("> ")]
    return findings(f"{title}\n{text}", user, "\n".join(theirs))


def _plain(text: str) -> str:
    """No one is notified by an @ in the owner's words, and nothing hides in a comment."""
    return re.sub(r"@(?=\w)", "@\u200b", text).replace("<!--", "< !--").replace("```", "'''")


# ---------------------------------------------------------------- the text

MARK = "<!-- goldseeker-request:"
FREE = "Μόνο δωρεάν και αξιόπιστη πηγή. Αν δεν υπάρχει, να το λέει καθαρά αντί να μαντεύει."
RULES = "Μέσα στους κανόνες του docs/RULES.md: τίποτα επί πληρωμή, τα όρια προστασίας μένουν, δεν αγοράζει ποτέ μόνο του."
PAGES = (
    ("χαρτοφυλακι*|θεσεισ|κινησεισ", "/portfolio"), ("γραφημα*|chart|νομισμα*", "/asset"), ("ημερολογι*", "/journal"), ("backup*|μπακαπ|2fa|κωδικο*", "/security"),
    ("paper|πειπερ|εικονικ*", "/paper"), ("ειδοποιησ*|telegram|email", "/notifications"), ("ειδησ*", "/news"), ("λιστα", "/watchlist"), ("σαρωσ*|ερευνα*", "/research"),
    ("κινητο|ταμπλετ|τηλεφωνο", "/devices"), ("προφιλ|εισοδημα|εξοδα", "/finance"), ("backtest*", "/backtesting"), ("τζινι|βοηθο*", "/agent"), ("ρισκο*", "/risk"),
)  # fmt: skip


def _page(words: str) -> str | None:
    tokens = nlu.tokenize(words)
    return next((href for cue, href in PAGES if nlu.has(tokens, cue)), None)


def about_last_answer(words: str) -> bool:
    return nlu.says(nlu.tokenize(words), "ειπεσ|απαντησεσ|εγραψεσ", "απαντηση")


def _technical(db: Session, checks: bool = True) -> list[str]:
    """Version, system, and what the health page already complains about: titles only, never figures."""
    from app.api.system import APP_VERSION
    from app.services import health

    lines = [f"Έκδοση {APP_VERSION}, {background.system_name()}"]
    if not checks:
        return lines
    try:
        r = health.report(db)
    except Exception:  # noqa: BLE001 - a broken health page is exactly when a request is written
        log.warning("No health report for the request", exc_info=True)
        return [*lines, "Η Υγεία Συστήματος δεν απάντησε"]
    bad = [c["title"] for c in r["checks"] if c["status"] in ("warning", "critical")]
    if bad:
        lines.append("Θέλουν προσοχή: " + ", ".join(bad))
    seen = list(dict.fromkeys(f"{f['job_key']}: {_strip(f['error'], None)[:160]}" for f in r["failures"][:8]))
    return lines + [f"Σφάλμα εργασίας {x}" for x in seen[:4]]


def _text(uid: str, asked: str | None, happened: list[str], todo: list[str], technical: list[str]) -> str:
    parts = []
    if asked:
        parts.append("## Τι ζήτησα\n" + "\n".join(f"> {line}" for line in _plain(asked).splitlines()))
    if happened:
        parts.append("## Τι έγινε\n" + "\n".join(f"- {_plain(x)}" for x in happened))
    parts.append("## Τι πρέπει να γίνει\n" + "\n".join(f"- {_plain(x)}" for x in todo))
    parts.append("## Τεχνικά\n" + "\n".join(f"- {_plain(x)}" for x in technical))
    return "\n\n".join(parts)[:TEXT_MAX] + f"\n\n{MARK} {uid} -->"


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _open_twin(db: Session, user: User, fingerprint: str) -> ImprovementRequest | None:
    return db.scalar(
        select(ImprovementRequest)
        .where(ImprovementRequest.user_id == user.id, ImprovementRequest.fingerprint == fingerprint, ImprovementRequest.status.in_(OPEN))
        .limit(1)
    )


def _short(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def draft(db: Session, user: User, kind: str, words: str, *, page: str | None = None, answered: bool = False) -> ImprovementRequest:
    """A request in the owner's words. The same words again raise the count of the one that is open."""
    if kind not in KINDS:
        raise ImprovementError("Άγνωστο είδος αιτήματος")
    if secret_in(words):
        raise ImprovementError(REFUSED_EL)
    asked = clean_words(words[:WORDS_MAX], user)
    if len(asked) < 3:
        raise ImprovementError("Γράψε με λίγα λόγια τι θέλεις")
    fingerprint = _fingerprint("words", " ".join(t.folded for t in nlu.tokenize(asked)))
    if twin := _open_twin(db, user, fingerprint):
        twin.count, twin.last_at = twin.count + 1, utcnow()
        db.commit()
        return twin
    from app.services import agent_skills

    plan = nlu.understand(words, [], agent_skills.known_coins(db, agent_skills.latest_cycle(db)))
    page = page or _page(words)
    happened, todo = [], []
    if kind == "missing":
        took = [i for i in plan.intents if i not in ("other", "report")]
        if answered and took:
            happened.append(f"Ο βοηθός το πήρε για «{', '.join(took)}» και η απάντηση δεν με κάλυψε.")
        else:
            happened.append("Ο βοηθός δεν ήξερε να απαντήσει.")
        todo += ["Να απαντά ο βοηθός σε αυτό, και σε όσες φράσεις το λένε αλλιώς (agent_nlu.py, agent_skills.py).", FREE,
                 "Τεστ με αυτή τη φράση, και με μία κοντινή που δεν πρέπει να μπερδεύεται."]  # fmt: skip
    elif kind == "broken":
        happened.append(f"Πρόβλημα στη σελίδα {page}." if page else "Δεν ξέρω σε ποια σελίδα.")
        todo += [f"Να αναπαραχθεί σε {background.system_name()}" + (f", στη σελίδα {page}." if page else "."), "Να βρεθεί η αιτία και να διορθωθεί, με τεστ που αποτυγχάνει πριν τη διόρθωση."]
    else:
        todo += ["Να σχεδιαστεί και να φτιαχτεί αυτό που ζήτησα.", FREE, RULES]
    technical = _technical(db, checks=kind != "idea")
    if kind != "idea":
        technical.append(f"Κατανόηση: {', '.join(plan.intents)}" + ("" if plan.confident else " (όχι σίγουρη)") + (f", άγνωστες λέξεις: {', '.join(clean_words(w, user) for w in plan.unknown[:4])}" if plan.unknown else ""))
    uid = secrets.token_hex(8)
    row = ImprovementRequest(
        user_id=user.id, uid=uid, kind=kind, fingerprint=fingerprint, status="draft", count=1,
        data={"title": f"{KINDS[kind]}: {_short(asked)}"[:TITLE_MAX], "text": _text(uid, asked, happened, todo, technical)},
    )  # fmt: skip
    db.add(row)
    db.commit()
    return row


def asked_at(db: Session, message_id: int) -> tuple[str, bool]:
    """(the owner's question above an answer, whether the assistant thought that it had answered it)"""
    answer = db.get(AgentMessage, message_id)
    if answer is None or answer.role != "agent":
        raise LookupError("Δεν βρέθηκε αυτή η απάντηση")

    def before(i: int) -> AgentMessage | None:
        return db.scalar(select(AgentMessage).where(AgentMessage.id < i, AgentMessage.role == "user").order_by(AgentMessage.id.desc()).limit(1))

    q = before(answer.id)
    if q is None:
        raise LookupError("Δεν βρέθηκε η ερώτηση")
    words = q.text
    if about_last_answer(words) and (first := before(q.id)) is not None:  # «αυτό που είπες είναι λάθος»: which one?
        words = f"{words}\nΣτην ερώτηση: {first.text}"
    return words, not answer.extra.get("offer")


def talked_about(db: Session, user: User) -> ImprovementRequest | None:
    """«Στείλ' το»: the newest of what was offered in the conversation and of what was written, within a day."""
    since = utcnow() - timedelta(days=1)
    row = db.scalar(
        select(ImprovementRequest)
        .where(ImprovementRequest.user_id == user.id, ImprovementRequest.auto.is_(False), ImprovementRequest.status.in_(OPEN), ImprovementRequest.last_at >= since)
        .order_by(ImprovementRequest.last_at.desc()).limit(1)
    )
    said = db.scalars(select(AgentMessage).where(AgentMessage.role == "agent", AgentMessage.created_at >= since).order_by(AgentMessage.id.desc()).limit(6)).all()
    for m in said:
        if row is not None and row.last_at >= m.created_at:
            break
        if (made := m.extra.get("request")) is not None:
            named = db.get(ImprovementRequest, made)
            if named is not None and named.user_id == user.id:
                row = named
                break
        elif m.extra.get("offer"):
            words, answered = asked_at(db, m.id)
            return draft(db, user, m.extra["offer"], words, answered=answered)
    if row is not None and row.status == "sent" and row.issue_number is None:
        # Marked as sent by hand. If GitHub does not have it, it leaves now.
        row.status, row.sent_at, row.data = "draft", None, {**row.data, "tried": True}
        db.commit()
    return row


# ---------------------------------------------------------------- noticed by the app itself

def _place(exc: BaseException) -> str:
    """The last line of ours that the error went through, e.g. «services/paper.py:123 (buy)»."""
    for f in reversed(traceback.extract_tb(exc.__traceback__)):
        path = Path(f.filename)
        parts = path.parts
        if "app" in parts and "site-packages" not in parts:
            inside = parts[len(parts) - 1 - parts[::-1].index("app") + 1 :]
            return f"{'/'.join(inside)}:{f.lineno} ({f.name})"
    return "άγνωστο σημείο"


def _owner(db: Session) -> User | None:
    return db.scalar(select(User).where(User.role == "owner").order_by(User.id).limit(1))


def noticed(
    db: Session, where: str, error: str, place: str = "", *, user: User | None = None, words: str | None = None,
    factory: channels.ChannelFactory = channels.default_factory,
) -> ImprovementRequest | None:  # fmt: skip
    """Something failed: write the request, once per fault. Never raises: this runs while handling an error."""
    try:
        db.rollback()
        user = user or _owner(db)
        if user is None:
            return None
        where, error, place = _strip(where, user)[:200], _strip(error, user)[:200], _strip(place, user)[:200]
        fingerprint = _fingerprint("fault", where, error.split(":")[0], place)
        if twin := _open_twin(db, user, fingerprint):
            twin.count, twin.last_at = twin.count + 1, utcnow()
            db.commit()
            return twin
        waiting = db.scalar(select(func.count()).select_from(ImprovementRequest).where(ImprovementRequest.user_id == user.id, ImprovementRequest.auto.is_(True), ImprovementRequest.status == "draft")) or 0
        if waiting >= MAX_AUTO_DRAFTS:
            return None
        uid = secrets.token_hex(8)
        happened = [f"Σφάλμα στο {where}: {error}"] + ([f"Σημείο: {place}"] if place else [])
        todo = ["Να βρεθεί γιατί αποτυγχάνει και να διορθωθεί.", "Τεστ που αποτυγχάνει πριν τη διόρθωση.", "Να μη χάνεται ό,τι έγραφα, και το μήνυμα να λέει τι να κάνω."]
        asked = clean_words(words[:WORDS_MAX], user) if words else None
        row = ImprovementRequest(
            user_id=user.id, uid=uid, kind="broken", auto=True, fingerprint=fingerprint, status="draft", count=1,
            data={"title": f"{KINDS['broken']}: {_short(where)} ({error.split(':')[0]})"[:TITLE_MAX], "text": _text(uid, asked, happened, todo, _technical(db))},
        )  # fmt: skip
        db.add(row)
        db.commit()
        notifications.notify(
            db, user, "system", f"improvement:{fingerprint[:32]}", "Κάτι χάλασε και έγραψα τι πρέπει να διορθωθεί",
            "Δες το και στείλ' το με ένα πάτημα.", severity="warning", link="/improvements", window=timedelta(days=7), factory=factory,
        )  # fmt: skip
        return row
    except Exception:  # noqa: BLE001
        log.warning("Could not write a request for a fault", exc_info=True)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            log.warning("Rollback failed", exc_info=True)
        return None


def crashed(db: Session, where: str, exc: BaseException, **kw: Any) -> ImprovementRequest | None:
    """An exception nobody expected. Its message may quote data, so only its type is written."""
    return noticed(db, where, type(exc).__name__, _place(exc), **kw)


# A source or the network that does not answer is not a fault of the app, and passes by itself.
OUTSIDE = ("Provider", "Connect", "Read", "Write", "Timeout", "Remote", "Network", "HTTP", "Channel", "Issues", "OSError", "PermissionError", "SMTP", "gaierror", "Backup", "DataRepo", "NoAnswer", "NotThere", "Refused")


def watch_jobs(db: Session, factory: channels.ChannelFactory = channels.default_factory) -> int:
    """Background jobs that keep failing because of the app itself."""
    n = 0
    for j in db.scalars(select(JobStatus).where(JobStatus.consecutive_failures >= BROKEN_AFTER)).all():
        error = j.last_error or ""
        if error and not error.startswith(OUTSIDE):
            title = jobs.JOBS.get(j.job_key, (j.job_key, None))[0]
            fingerprint = _fingerprint("fault", _strip(f"Εργασία «{title}» ({j.job_key})", None)[:200], error.split(":")[0], "")
            known = db.scalar(select(ImprovementRequest).where(ImprovementRequest.fingerprint == fingerprint).order_by(ImprovementRequest.id.desc()).limit(1))
            if known is None or (known.status not in OPEN and j.last_failure_at and known.last_at < j.last_failure_at - timedelta(days=1)):
                n += noticed(db, f"Εργασία «{title}» ({j.job_key})", error.split(":")[0], factory=factory) is not None
    return n


# ---------------------------------------------------------------- sending

REFUSED = "improvements.refused"  # the last answer to "may this key write?" was no
RETRY = timedelta(minutes=15)
ARRIVES_WITHIN = timedelta(minutes=10)
KEY_FIX_EL = "Το κλειδί σου διαβάζει, αλλά δεν επιτρέπεται να στείλει αιτήματα. Θέλει μία αλλαγή στο GitHub: δες τα βήματα. Μετά φεύγει μόνο του."


def token(db: Session) -> str | None:
    row = db.get(ProviderSecret, TOKEN_KEY)
    return row.secret if row else None


def key_for(db: Session) -> tuple[str | None, str | None]:
    """(key, whose): the one given for the requests, or else the one that already brings the new versions."""
    if own := token(db):
        return own, "own"
    from app.services import updates

    borrowed = updates.token(db)
    return borrowed, "updates" if borrowed else None


def _refused(db: Session, yes: bool) -> None:
    if get_setting(db, REFUSED, None) is not yes:
        set_setting(db, REFUSED, yes)


def save_token(db: Session, user: User, raw: str, factory: IssuesFactory = default_issues) -> dict[str, Any]:
    raw = raw.strip()
    if not TOKEN_RE.match(raw):
        raise ImprovementError("Αυτό δεν μοιάζει με κλειδί του GitHub. Πρέπει να ξεκινά με github_pat_ (fine-grained token).")
    api = factory(raw)
    try:
        repo = api.repository()
        api.find("goldseeker-check")  # may it read the issues? writing shows only when something is sent
    except IssuesError as e:
        raise ImprovementError(str(e)) from e
    finally:
        api.close()
    row = db.get(ProviderSecret, TOKEN_KEY)
    if row is None:
        db.add(ProviderSecret(provider_key=TOKEN_KEY, secret=raw))
    else:
        row.secret = raw
    _refused(db, False)
    audit.record(db, "improvement.key_saved", user_id=user.id)
    db.commit()
    return {"private": repo.get("private") if isinstance(repo.get("private"), bool) else None}


def delete_token(db: Session, user: User) -> None:
    row = db.get(ProviderSecret, TOKEN_KEY)
    if row is not None:
        db.delete(row)
        set_setting(db, REFUSED, None)  # what is left has not been tried yet
        audit.record(db, "improvement.key_deleted", user_id=user.id)
        db.commit()


def mine(db: Session, user: User, request_id: int) -> ImprovementRequest:
    row = db.get(ImprovementRequest, request_id)
    if row is None or row.user_id != user.id:
        raise LookupError("Δεν βρέθηκε αυτό το αίτημα")
    return row


def edit(db: Session, user: User, request_id: int, title: str, text: str) -> ImprovementRequest:
    row = mine(db, user, request_id)
    if row.status != "draft":
        raise ImprovementError("Έχει σταλεί ήδη")
    title, text = " ".join(title.split()), text.split(MARK)[0].rstrip()
    if secret_in(title) or secret_in(text):
        raise ImprovementError(REFUSED_EL)
    if len(title) < 3 or len(text) < 3:
        raise ImprovementError("Χρειάζονται τίτλος και κείμενο")
    if len(title) > TITLE_MAX or len(text) > TEXT_MAX:
        raise ImprovementError("Το κείμενο είναι πολύ μεγάλο")
    first = row.data.get("first") or f"{row.data['title']}\n{row.data['text'].split(MARK)[0]}"
    row.data = {**{k: v for k, v in row.data.items() if k != "wanted"}, "first": first, "title": title, "text": f"{_plain(text)}\n\n{MARK} {row.uid} -->"}
    db.commit()
    return row


def _sent(db: Session, user: User, row: ImprovementRequest, number: int | None) -> None:
    now = utcnow()
    row.status, row.issue_number, row.sent_at, row.last_at = "sent", number, row.sent_at or now, now
    row.data = {k: v for k, v in row.data.items() if k not in ("wanted", "lost")}
    audit.record(db, "improvement.sent", user_id=user.id, kind=row.kind, issue=number)
    db.commit()


LEFT_EL = "Το κείμενο περιέχει {}. Σβήσ' το πρώτα από την «Αλλαγή κειμένου»."


def send(db: Session, user: User, request_id: int, factory: IssuesFactory = default_issues) -> ImprovementRequest:
    row = mine(db, user, request_id)
    if row.status != "draft":
        return row
    if on_phone():  # the key is the computer's: there it leaves by itself, once the owner has said yes to it
        if left := left_in(row, user):
            raise ImprovementError(LEFT_EL.format(" και ".join(left)))
        row.data = {**row.data, "wanted": True}
        db.commit()
        return row
    key, whose = key_for(db)
    if key is None:
        row.data = {**row.data, "wanted": True}  # it leaves by itself once there is a key
        db.commit()
        raise ImprovementError("Δεν έχεις συνδέσει το GitHub ακόμα. Γίνεται μία φορά, στα «Αιτήματα βελτίωσης», και μετά φεύγουν όλα μόνα τους.")
    if left := left_in(row, user):
        raise ImprovementError(LEFT_EL.format(" και ".join(left)))
    api = factory(key)
    try:
        # The answer to an earlier try may have been lost on the way: never the same request twice.
        number = api.find(f"{MARK} {row.uid}") if row.data.get("tried") else None
        if number is None:
            row.data = {**row.data, "tried": True, "wanted": True, "tried_at": utcnow().isoformat()}
            db.commit()
            number = api.create(row.data["title"], row.data["text"])
    except IssuesUnavailable as e:
        raise ImprovementError(f"{e} Το κρατάω και θα φύγει μόνο του.") from e
    except IssuesRefused as e:
        _refused(db, True)
        db.commit()
        raise ImprovementError(KEY_FIX_EL if whose == "updates" else str(e)) from e
    except IssuesError as e:
        raise ImprovementError(str(e)) from e
    finally:
        api.close()
    _refused(db, False)
    _sent(db, user, row, number)
    return row


def _find(db: Session, uid: str, factory: IssuesFactory) -> int | None:
    """Is it on GitHub? A public repository needs no key, a private one does. Raises when nobody could look."""
    key, _ = key_for(db)
    api = factory(key)
    try:
        return api.find(f"{MARK} {uid}")
    except IssuesUnavailable:
        raise
    except IssuesError:
        if key is None:
            raise
    finally:
        api.close()
    api = factory(None)
    try:
        return api.find(f"{MARK} {uid}")
    finally:
        api.close()


def sent_by_hand(db: Session, user: User, request_id: int, factory: IssuesFactory = default_issues) -> ImprovementRequest:
    """The owner says that it was submitted on GitHub's own page: it is looked for there."""
    row = mine(db, user, request_id)
    if row.status != "draft":
        return row
    try:
        number = _find(db, row.uid, factory)
    except IssuesError:
        _sent(db, user, row, None)  # nobody could look: `refresh` does it later
        return row
    if number is None:
        raise ImprovementError("Δεν το βρίσκω στο GitHub, άρα δεν στάλθηκε ακόμα. Στη σελίδα που άνοιξε πάτα το πράσινο «Create» και μετά ξανά εδώ.")
    _sent(db, user, row, number)
    return row


def _never_arrived(row: ImprovementRequest, now: datetime) -> bool:
    """Marked as sent by hand, and GitHub does not have it: it says so again, instead of «στάλθηκε»."""
    if row.issue_number is not None or now - (row.sent_at or row.created_at) < ARRIVES_WITHIN:
        return False
    row.status, row.sent_at = "draft", None
    row.data = {**row.data, "lost": True, "wanted": True, "tried": True}
    return True


def send_wanted(db: Session, user: User, now: datetime, factory: IssuesFactory = default_issues) -> int:
    """What the owner has asked to be sent and could not leave then."""
    if key_for(db)[0] is None:
        return 0
    n = 0
    for row in db.scalars(select(ImprovementRequest).where(ImprovementRequest.user_id == user.id, ImprovementRequest.status == "draft").order_by(ImprovementRequest.id)).all():
        at = row.data.get("tried_at")
        if not row.data.get("wanted") or (at and now - datetime.fromisoformat(at) < RETRY):
            continue
        try:
            send(db, user, row.id, factory)
            n += 1
        except ImprovementError:
            row.data = {**row.data, "tried_at": now.isoformat()}
            db.commit()
            break  # the same thing would stop the next one too
    return n


def remove(db: Session, user: User, request_id: int) -> None:
    db.delete(mine(db, user, request_id))
    db.commit()


def compose_url(row: ImprovementRequest) -> str:
    """GitHub's own form with the text filled in: nothing is sent before the owner submits it there."""
    text, mark = row.data["text"].split(MARK)[0].rstrip(), f"\n\n{MARK} {row.uid} -->"
    base = f"https://github.com/{get_settings().improvements_repo}/issues/new?"
    while True:
        url = base + urlencode({"title": row.data["title"], "body": text + mark, "labels": LABEL})
        if len(url) <= URL_TEXT_MAX * 2 or len(text) < 200:
            return url
        text = text[: int(len(text) * 0.8)].rstrip() + "…"


# ---------------------------------------------------------------- the reply

_VERSION = re.compile(r"(?:έκδοση|εκδοση|version)\s+v?(\d+\.\d+\.\d+)", re.IGNORECASE)


def _as_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def refresh(
    db: Session, user: User, factory: IssuesFactory = default_issues, notify_factory: channels.ChannelFactory = channels.default_factory,
) -> int:  # fmt: skip
    """Look for replies to what was sent. Raises IssuesError when GitHub cannot be read."""
    rows = db.scalars(select(ImprovementRequest).where(ImprovementRequest.user_id == user.id, ImprovementRequest.status == "sent")).all()
    if not rows:
        return 0
    key, whose = key_for(db)
    api, changed = factory(key), 0
    if whose == "updates":  # it may be limited to the other repository; a public one is read without it
        try:
            api.repository()
        except IssuesUnavailable:
            api.close()
            raise
        except IssuesError:
            api.close()
            key, api = None, factory(None)
    owner = get_settings().improvements_repo.split("/")[0].lower()
    try:
        for row in rows:
            row.checked_at = utcnow()
            if row.issue_number is None:
                row.issue_number = api.find(f"{MARK} {row.uid}")
            if row.issue_number is None:
                changed += _never_arrived(row, row.checked_at)
                continue
            issue = api.get(row.issue_number)
            # Anyone may comment on a public repository: only the owner's account answers here.
            own = [c for c in api.comments(row.issue_number) if str((c.get("user") or {}).get("login", "")).lower() == owner]
            last = own[-1] if own else None
            before = (row.status, row.data.get("reply_id"))
            if last is not None and last.get("id") != row.data.get("reply_id"):
                reply = str(last.get("body") or "").strip()[:3000]
                row.data = {**row.data, "reply": reply, "reply_id": last.get("id"), "reply_at": str(last.get("created_at") or "")}
                if m := _VERSION.search(reply):
                    row.fixed_in = m.group(1)[:16]
            if issue.get("state") == "closed":
                row.status = "declined" if issue.get("state_reason") in ("not_planned", "duplicate") else "fixed"
            if (row.status, row.data.get("reply_id")) != before:
                changed += 1
                row.last_at = utcnow()
                title = {"fixed": "Διορθώθηκε κάτι που ζήτησες", "declined": "Απάντηση σε αίτημά σου"}.get(row.status, "Νέα απάντηση σε αίτημά σου")
                body = _short(row.data["title"], 120) + (f"\nΈκδοση {row.fixed_in}." if row.fixed_in else "")
                db.commit()
                notifications.notify(db, user, "system", f"improvement-reply:{row.id}:{row.status}:{row.data.get('reply_id')}", title, body, link="/improvements", factory=notify_factory)
    except IssuesUnavailable:
        raise
    except IssuesError as e:
        if key is None:
            raise ImprovementError("Χωρίς σύνδεση με το GitHub δεν μπορώ να δω την απάντηση. Βάλε το κλειδί πιο κάτω, ή άνοιξε το αίτημα στο GitHub.") from e
        raise
    finally:
        api.close()
        db.commit()
    return changed


def tick(db: Session, now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory, issues: IssuesFactory = default_issues) -> Any:
    """Background: faults that repeat become drafts; replies to sent requests come in every quarter of an hour."""
    now = now or utcnow()
    done = watch_jobs(db, factory)
    user = _owner(db)
    if user is not None:
        done += send_wanted(db, user, now, issues)
        newest = db.scalar(select(func.max(ImprovementRequest.checked_at)).where(ImprovementRequest.user_id == user.id))
        waiting = db.scalar(select(func.count()).select_from(ImprovementRequest).where(ImprovementRequest.user_id == user.id, ImprovementRequest.status == "sent"))
        if waiting and (newest is None or now - newest >= CHECK_EVERY):
            try:
                refresh(db, user, issues, factory)
                done += 1
            except (IssuesError, ImprovementError):
                pass  # no internet for a while, or nobody may look: the next round
    return done or jobs.SKIPPED


# ---------------------------------------------------------------- views

def out(row: ImprovementRequest, user: User) -> dict[str, Any]:
    from app.api.system import APP_VERSION

    text = row.data["text"].split(MARK)[0].rstrip()
    return {
        "id": row.id, "kind": row.kind, "kind_el": KINDS.get(row.kind, row.kind), "status": row.status, "auto": row.auto, "count": row.count,
        "title": row.data["title"], "text": text, "findings": left_in(row, user) if row.status == "draft" else [],
        "url": f"https://github.com/{get_settings().improvements_repo}/issues/{row.issue_number}" if row.issue_number else None,
        "compose_url": compose_url(row) if row.status == "draft" else None,
        "wanted": row.status == "draft" and bool(row.data.get("wanted")), "lost": row.status == "draft" and bool(row.data.get("lost")),
        "reply": row.data.get("reply"), "reply_at": row.data.get("reply_at"), "fixed_in": row.fixed_in,
        "installed": _as_tuple(APP_VERSION) >= _as_tuple(row.fixed_in) if row.fixed_in else None,
        "created_at": row.created_at, "last_at": row.last_at, "sent_at": row.sent_at,
    }  # fmt: skip


def overview(db: Session, user: User) -> dict[str, Any]:
    rows = db.scalars(select(ImprovementRequest).where(ImprovementRequest.user_id == user.id).order_by(ImprovementRequest.last_at.desc()).limit(100)).all()
    key, whose = key_for(db)
    return {"connected": key is not None, "key": whose, "refused": key is not None and get_setting(db, REFUSED, None) is True, "proven": whose == "own" or key is not None and get_setting(db, REFUSED, None) is False, "repo": get_settings().improvements_repo, "items": [out(r, user) for r in rows]}
