# ruff: noqa: E501
"""Phase 5 automation: turns research results into notifications, builds the daily report.

Runs after every research cycle (`after_cycle`) and every scheduler tick (`tick`). Everything is
best effort: a failing check or channel never affects research. The bot never buys or sells:
notifications only tell the owner what to look at.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import session_factory, utcnow
from app.core.device import on_phone
from app.core.format import coin_price, eur
from app.core.timeutil import athens_local, month_key
from app.models import (
    AssetAssessment,
    AssetFundamentals,
    NewsItem,
    Notification,
    ResearchCycle,
    SpendRequest,
    User,
    Wallet,
)
from app.services import (
    account_safety,
    archive,
    autopaper,
    backups,
    channels,
    cooling,
    daily_report,
    digest,
    entries,
    guard,
    improvements,
    jobs,
    journal,
    landscape,
    live_prices,
    monthly_plan,
    news_trust,
    notifications,
    outcomes,
    own_coins,
    paper,
    phone_link,
    pulse,
    push,
    race,
    reminders,
    revolut_link,
    supply,
    truth,
    updates,
    wallets,
    watchlist,
    weekly,
)
from app.services import news as news_svc
from app.services.app_settings import get_setting, set_setting

log = logging.getLogger("goldseeker.automation")

WATCH_REMIND = timedelta(days=7)
WATCH_WINDOW = timedelta(hours=3)
OPPORTUNITY_WINDOW = timedelta(days=3)
NEWS_WINDOW = timedelta(days=7)
HOLDING_WINDOW = timedelta(days=3)
GUARD_WINDOW = timedelta(days=3650)  # the key belongs to one purchase: said once
GUARD_RISK_WINDOW = timedelta(days=7)
NEAR_TREND, NEAR_TREND_WINDOW = 2.0, timedelta(days=7)  # percent between Bitcoin and its EMA200
SPEND_WINDOW = timedelta(days=365)
RISK_WINDOW = timedelta(days=32)
CYCLE_FAILED_WINDOW = timedelta(hours=6)
OPP_STATUS_EL = {"POTENTIAL OPPORTUNITY": "Πιθανή ευκαιρία", "STRONG RESEARCH CANDIDATE": "Ισχυρός υποψήφιος"}
WATCH_SEVERITY = {"below": "warning", "invalidated": "warning", "above": "info", "near_invalidation": "info"}
PAPER_CLOSE_EL = {"stop": "στο stop", "target": "στον στόχο", "trail": "στο κινούμενο stop", "regime": "επειδή το BTC έκλεισε κάτω από τον μέσο όρο των 200 ημερών"}
BTC_TREND_WINDOW = timedelta(hours=20)
BTC_TREND_TEXT = {
    "below": ("warning", "Το Bitcoin έκλεισε κάτω από τον μέσο όρο των 200 ημερών",
              "Ο κανόνας της εφαρμογής σταματά τα νέα σήματα και βγαίνει από θέσεις. "
              "Το GoldSeeker δεν πουλάει ποτέ μόνο του: αν έχεις ανοιχτές θέσεις, δες τις και αποφάσισε εσύ."),
    "above": ("info", "Το Bitcoin ξανάκλεισε πάνω από τον μέσο όρο των 200 ημερών",
              "Ο κανόνας της εφαρμογής επιτρέπει ξανά νέα σήματα, αν κάποιο νόμισμα περάσει όλους τους ελέγχους."),
}
RISK_TEXT = {
    ("monthly_loss", "blocked"): ("critical", "Η μηνιαία ζημιά έφτασε το όριο", "Οι νέες αγορές σταματούν μέχρι τον επόμενο μήνα. Αυτό είναι το σχέδιο: προστατεύει το κεφάλαιο."),
    ("monthly_loss", "warn"): ("warning", "Η μηνιαία ζημιά πλησιάζει το όριο", "Είσαι πάνω από το 75% του ορίου ζημιάς του μήνα. Καμία βιασύνη."),
    ("drawdown", "blocked"): ("critical", "Πάγωμα νέων αγορών: drawdown στο όριο", "Η πτώση του χαρτοφυλακίου έφτασε το όριο του προφίλ σου. Οι νέες αγορές παγώνουν."),
    ("drawdown", "warn"): ("warning", "Το drawdown πλησιάζει το όριο", "Η πτώση του χαρτοφυλακίου είναι πάνω από το 75% του ορίου."),
    ("monthly_budget", "blocked"): ("info", "Ο μηνιαίος προϋπολογισμός κρυπτό εξαντλήθηκε", "Νέες αγορές ξανά τον επόμενο μήνα (ή από το Ταμείο Ευκαιριών με δική σου έγκριση)."),
}


def _owners(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == "owner")).all())




def check_opportunities(db: Session, user: User, cycle: ResearchCycle, factory: channels.ChannelFactory) -> None:
    rows = db.scalars(
        select(AssetAssessment).where(
            AssetAssessment.cycle_id == cycle.id,
            AssetAssessment.stage == "candidate",
            AssetAssessment.status.in_(tuple(OPP_STATUS_EL)),
        )
    ).all()
    for a in rows:
        inv = (a.technical or {}).get("invalidation_eur")
        notifications.notify(
            db, user, "opportunity", f"opp:{a.coingecko_id}:{a.status}",
            f"{OPP_STATUS_EL[a.status or '']}: {a.symbol}",
            f"{a.name}: σκορ πολλών παραγόντων {a.composite_score}/100, τιμή {coin_price(a.price_eur)}, ακύρωση κάτω από {coin_price(inv)}. "
            "Αποτέλεσμα έρευνας, όχι εντολή αγοράς: δες το μέγεθος θέσης και τον έλεγχο στις Κορυφαίες Ευκαιρίες.",
            link=f"/asset?id={a.coingecko_id}", window=OPPORTUNITY_WINDOW, factory=factory,
        )


ENTRY_KEPT = timedelta(days=3)


def check_entry(db: Session, user: User, cycle: ResearchCycle, factory: channels.ChannelFactory, now: datetime | None = None) -> None:
    """«Σε ποιο να μπω;» after every scan, also when the answer is «σε κανένα». The new answer takes the place of the one
    before: that one no longer waits to be read or sent, and goes away after ENTRY_KEPT."""
    now = now or utcnow()
    v = entries.view(db, cycle, list(db.scalars(select(AssetAssessment).where(AssetAssessment.cycle_id == cycle.id))), now)
    if v["kind"] == "old":
        return
    key = f"entry:{cycle.id}"
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.kind == "entry", Notification.dedup_key != key)):
        if n.created_at < now - ENTRY_KEPT:
            db.delete(n)
            continue
        n.read_at = n.read_at or now
        n.deliveries = {c: "off" if s == "held" else s for c, s in (n.deliveries or {}).items()}
    db.commit()
    names = [c["symbol"] for c in v["coins"]]
    if v["kind"] == "ready":
        said = f"πέρασαν όλα τα κριτήρια: {', '.join(names)}" if len(names) > 1 else f"πέρασε όλα τα κριτήρια: {names[0]}"
    elif v["behind"]:
        said = f"κανένα τώρα. Όλα τα κριτήρια εκτός από το Bitcoin: {', '.join(v['behind'][:entries.MOST])}"
    else:
        said = "κανένα δεν πέρασε όλα τα κριτήρια"
    notifications.notify(
        db, user, "entry", key, f"Σε ποιο να μπω, {athens_local(v['at']):%H:%M}: {said}",
        f"{v['answer']} {v['why']}", link="/opportunities" if v["kind"] == "ready" else "/", window=timedelta(days=2), factory=factory, now=now,
    )


def _held(db: Session, user: User) -> set[str]:
    """What `check_holdings` watches: the leftovers of a sale are not in it."""
    from app.services import portfolio

    return {h["coingecko_id"] for h in portfolio.summary(db, user, record_snapshot=False)["holdings"] if h["coingecko_id"]}


def check_watchlist(db: Session, user: User, factory: channels.ChannelFactory, now: datetime | None = None) -> None:
    """One message when a price reaches a level, not one a day for as long as it stays there: the
    same level is news again when the price left it and came back, or after WATCH_REMIND."""
    now = now or utcnow()
    setting = f"watch.told:{user.id}"
    before: dict[str, str] = get_setting(db, setting, None) or {}
    told: dict[str, str] = {}
    bought = _held(db, user)
    for it in watchlist.items(db, user, now):
        if it["price_stale"] is not False:  # nothing known about now: what was told stays as it was
            told |= {k: before[k] for c in watchlist.ALERT_TITLE if (k := watchlist.alert_key(it, c)) in before}
            continue
        active = {al["code"]: al for al in it["alerts"]}
        for code in watchlist.ALERT_TITLE:
            if code == "invalidated" and it["coingecko_id"] in bought:
                continue  # `check_holdings` says it
            key = watchlist.alert_key(it, code)
            since = before.get(key)
            recent = since is not None and now - datetime.fromisoformat(since) < WATCH_REMIND
            if code not in active:
                if since and recent and not watchlist.left_level(it, code):
                    told[key] = since
                continue
            if since and recent:
                told[key] = since
                continue
            title = f"{it['symbol']}: {watchlist.ALERT_TITLE[code]}"
            sent = notifications.notify(
                db, user, "watchlist", key, title,
                f"{active[code]['label']}. Τιμή {coin_price(it['price_eur'])}{_at(it['price_retrieved_at'])}.",
                severity=WATCH_SEVERITY.get(code, "info"), link="/watchlist", window=WATCH_WINDOW, factory=factory, now=now,
            )
            if sent:
                digest.remember(db, user, "coin", title, now=now)
            told[key] = now.isoformat()
    if told != before:
        set_setting(db, setting, told)
        db.commit()


def _at(at: datetime | None) -> str:
    return f" ({athens_local(at):%H:%M})" if at else ""


def check_holdings(db: Session, user: User, factory: channels.ChannelFactory) -> set[str]:
    """Held assets that fell below the invalidation level an earlier cycle or signal had set
    (never the one computed from today's price). Returns the held symbols."""
    from app.services import portfolio

    held = portfolio.summary(db, user, record_snapshot=False)["holdings"]
    stops = guard.stops(db, user, utcnow())
    for h in held:
        cg = h.get("coingecko_id")
        if not cg or h.get("price_eur") is None or h.get("price_stale"):
            continue
        now_in = db.execute(
            select(ResearchCycle.id, ResearchCycle.started_at, AssetAssessment.price_retrieved_at)
            .join(AssetAssessment, AssetAssessment.cycle_id == ResearchCycle.id)
            .where(AssetAssessment.coingecko_id == cg, AssetAssessment.price_eur.is_not(None),
                   ResearchCycle.status.in_(("completed", "partial")))  # the cycle the price comes from
            .order_by(ResearchCycle.id.desc()).limit(1)
        ).first()
        fresh = bool(now_in and live_prices.newest(cg, now_in[2]))
        inv = watchlist.reference(db, cg, now_in[0], now_in[1], fresh) if now_in else None
        own = stops.get(cg)
        if own and own.broken_at is None and (not inv or own.stop_eur >= inv):
            continue  # the stop of the purchase itself is higher: `check_guard` tells when it goes
        if inv and h["price_eur"] <= inv:
            title = f"{h['symbol']}: {watchlist.ALERT_TITLE['invalidated']}"
            sent = notifications.notify(
                db, user, "holding", f"hold:inv:{cg}", title,
                "Ένα νόμισμα που έχεις έπεσε κάτω από την τιμή όπου χαλάει η καλή του εικόνα. "
                "Το GoldSeeker δεν πουλάει ποτέ μόνο του: δες το στο Χαρτοφυλάκιο και αποφάσισε εσύ.",
                severity="warning", link="/portfolio", window=HOLDING_WINDOW, factory=factory,
            )
            if sent:
                digest.remember(db, user, "coin", title)
    return {h["symbol"] for h in held}


GUARD_TEXT = {
    "broken": ("warning", "Ο κανόνας της εφαρμογής λέει έξοδος. Το GoldSeeker δεν πουλάει ποτέ μόνο του: δες το στον Φύλακα και αποφάσισε εσύ."),
    "safe": ("info", "Το stop ανέβηκε τόσο, που ακόμα και αν χτυπήσει βγαίνεις κερδισμένος, με τα έξοδα μέσα. Από εδώ και πέρα δεν κατεβαίνει."),
}


def check_guard(db: Session, user: User, factory: channels.ChannelFactory, now: datetime | None = None) -> int:
    """The trailing stop of what was really bought: when the price goes under it, and when it passes the cost.
    Said once for each purchase, without amounts."""
    now, sent = now or utcnow(), 0
    for n in guard.news(db, user, now):
        severity, body = GUARD_TEXT[n.code]
        title = f"{n.symbol}: {n.text}"
        if notifications.notify(db, user, "holding", n.key, title, body, severity=severity, link="/guard", window=GUARD_WINDOW, factory=factory, now=now):
            digest.remember(db, user, "coin", title, now=now)
            sent += 1
    return sent


def check_guard_risk(db: Session, user: User, factory: channels.ChannelFactory, now: datetime | None = None) -> None:
    """All the stops together against the month's loss limit, and the pause after losing sales in a row."""
    now = now or utcnow()
    v = guard.view(db, user, now)
    if v["at_stops"]["over"]:
        notifications.notify(
            db, user, "risk", "guard:over", "Τα stop μαζί ξεπερνούν το όριο ζημιάς του μήνα",
            "Αν χτυπούσαν όλα την ίδια ημέρα, θα έχανες περισσότερα από όσα επιτρέπει το όριό σου για αυτόν τον μήνα. Μην προσθέσεις τίποτα πριν μικρύνει.",
            severity="warning", link="/guard", window=GUARD_RISK_WINDOW, factory=factory, now=now,
        )
    if v["pause_until"]:
        notifications.notify(
            db, user, "risk", f"guard:pause:{v['pause_until']:%Y%m%d}", f"{v['losses_in_a_row']} πωλήσεις στη σειρά με ζημιά: δύο ημέρες παύση",
            "Μετά από σερί ζημιών οι περισσότεροι αγοράζουν βιαστικά για να τα πάρουν πίσω. Άφησε δύο ημέρες πριν από την επόμενη αγορά.",
            severity="warning", link="/guard", window=RISK_WINDOW, factory=factory, now=now,
        )


TOLD_FOR = {"move": timedelta(hours=24), "level": timedelta(hours=24)}
MANY_COINS = 3


def check_moves(db: Session, user: User, factory: channels.ChannelFactory, now: datetime | None = None) -> int:
    """A big move or a broken level in the owner's own coins, as soon as it is seen. One message for each
    coin; when the whole market moves, one for all of them. Percentages and words only, never an amount."""
    now = now or utcnow()
    setting = f"moves.told:{user.id}"
    before: dict[str, str] = get_setting(db, setting, None) or {}
    told = {k: at for k, at in before.items() if now - datetime.fromisoformat(at) < TOLD_FOR[k.split(":", 1)[0]]}
    mine = {c.coingecko_id: c for c in own_coins.of_user(db, user) if c.coingecko_id}
    new: dict[str, list[pulse.Event]] = {}
    for coin in mine:
        for e in pulse.events(coin, now):
            if not pulse.said(e.key, told):
                new.setdefault(coin, []).append(e)
                for k in (e.key, *e.also):
                    told[k] = now.isoformat()
    if told != before:
        set_setting(db, setting, told)
        db.commit()
    if not new:
        return 0

    def severity(coin: str) -> str:
        owned = {"real", "wallet"} & set(mine[coin].kinds)
        return "warning" if owned and any(not e.up for e in new[coin]) else "info"

    # The noon and evening updates do not say the same again.
    digest.remember(db, user, "coin", *(f"{e.symbol}: {x}" for es in new.values() for e in es for x in (e.text, *e.again)), now=now)
    said = {coin: f"{es[0].symbol}: {' και '.join(e.text for e in es)}" for coin, es in new.items()}
    calm = "Μια απότομη κίνηση δεν λέει τι ακολουθεί. Δες τα επίπεδα και τα όριά σου πριν κάνεις οτιδήποτε."
    if len(new) >= MANY_COINS:
        worst = "warning" if any(severity(c) == "warning" for c in new) else "info"
        notifications.notify(db, user, "move", f"moves:{now.isoformat()}", f"Κινούνται {len(new)} δικά σου νομίσματα μαζί",
                             "\n".join([*said.values(), calm]), severity=worst, link="/", factory=factory, now=now)
        return len(new)
    for coin, title in said.items():
        live = live_prices.newest(coin)
        at = f"Τιμή {coin_price(live.price_eur)}{_at(live.at)}. " if live else ""
        notifications.notify(db, user, "move", f"moves:{coin}:{now.isoformat()}", title, at + calm,
                             severity=severity(coin), link=f"/asset?id={coin}", factory=factory, now=now)
    return len(new)


SUPPLY_AGAIN, SOON_AGAIN = timedelta(days=40), timedelta(days=12)


def _told_lately(db: Session, user: User, about: str, since: datetime) -> bool:
    return db.scalar(
        select(Notification.id).where(Notification.user_id == user.id, Notification.created_at >= since, Notification.dedup_key.startswith(about, autoescape=True)).limit(1)
    ) is not None


def check_supply(db: Session, user: User, factory: channels.ChannelFactory, now: datetime | None = None) -> None:
    """New coins that entered circulation, or usually do in the coming days, for the owner's own coins."""
    now = now or utcnow()
    for c in own_coins.of_user(db, user):
        row = db.get(AssetFundamentals, c.coingecko_id) if c.coingecko_id else None
        grown = (row.data or {}).get("supply") if row else None
        if not grown:
            continue
        known = live_prices.pair_of(db, c.coingecko_id or "")
        for f in supply.flags(grown, now.date()):
            soon = f["code"] == "unlock_soon"
            about = f"supply:{f['code']}:{c.coingecko_id}"
            if not soon and (big := [j["day"] for j in grown["jumps"] if j["pct"] >= supply.SUDDEN_PCT and (now.date() - date.fromisoformat(j["day"])).days <= 9]):
                about = f"{about}:{big[-1]}"  # one large jump is news by itself
            elif _told_lately(db, user, about, now - (SOON_AGAIN if soon else SUPPLY_AGAIN)):
                continue  # a coin that gives out a little every day is one piece of news a month, not one a day
            notifications.notify(
                db, user, "move", about,
                f"{known[1] if known else c.symbol}: {'πλησιάζουν νέα νομίσματα' if soon else 'μπήκαν νέα νομίσματα στην κυκλοφορία'}",
                f"{f['label']}.", severity="info", link=f"/asset?id={c.coingecko_id}", window=SUPPLY_AGAIN, factory=factory, now=now,
            )


def _followed(db: Session, user: User, cycle: ResearchCycle) -> dict[str, str]:
    """Symbol -> name of every coin whose bad news concerns the owner: their own (bought, in a wallet, on paper,
    watched) and the candidates of this cycle."""
    mine = own_coins.of_user(db, user)
    ids = [c.coingecko_id for c in mine if c.coingecko_id]
    rows = db.execute(select(AssetAssessment.coingecko_id, AssetAssessment.symbol, AssetAssessment.name).where(
        AssetAssessment.cycle_id == cycle.id, (AssetAssessment.stage == "candidate") | AssetAssessment.coingecko_id.in_(ids))).all()
    found = {r[0] for r in rows}
    return {**{c.symbol: c.name for c in mine if c.coingecko_id not in found and "wallet" not in c.kinds[:1]}, **{r[1]: r[2] for r in rows}}


def check_news(db: Session, user: User, coins: dict[str, str], factory: channels.ChannelFactory) -> None:
    """A theft, a stop of withdrawals and the like that the headline itself puts next to a coin. One message for
    each story, however many outlets write it."""
    for sym, name in sorted(coins.items()):
        alias = news_svc.CoinAlias(sym, name)
        stories: list[tuple[frozenset[str], str, NewsItem]] = []
        for n in sorted({n.id: n for _, n in news_svc.recent_risk(db, sym, name)}.values(), key=lambda n: n.id):
            flag = next((x for x in news_svc.about_coin(n, alias) if news_svc.RISK_SEVERITY.get(x) == "critical"), None)
            words = news_trust._words(n.title)  # noqa: SLF001
            if flag and not any(f == flag and news_trust._same_story(words, w) for w, f, _ in stories):  # noqa: SLF001
                stories.append((words, flag, n))
        for _, flag, n in stories:
            label = news_svc.RISK_LABEL.get(flag, flag)
            sent = notifications.notify(
                db, user, "news", f"news:{sym}:{n.id}:{flag}", f"{sym}: {label}",
                f"Είδηση από {n.source}: «{n.title[:220]}». Έλεγξέ το πριν από οποιαδήποτε κίνηση.",
                severity="critical", link="/news", window=NEWS_WINDOW, factory=factory,
            )
            if sent:
                digest.remember(db, user, "coin", f"{sym}: είδηση κινδύνου ({label})")


def check_risk(db: Session, user: User, factory: channels.ChannelFactory) -> None:
    from app.services import risk

    ov = risk.overview(db, user)
    month = month_key(utcnow())
    for c in ov["checks"]:
        spec = RISK_TEXT.get((c["code"], c["state"]))
        if spec is None:
            continue
        if c["code"] == "monthly_budget" and not c["used"]:
            continue  # nothing was spent: the plan has no real money for this month, which is not a used-up budget
        severity, title, body = spec
        notifications.notify(
            db, user, "risk", f"risk:{c['code']}:{c['state']}:{month}", title, body,
            severity=severity, link="/risk", window=RISK_WINDOW, factory=factory,
        )


def check_btc_trend(db: Session, user: User, cycle: ResearchCycle, factory: channels.ChannelFactory) -> None:
    """One notification when Bitcoin's daily close crosses its EMA200 (compared with the last known side)."""
    state = ((cycle.market or {}).get("btc_trend") or {}).get("state")
    if state not in BTC_TREND_TEXT:
        return  # unknown is not news about the market
    key = f"btc_trend.told:{user.id}"  # not only the previous cycle: the app may have stopped before telling
    told = get_setting(db, key, None)
    before = told
    for m in () if told else db.scalars(select(ResearchCycle.market).where(ResearchCycle.id < cycle.id).order_by(ResearchCycle.id.desc()).limit(60)):
        before = ((m or {}).get("btc_trend") or {}).get("state")
        if before in BTC_TREND_TEXT:
            break
        before = None
    if told != state:
        set_setting(db, key, state)
        db.commit()
    if before == state or (before is None and state == "above"):
        _near_trend(db, user, cycle, factory)
        return
    severity, title, body = BTC_TREND_TEXT[state]
    if notifications.notify(db, user, "risk", f"btc_trend:{state}", title, body, severity=severity, link="/research",
                            window=BTC_TREND_WINDOW, factory=factory):
        digest.remember(db, user, "market", f"Το Bitcoin πέρασε {'πάνω' if state == 'above' else 'κάτω'} από τον μέσο όρο των 200 ημερών")


def _near_trend(db: Session, user: User, cycle: ResearchCycle, factory: channels.ChannelFactory) -> None:
    """Before the market changes side, not only after. Quiet for a week after a crossing: it is close then anyway."""
    t = (cycle.market or {}).get("btc_trend") or {}
    gap, up = t.get("gap_pct"), t.get("state") == "above"
    now = utcnow()
    if gap is None or abs(gap) >= NEAR_TREND or _told_lately(db, user, "btc_trend:", now - NEAR_TREND_WINDOW):
        return
    title = f"Το Bitcoin είναι κοντά στην αλλαγή τάσης ({abs(gap):.1f}% {'πάνω' if up else 'κάτω'} από τον μέσο όρο των 200 ημερών)".replace(".", ",")
    body = ("Αν κλείσει από κάτω, ο κανόνας σταματά τα νέα σήματα και βγαίνει από θέσεις. Δεν είναι ώρα για βιαστική αγορά: περίμενε να ξεκαθαρίσει."
            if up else "Αν κλείσει από πάνω, ο κανόνας επιτρέπει ξανά νέα σήματα. Μέχρι τότε δεν αλλάζει τίποτα.")
    notifications.notify(db, user, "risk", "btc_near", title, body, severity="info", link="/market", window=NEAR_TREND_WINDOW, factory=factory, now=now)


def check_spend_requests(db: Session, user: User, factory: channels.ChannelFactory) -> None:
    for r in db.scalars(select(SpendRequest).where(SpendRequest.status == "pending")).all():
        notifications.notify(
            db, user, "spend", f"spend:{r.id}",
            "Κανόνας #1: αίτημα έγκρισης εξόδου",
            f"Η υπηρεσία «{r.provider_key}» ζητά έως {eur(r.monthly_amount_eur)} τον μήνα. "
            "Χωρίς δική σου απάντηση η απάντηση είναι όχι και δεν πληρώνεται τίποτα.",
            severity="warning", link="/rule-1", window=SPEND_WINDOW, factory=factory,
        )


class StepsFailed(RuntimeError):
    """Some checks of a job could not run. The others did; the page of the system's health says which."""


class _Steps:
    """Runs the checks one after the other. One that breaks does not stop the rest, and is not hidden either."""

    def __init__(self, db: Session) -> None:
        self.db, self.failed = db, dict[str, None]()

    def __call__(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        try:
            fn(self.db, *args, **kwargs)
        except Exception:  # noqa: BLE001 - recorded, automation must never break research
            self.db.rollback()
            name = getattr(fn, "__name__", str(fn))
            self.failed[name] = None
            log.warning("Automation step %s failed", name, exc_info=True)

    def done(self) -> None:
        if self.failed:
            raise StepsFailed(f"Δεν ολοκληρώθηκαν: {', '.join(self.failed)}")


def after_cycle(
    db: Session, cycle_id: int, factory: channels.ChannelFactory = channels.default_factory
) -> None:
    cycle = db.get(ResearchCycle, cycle_id)
    if cycle is None:
        return
    step = _Steps(db)
    for user in _owners(db):
        if cycle.status == "failed":
            step(notifications.notify, user, "system", "cycle_failed", "Ο κύκλος έρευνας απέτυχε",
                 "Θα ξαναδοκιμάσει αυτόματα σε 30 λεπτά. Αν συνεχίσει, δες τις Πηγές Δεδομένων.",
                 severity="warning", link="/research", window=CYCLE_FAILED_WINDOW, factory=factory)
            continue
        step(check_entry, user, cycle, factory)
        step(check_opportunities, user, cycle, factory)
        step(check_btc_trend, user, cycle, factory)
        step(check_watchlist, user, factory)
        step(check_holdings, user, factory)
        step(check_guard, user, factory)
        step(check_supply, user, factory)
        step(lambda db, u: check_news(db, u, _followed(db, u, cycle), factory), user)
        step(check_risk, user, factory)
        step(check_spend_requests, user, factory)
        step(digest.tidy, user)
    step.done()


def _safe(fn, db: Session, *args, **kwargs):  # type: ignore[no-untyped-def]
    try:
        return fn(db, *args, **kwargs)
    except Exception:  # noqa: BLE001 - automation must never break research
        db.rollback()
        log.warning("Automation step %s failed", getattr(fn, "__name__", fn), exc_info=True)
        return None


def ensure_daily_report(
    db: Session, now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory
) -> object:
    now = now or utcnow()
    if not daily_report.hour_passed(db, now):
        return jobs.SKIPPED
    # The report may already exist (opened early from the app): its notification is still due.
    key = f"daily:{daily_report.athens_day(now).isoformat()}"
    told = set(db.scalars(select(Notification.user_id).where(Notification.dedup_key == key)).all())
    waiting = [u for u in _owners(db) if u.id not in told]
    if not waiting and not daily_report.is_due(db, now):
        return jobs.SKIPPED
    r = daily_report.build(db, now)
    if r is None:
        return jobs.SKIPPED
    lines = r.data.get("headlines") or []
    for user in waiting:
        mine = _safe(digest.message, db, user, now) or []  # the owner's coins and limits first, without amounts
        _safe(notifications.notify, db, user, "daily", key,
              f"Ημερήσια σύνοψη {r.day.strftime('%d/%m')}", "\n".join([*mine, *lines[: max(2, 5 - len(mine))]]) or "Δες τη σύνοψη στην εφαρμογή.",
              link="/intelligence", window=timedelta(days=2), factory=factory, now=now)
        _safe(digest.keep_morning, db, user, now, bool(notifications.get_prefs(db, user)["kinds"].get("daily")))


UPDATES = (("noon", 14, 18, "Μεσημέρι"), ("evening", 20, 24, "Βράδυ"))  # Athens: from, until


def run_updates(db: Session, now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory) -> object:
    """Twice a day after the morning digest: a message only when something important is new since the last
    one. A computer that was off does not catch up: the evening says it."""
    now = now or utcnow()
    here = athens_local(now)
    slot = next(((key, word) for key, start, end, word in UPDATES if start <= here.hour < end), None)
    if slot is None:
        return jobs.SKIPPED
    done = 0
    for user in _owners(db):
        setting, this = f"update.looked:{user.id}", f"{here.date().isoformat()}:{slot[0]}"
        if get_setting(db, setting, None) == this:
            continue
        lines, count = digest.fresh(db, user, now)
        set_setting(db, setting, this)
        db.commit()
        done += 1
        if lines:
            notifications.notify(
                db, user, "update", f"update:{this}", f"{slot[1]}: {'ένα σημαντικό νέο' if count == 1 else f'{count} σημαντικά νέα'}",
                "\n".join(lines), link="/", window=timedelta(days=2), factory=factory, now=now,
            )
    return done or jobs.SKIPPED


def run_security(db: Session, now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory) -> object:
    return account_safety.watch(db, _owners(db), now, factory) or jobs.SKIPPED


OUTCOMES_EVERY = timedelta(minutes=15)
JOURNAL_NEWS = timedelta(days=7)
_last_outcomes: datetime | None = None


def run_outcomes(db: Session, now: datetime | None = None, factory: outcomes.SourceFactory = outcomes.default_source) -> int:
    """Phase 6: evaluate due signal outcomes, at most every OUTCOMES_EVERY (one process)."""
    global _last_outcomes
    now = now or utcnow()
    if _last_outcomes is not None and timedelta(0) <= now - _last_outcomes < OUTCOMES_EVERY:
        return jobs.SKIPPED  # type: ignore[return-value]
    _last_outcomes = now
    return outcomes.run(db, factory, now)


_last_prices: datetime | None = None


def run_prices(
    db: Session, now: datetime | None = None, prices: paper.PriceFactory = paper.default_prices,
    factory: channels.ChannelFactory = channels.default_factory,
) -> object:
    """Between two research cycles: fresh prices for the coins the owner holds or follows, then the
    same checks as after a cycle (the owner's price levels and the invalidation levels)."""
    from app.services import portfolio

    global _last_prices
    now = now or utcnow()
    if _last_prices and timedelta(0) <= now - _last_prices < live_prices.CHECK_EVERY:
        return jobs.SKIPPED
    _last_prices = now
    owners = _owners(db)
    coins = set(own_coins.to_analyse(db))  # bought, in a wallet, on paper, watched
    if not coins:
        return jobs.SKIPPED
    known = {c: q.price_eur for c, q in portfolio.latest_quotes(db, sorted(coins)).items()}
    src, close = prices()
    try:
        fresh = live_prices.refresh(db, coins, src, known, now)
    finally:
        close()
    step = _Steps(db)
    for u in owners if fresh else ():
        step(check_watchlist, u, factory, now)
        step(check_holdings, u, factory)
        step(check_guard, u, factory, now)
        step(check_moves, u, factory, now)
    step.done()
    return fresh


PULSE_RETRY = timedelta(minutes=10)
_last_pulse: datetime | None = None


def run_pulse(db: Session, now: datetime | None = None, prices: paper.PriceFactory = paper.default_prices) -> object:
    """Every hour: the technical picture of the owner's own coins, read again from fresh candles."""
    global _last_pulse
    now = now or utcnow()
    if _last_pulse and timedelta(0) <= now - _last_pulse < pulse.EVERY:
        return jobs.SKIPPED
    coins = own_coins.to_analyse(db)
    if not coins:
        return jobs.SKIPPED
    _last_pulse = now - pulse.EVERY + PULSE_RETRY  # until it is known to have worked
    src, close = prices()
    try:
        done = pulse.refresh(db, coins, src, now)
    finally:
        close()
    _last_pulse = now
    return done


GUARD_RETRY = timedelta(minutes=10)
_last_guard: datetime | None = None


def run_guard(
    db: Session, now: datetime | None = None, prices: paper.PriceFactory = paper.default_prices,
    factory: channels.ChannelFactory = channels.default_factory,
) -> object:
    """Every hour: the trailing stops of what was bought, and what all of them mean together."""
    from app.services import portfolio

    global _last_guard
    now = now or utcnow()
    owners = _owners(db)
    if _last_guard and timedelta(0) <= now - _last_guard < guard.EVERY and not any(guard.waiting(db, u) for u in owners):
        return jobs.SKIPPED
    if not any(guard.opened(txs := portfolio.transactions(db, u)) or guard.pause_until(txs, now) for u in owners):
        return jobs.SKIPPED
    _last_guard = now - guard.EVERY + GUARD_RETRY  # until it is known to have worked
    src, close = prices()
    try:
        done = guard.refresh(db, owners, src, now)
    finally:
        close()
    step = _Steps(db)
    for u in owners:
        step(check_guard, u, factory, now)
        step(check_guard_risk, u, factory, now)
    step.done()
    _last_guard = now
    return done


def run_autopaper(
    db: Session, now: datetime | None = None, prices: paper.PriceFactory = paper.default_prices,
    factory: channels.ChannelFactory = channels.default_factory,
) -> object:
    """After a scan: the new signals become positions with virtual money, for whoever turned it on."""
    now = now or utcnow()
    on = [u for u in _owners(db) if autopaper.state(paper.active_account(db, u))["on"]]
    if not on:
        return jobs.SKIPPED
    src, close = prices()
    try:
        bought = [(u, t) for u in on for t in autopaper.run(db, u, src, now)]
    finally:
        close()
    for user, t in bought:
        notifications.notify(
            db, user, "paper", f"autopaper:{t.id}", f"Αυτόματος πιλότος: εικονική αγορά {t.symbol}",
            "Ένα νέο σήμα έγινε θέση με εικονικά χρήματα, με stop και τον κανόνα της εφαρμογής. Τα αληθινά χρήματα δεν αγγίζονται ποτέ.",
            severity="info", link="/paper", factory=factory, now=now,
        )
    return len(bought)


def run_paper(
    db: Session, now: datetime | None = None, prices: paper.PriceFactory = paper.default_prices,
    factory: channels.ChannelFactory = channels.default_factory,
) -> int:
    """Phase 6: paper stops / targets. Each automatic close is a notification (no amounts)."""
    closed = paper.run(db, prices, now)
    for acc, t in closed:
        user = db.get(User, acc.user_id)
        if user is None:
            continue
        label = PAPER_CLOSE_EL.get(t.reason, "αυτόματα")
        notifications.notify(
            db, user, "paper", f"paper:{t.id}", f"Paper trading: {t.symbol} έκλεισε {label}",
            "Μια εικονική θέση έκλεισε αυτόματα. Μόνο στο paper trading: τα αληθινά χρήματα δεν αγγίζονται ποτέ.",
            severity="info", link="/paper", factory=factory, now=now,
        )
    return len(closed)


JOURNAL_EVERY = timedelta(minutes=15)
_last_journal: datetime | None = None


def run_journal(
    db: Session, now: datetime | None = None, source: outcomes.SourceFactory = outcomes.default_source,
    factory: channels.ChannelFactory = channels.default_factory,
) -> object:
    """Measure the decisions that came due, at most every JOURNAL_EVERY (one process). The message
    never says how the decision went: that, and the owner's own words, stay inside the app."""
    global _last_journal
    now = now or utcnow()
    if _last_journal is not None and timedelta(0) <= now - _last_journal < JOURNAL_EVERY:
        return jobs.SKIPPED
    if not journal.due(db, now):
        return jobs.SKIPPED
    _last_journal = now
    fetch, close = source()
    try:
        ready = journal.run(db, fetch, now)
    finally:
        close()
    for r in ready:
        user = db.get(User, r.user_id)
        # Only a review day that has just come: catching up on an old decision is not news.
        if user is None or now - (r.decided_at + timedelta(days=r.horizon_days)) > JOURNAL_NEWS:
            continue
        notifications.notify(
            db, user, "journal", f"journal:{r.id}", f"Πέρασαν {r.horizon_days} ημέρες από μια απόφασή σου ({r.symbol})",
            "Δες τι έκανε η τιμή από τότε και γράψε τι έμαθες.",
            link="/journal", window=timedelta(days=365), factory=factory, now=now,
        )
    return len(ready)


WEEKLY_EVERY = timedelta(minutes=10)
_last_weekly: datetime | None = None


def run_weekly(
    db: Session, now: datetime | None = None, prices: paper.PriceFactory = paper.default_prices,
    factory: channels.ChannelFactory = channels.default_factory,
) -> object:
    """The assistant's weekly review when due (looked at every WEEKLY_EVERY, one process).
    The message carries market facts only: the owner's own results stay inside the app."""
    global _last_weekly
    now = now or utcnow()
    if _last_weekly is not None and timedelta(0) <= now - _last_weekly < WEEKLY_EVERY:
        return jobs.SKIPPED
    _last_weekly = now
    written = weekly.run(db, _owners(db), prices, now)
    for user, r in written:
        lines = [ln for s in r.data["sections"] if s["key"] in ("market", "research") for ln in s["lines"][:2]]
        notifications.notify(
            db, user, "weekly", f"weekly:{r.week_end.isoformat()}", f"Η εβδομάδα σου έως {r.week_end.strftime('%d/%m')} είναι έτοιμη",
            "\n".join([*lines, "Τα αποτελέσματά σου και τι μένει να κάνεις είναι μέσα στην εφαρμογή."]),
            link="/weekly", window=timedelta(days=30), factory=factory, now=now,
        )
    return len(written) if written else jobs.SKIPPED


def run_backups(db: Session, now: datetime | None = None,
                factory: channels.ChannelFactory = channels.default_factory) -> object:
    """Phase 7: the scheduled encrypted backup when due. A failure is a notification."""
    now = now or utcnow()
    if not backups.is_due(db, now):
        return jobs.SKIPPED
    try:
        return backups.create(db, "scheduled", now)
    except backups.BackupError as e:
        for user in _owners(db):
            _safe(notifications.notify, db, user, "system", "backup_failed", "Το αυτόματο backup απέτυχε", str(e),
                  severity="warning", link="/security#backups", factory=factory, now=now)
        raise


def run_drill(db: Session, now: datetime | None = None,
              factory: channels.ChannelFactory = channels.default_factory) -> object:
    """Phase 7: the weekly restore drill on the newest backup. A failure is a notification."""
    now = now or utcnow()
    if not backups.drill_due(db, now):
        return jobs.SKIPPED
    try:
        return backups.drill(db, "scheduled", now=now)
    except backups.BackupError as e:
        for user in _owners(db):
            _safe(notifications.notify, db, user, "system", "drill_failed", "Η δοκιμή επαναφοράς του backup απέτυχε", str(e),
                  severity="critical", link="/security#backups", factory=factory, now=now)
        raise


COMPACT_EVERY = timedelta(hours=1)
_last_compact: datetime | None = None


def run_compaction(db: Session, now: datetime | None = None) -> object:
    """Old scans' rejected coins, packed without losing anything (services/archive.py)."""
    global _last_compact
    now = now or utcnow()
    if _last_compact is not None and timedelta(0) <= now - _last_compact < COMPACT_EVERY:
        return jobs.SKIPPED
    _last_compact = now
    return archive.run(db, now) or jobs.SKIPPED


def run_landscape(db: Session) -> object:
    """Networks and sectors, when the last reading is old. On its own thread: it takes a few minutes."""
    if not get_settings().research_enrich_after_cycle or not landscape.due(db):
        return jobs.SKIPPED
    landscape.refresh_in_background()
    return jobs.SKIPPED  # the thread records how it went


def run_race(db: Session, now: datetime | None = None) -> object:
    """The two rules side by side, once a day after the daily close. On its own thread."""
    if get_settings().research_enrich_after_cycle and race.due(db, now):
        race.refresh_in_background()
    return jobs.SKIPPED  # the thread records how it went


def run_wallets(
    db: Session, now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory,
    explorer: wallets.ExplorerFactory = wallets.default_explorer, gecko: wallets.GeckoFactory = wallets.default_gecko,
) -> object:
    """Watched addresses, every few hours. The message says which one moved, never how much."""
    now = now or utcnow()
    done = 0
    for user in _owners(db):
        for w in db.scalars(select(Wallet).where(Wallet.user_id == user.id).order_by(Wallet.id)).all():
            if not wallets.due(w, now):
                continue
            done += 1
            if wallets.check(db, w, explorer, gecko):
                title = f"Κίνηση στο πορτοφόλι «{w.data['label']}»"
                notifications.notify(
                    db, user, "wallet", f"wallet:{w.id}:{now.isoformat()}", title,
                    "Άλλαξε το υπόλοιπό του από την τελευταία φορά. Αν δεν το περίμενες, δες το αμέσως.",
                    severity="warning", link="/wallets", window=timedelta(hours=1), factory=factory, now=now,
                )
                digest.remember(db, user, "wallet", title, now=now)
    return done or jobs.SKIPPED


PATIENCE_EVERY = timedelta(minutes=15)
_last_patience: datetime | None = None


def run_patience(
    db: Session, now: datetime | None = None, source: outcomes.SourceFactory = outcomes.default_source,
    factory: channels.ChannelFactory = channels.default_factory,
) -> object:
    """A wait that ended is told at once; what the price did meanwhile is read a little later. The plan's day, too."""
    global _last_patience
    now = now or utcnow()
    n = cooling.tell(db, now, factory) + monthly_plan.run(db, now, factory)
    if cooling.due(db, now) and (_last_patience is None or not timedelta(0) <= now - _last_patience < PATIENCE_EVERY):
        _last_patience = now
        fetch, close = source()
        try:
            n += cooling.measure(db, fetch, now)
        finally:
            close()
    return n or jobs.SKIPPED


def run_revolut(
    db: Session, now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory,
    link: revolut_link.Factory = revolut_link.default_factory,
) -> object:
    """New movements of the connected Revolut X account, every hour. Read only."""
    for user in _owners(db):
        return revolut_link.run(db, user, link, now=now, channel=factory)
    return jobs.SKIPPED


def _flush_all(db: Session, factory: channels.ChannelFactory, now: datetime | None) -> None:
    _safe(push.last_words, db)
    for user in _owners(db):
        notifications.flush_held(db, user, factory, now)


def tick(now: datetime | None = None, factory: channels.ChannelFactory = channels.default_factory) -> None:
    """Every scheduler tick: the daily report when due, messages held during quiet hours,
    signal outcomes and decisions that came due, paper-trading stops, backups and the restore drill.
    Each step is recorded for the System Health page and can never stop the others."""
    with session_factory()() as db:
        # First of all: the stops live in memory, and the morning digest must not say «nothing urgent» before
        # they have been read.
        jobs.run(db, "guard", run_guard, now, paper.default_prices, factory, sensitive=True)
        jobs.run(db, "reminders", reminders.run, now, factory, sensitive=True)
        jobs.run(db, "daily_report", ensure_daily_report, now, factory)
        jobs.run(db, "notifications", _flush_all, factory, now)
        jobs.run(db, "security", run_security, now, factory)
        jobs.run(db, "outcomes", run_outcomes, now)
        jobs.run(db, "pulse", run_pulse, now, paper.default_prices, sensitive=True)
        jobs.run(db, "prices", run_prices, now, paper.default_prices, factory, sensitive=True)
        jobs.run(db, "paper", run_paper, now, paper.default_prices, factory, sensitive=True)
        jobs.run(db, "patience", run_patience, now, outcomes.default_source, factory, sensitive=True)
        jobs.run(db, "revolut", run_revolut, now, factory, sensitive=True)
        jobs.run(db, "journal", run_journal, now, outcomes.default_source, factory, sensitive=True)
        jobs.run(db, "weekly", run_weekly, now, paper.default_prices, factory, sensitive=True)
        jobs.run(db, "backup", run_backups, now, factory, sensitive=True)
        jobs.run(db, "drill", run_drill, now, factory, sensitive=True)
        jobs.run(db, "improvements", improvements.tick, now, factory)
        jobs.run(db, "new_version", updates.tick, now, factory)
        jobs.run(db, "compact", run_compaction, now)
        jobs.run(db, "wallets", run_wallets, now, factory, sensitive=True)
        jobs.run(db, "updates", run_updates, now, factory, sensitive=True)
        jobs.run(db, "truth", truth.refresh, outcomes.default_source, now)
        jobs.run(db, "landscape", run_landscape)
        jobs.run(db, "race", run_race, now)
        jobs.run(db, "phone", phone_link.tick_in_background, now, factory, sensitive=True)  # last: the copy has what was just done


def run_after_cycle(cycle_id: int) -> None:
    with session_factory()() as db:
        jobs.run(db, "after_cycle", after_cycle, cycle_id)
        if not on_phone():  # the computer keeps the paper account: two of them would buy the same signal twice
            jobs.run(db, "autopaper", run_autopaper, sensitive=True)
        _safe(notifications.prune, db)
