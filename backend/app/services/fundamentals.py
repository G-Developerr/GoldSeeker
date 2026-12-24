"""Fundamentals of one asset (Phase 3): tokenomics, DeFi activity, code activity, red flags.

Everything comes from free public sources and is cached in `asset_fundamentals` for a day.
A value a source does not provide stays None and is shown as "—": never estimated.
Red flags are informative in Phase 3; the multi-factor score that weighs them is Phase 4.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import AssetAssessment, AssetFundamentals, AssetSparkline, SupplySnapshot
from app.providers.base import ProviderError
from app.providers.coingecko import CoinGecko, MarketRow
from app.providers.defillama import DefiEntity, DefiLlama, Hack
from app.providers.github import GitHub, parse_repo
from app.providers.registry import record_status
from app.services import news, supply

FRESH_FOR = timedelta(hours=24)
RETRY_FAILED_AFTER = timedelta(minutes=30)
LLAMA_INDEX_TTL_S = 12 * 3600

# Red-flag thresholds (documented in docs/RESEARCH.md).
FDV_DILUTION_WARN = 3.0  # FDV more than 3x market cap: most coins not yet in circulation
TVL_DROP_WARN_PCT = -30.0
TVL_DROP_CRITICAL_PCT = -50.0
CODE_STALE_DAYS = 180
HACK_RECENT_DAYS = 90
HACK_PAST_DAYS = 365
HACKS_KEPT = 5
REPOS_TRIED = 3  # GitHub allows 60 questions an hour without a key


@dataclass
class Phase3Providers:
    coingecko: CoinGecko
    defillama: DefiLlama
    github: GitHub

    def close(self) -> None:
        for p in (self.coingecko, self.defillama, self.github):
            p.close()


Phase3Factory = Callable[[], Phase3Providers]


def default_phase3() -> Phase3Providers:
    from app.core.config import get_settings

    s = get_settings()
    return Phase3Providers(
        coingecko=CoinGecko(api_key=s.coingecko_api_key or None, on_status=record_status),
        defillama=DefiLlama(on_status=record_status),
        github=GitHub(on_status=record_status),
    )


_llama_lock = threading.Lock()
_llama: tuple[float, dict[str, DefiEntity]] | None = None
_hacks: tuple[float, list[Hack]] | None = None


def clear_cache() -> None:
    global _llama, _hacks
    with _llama_lock:
        _llama = _hacks = None


def llama_index(provider: DefiLlama) -> dict[str, DefiEntity]:
    global _llama
    with _llama_lock:
        if _llama and time.monotonic() - _llama[0] < LLAMA_INDEX_TTL_S:
            return _llama[1]
    index = provider.build_index()
    with _llama_lock:
        _llama = (time.monotonic(), index)
    return index


def hacks_of(provider: DefiLlama, entity: DefiEntity) -> list[Hack]:
    """The breaches DeFiLlama ties to this project itself. Matched by its own ids, never by a similar name; a
    blockchain only when the blockchain was the target (an application on it is not its fault)."""
    global _hacks
    with _llama_lock:
        known = _hacks[1] if _hacks and time.monotonic() - _hacks[0] < LLAMA_INDEX_TTL_S else None
    if known is None:
        known = provider.hacks()
        with _llama_lock:
            _hacks = (time.monotonic(), known)
    if entity.kind == "chain":
        name = entity.name.casefold()
        return [h for h in known if h.target in ("Chain", "Layer 1") and h.name.casefold() == name]
    mine = {entity.llama_id, *entity.children}
    return [h for h in known if mine & set(h.ids)]


def _pct(new: float | None, old: float | None) -> float | None:
    if new is None or not old:
        return None
    return round((new / old - 1) * 100, 2)


def supply_change(db: Session, coingecko_id: str) -> tuple[float | None, int]:
    """30-day change of circulating supply from our own daily snapshots, and days of history."""
    rows = db.scalars(
        select(SupplySnapshot)
        .where(SupplySnapshot.coingecko_id == coingecko_id)
        .order_by(SupplySnapshot.day.desc())
        .limit(40)
    ).all()
    rows = [r for r in rows if r.circulating]
    if len(rows) < 2:
        return None, len(rows)
    latest = rows[0]
    span = (latest.day - rows[-1].day).days
    if span < 28:
        return None, span
    # Snapshots are taken only while the app runs, so there can be gaps: compare with a snapshot
    # 28-40 days old (closest to 30), never with an older one labelled as "30 days".
    window = [r for r in rows if 28 <= (latest.day - r.day).days <= 40]
    if not window:
        return None, span
    base = min(window, key=lambda r: abs((latest.day - r.day).days - 30))
    return _pct(latest.circulating, base.circulating), span


def unknown_sources(row: AssetFundamentals) -> list[str]:
    """Sources that failed and have no older value either: what they would say is unknown, which is
    not the same as "nothing wrong" (a coin that simply has no DeFi activity is known)."""
    data = row.data or {}
    out = [] if data.get("detail") else ["CoinGecko"]
    defi_unknown = data.get("defi_unknown", "DeFiLlama" in (row.errors or []) and data.get("defi") is None)
    if defi_unknown:
        out.append("DeFiLlama")
    if data.get("hacks_unknown"):
        out.append("DeFiLlama Hacks")
    if data.get("github_repo") and not data.get("github"):
        out.append("GitHub")
    return out


def collect(db: Session, coingecko_id: str, p: Phase3Providers) -> AssetFundamentals:
    data: dict[str, Any] = {"defi": None, "github": None, "detail": None, "hacks": None}
    errors: list[str] = []
    row = db.get(AssetFundamentals, coingecko_id)
    old: dict[str, Any] = (row.data or {}) if row is not None else {}
    old_unknown = unknown_sources(row) if row is not None else ["CoinGecko", "DeFiLlama", "GitHub"]
    try:
        detail = p.coingecko.coin_detail(coingecko_id)
        data["detail"] = asdict(detail)
    except ProviderError:
        detail = None
        errors.append("CoinGecko")
    data["supply"] = old.get("supply")
    if detail is not None:  # the same source did not answer just now: it is not asked twice
        try:
            data["supply"] = supply.read(p.coingecko.supply_history(coingecko_id))
        except ProviderError:
            errors.append("CoinGecko Supply")
    try:
        entity = llama_index(p.defillama).get(coingecko_id)
        if entity is not None:
            data["defi"] = {
                "kind": entity.kind,
                "name": entity.name,
                "url": entity.url,
                "tvl_usd": entity.tvl,
                "tvl_change_7d_pct": _pct(entity.tvl, entity.tvl_prev_week),
                "tvl_change_30d_pct": _pct(entity.tvl, entity.tvl_prev_month),
                "fees_30d_usd": entity.fees_30d,
                "revenue_30d_usd": entity.revenue_30d,
            }
            try:
                data["hacks"] = [
                    {"day": h.day.date().isoformat(), "name": h.name, "amount_usd": h.amount_usd,
                     "returned_usd": h.returned_usd, "kind": h.kind}
                    for h in hacks_of(p.defillama, entity)[:HACKS_KEPT]
                ]
            except ProviderError:
                errors.append("DeFiLlama Hacks")
    except ProviderError:
        errors.append("DeFiLlama")
    if detail is not None:
        repos = [f"{r[0]}/{r[1]}" for u in detail.github_repos if (r := parse_repo(u))][:REPOS_TRIED]
    else:  # the link comes from CoinGecko: when it does not answer, the last known one still holds
        repos = [old["github_repo"]] if old.get("github_repo") else []
    known = old.get("github_repo")
    data["github_repo"] = known if known in repos else repos[0] if repos else None
    act, chosen, unanswered = None, None, False
    for repo in repos:  # the first one still in use: projects leave old, archived code in the list
        try:
            found = p.github.activity(*repo.split("/", 1))
        except ProviderError:
            unanswered = True
            continue
        if act is None or not found.archived:
            act, chosen = found, repo
        if not found.archived:
            break
    if act is not None and not (act.archived and unanswered):
        data["github_repo"] = chosen
        data["github"] = {**asdict(act), "pushed_at": act.pushed_at.isoformat() if act.pushed_at else None}
    elif repos:  # "archived" is said only when every repository answered so
        errors.append("GitHub")

    now = utcnow()
    data["attempted_at"] = now.isoformat()
    # Keep the last good value of a source that failed this time.
    if "CoinGecko" in errors:
        data["detail"] = old.get("detail")
    if "DeFiLlama" in errors:
        data["defi"] = old.get("defi")
    if "DeFiLlama" in errors or "DeFiLlama Hacks" in errors:
        data["hacks"] = old.get("hacks")
    # None with a DeFiLlama page = not known yet; None without one = DeFiLlama does not follow this coin.
    data["hacks_unknown"] = data["defi"] is not None and data["hacks"] is None
    if "GitHub" in errors and data["github_repo"] == old.get("github_repo"):
        data["github"] = old.get("github")
    data["defi_unknown"] = "DeFiLlama" in errors and "DeFiLlama" in old_unknown
    if row is None:
        row = AssetFundamentals(coingecko_id=coingecko_id)
        db.add(row)
        row.retrieved_at = now  # failed sources show as missing (errors) and are retried soon
    elif not errors:
        row.retrieved_at = now  # an update with a failed source keeps that source's older value
    row.data, row.errors = data, errors
    try:
        db.commit()
    except IntegrityError:  # another thread stored this coin meanwhile
        db.rollback()
        return db.get(AssetFundamentals, coingecko_id) or row
    return row


def _fresh(row: AssetFundamentals) -> bool:
    now = utcnow()
    if not {"hacks_unknown", "supply"} <= set(row.data or {}):  # an older version did not ask about them
        return False
    if row.errors:
        attempted = (row.data or {}).get("attempted_at")
        return bool(attempted) and now - datetime.fromisoformat(attempted) < RETRY_FAILED_AFTER
    return now - row.retrieved_at < FRESH_FOR


_collect_lock = threading.Lock()


def get_or_refresh(
    db: Session, coingecko_id: str, factory: Phase3Factory, force: bool = False
) -> AssetFundamentals:
    row = db.get(AssetFundamentals, coingecko_id)
    if row is not None and not force and _fresh(row):
        return row
    with _collect_lock:
        if not force:
            db.expire_all()
            row = db.get(AssetFundamentals, coingecko_id)
            if row is not None and _fresh(row):  # fetched by another request while we waited
                return row
        p = factory()
        try:
            return collect(db, coingecko_id, p)
        finally:
            p.close()


def red_flags(
    view: dict[str, Any], news_risk: list[str], its_own: set[str] | None = None
) -> list[dict[str, str]]:
    """`its_own`: the risks that a title puts on this coin. The others were only mentioned next to it."""
    flags: list[dict[str, str]] = []

    def add(code: str, label: str, severity: str = "warning") -> None:
        flags.append({"code": code, "label": label, "severity": severity})

    for code in sorted(set(news_risk), key=lambda c: news.RISK_SEVERITY.get(c) != "critical"):
        label = news.RISK_LABEL.get(code, code)
        if its_own is None or code in its_own:
            severity = news.RISK_SEVERITY.get(code, "warning")
            add(f"news_{code}", f"Είδηση τελευταίων 72 ωρών: {label}", severity)
        else:
            add(f"news_{code}", f"Το αναφέρει είδηση με κίνδυνο ({label}), ίσως για άλλο έργο")
    t = view["tokenomics"]
    if t["fdv_to_mcap"] is not None and t["fdv_to_mcap"] >= FDV_DILUTION_WARN:
        add(
            "dilution",
            f"Κυκλοφορεί μόνο το {100 / t['fdv_to_mcap']:.0f}% της συνολικής προσφοράς: "
            "πιθανή μελλοντική πίεση πώλησης",
        )
    if view["supply"]:
        flags += supply.flags(view["supply"], utcnow().date())
    elif t["supply_change_30d_pct"] is not None and t["supply_change_30d_pct"] >= supply.GROWTH_PCT:
        add("inflation", supply.grew(t["supply_change_30d_pct"]))
    d = view["defi"]
    if d and d["tvl_change_30d_pct"] is not None:
        if d["tvl_change_30d_pct"] <= TVL_DROP_CRITICAL_PCT:
            add(
                "tvl_collapse",
                f"Η κλειδωμένη αξία (TVL) έπεσε {d['tvl_change_30d_pct']:.0f}% σε 30 ημέρες",
                "critical",
            )
        elif d["tvl_change_30d_pct"] <= TVL_DROP_WARN_PCT:
            add("tvl_drop", f"Η κλειδωμένη αξία (TVL) έπεσε {d['tvl_change_30d_pct']:.0f}% σε 30 ημέρες")
    flags += _hack_flags(view.get("hacks") or [], (d or {}).get("tvl_usd"))
    g = view["github"]
    if g:
        if g["archived"]:
            add("code_archived", "Το αποθετήριο κώδικα είναι αρχειοθετημένο")
        elif g["pushed_at"] and utcnow() - _parse(g["pushed_at"]) > timedelta(days=CODE_STALE_DAYS):
            add("code_stale", f"Καμία αλλαγή στον κώδικα για πάνω από {CODE_STALE_DAYS} ημέρες")
    return flags


def _usd(v: float) -> str:
    return f"{v / 1e6:.1f}".replace(".", ",") + " εκατ. $" if v >= 1e6 else f"{v:,.0f} $".replace(",", ".")


def _hack_flags(hacks: list[dict[str, Any]], tvl: float | None) -> list[dict[str, str]]:
    """At most one flag: the worst. Serious = at least 1 % of what is locked there now or
    $10 million, or a size nobody knows. A serious one of the last 90 days is a veto: the cause is
    rarely certain that soon."""
    today = utcnow().date()
    out: list[dict[str, str]] = []
    for h in hacks:
        day = datetime.fromisoformat(h["day"]).date()
        age = (today - day).days
        amount = h["amount_usd"]
        if age > HACK_PAST_DAYS:
            continue
        serious = amount is None or amount >= 1e7 or (amount >= tvl * 0.01 if tvl else amount >= 1e6)
        lost = "άγνωστο ποσό" if amount is None else _usd(amount)
        label = f"Παραβίαση ασφάλειας στις {day:%d/%m/%Y} ({lost})"
        if age <= HACK_RECENT_DAYS and serious:
            return [{"code": "recent_hack", "label": label, "severity": "critical"}]
        if not out and (serious or age <= HACK_RECENT_DAYS):
            out = [{"code": "past_hack", "label": label, "severity": "warning"}]
    return out


def _parse(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def view(db: Session, row: AssetFundamentals) -> dict[str, Any]:
    """API shape: cached source data + values computed now (supply history, red flags)."""
    data = row.data or {}
    detail = data.get("detail") or {}
    latest = db.scalar(
        select(AssetAssessment)
        .where(AssetAssessment.coingecko_id == row.coingecko_id)
        .order_by(AssetAssessment.cycle_id.desc())
        .limit(1)
    )
    circulating, total, max_supply = (detail.get(k) for k in ("circulating", "total", "max_supply"))
    mcap = detail.get("market_cap_eur") or (latest.market_cap_eur if latest else None)
    fdv = detail.get("fdv_eur")
    grown = data.get("supply")
    # The source's own year first; without it, what this computer counted day by day.
    own = supply_change(db, row.coingecko_id)
    change_30d, days = (grown["change_30d_pct"], grown["days"]) if grown else own
    out: dict[str, Any] = {
        "coingecko_id": row.coingecko_id,
        "retrieved_at": row.retrieved_at,
        "stale": utcnow() - row.retrieved_at > FRESH_FOR,
        "description": detail.get("description"),
        "categories": detail.get("categories") or [],
        "homepage": detail.get("homepage"),
        "defi": data.get("defi"),
        "hacks": data.get("hacks"),
        "github": data.get("github"),
        "github_repo": data.get("github_repo"),
        "tokenomics": {
            "circulating": circulating,
            "total": total,
            "max": max_supply,
            "market_cap_eur": mcap,
            "fdv_eur": fdv,
            "fdv_to_mcap": round(fdv / mcap, 2) if fdv and mcap else None,
            "circulating_pct_of_max": round(circulating / max_supply * 100, 1)
            if circulating and max_supply
            else None,
            "supply_change_30d_pct": change_30d,
            "supply_history_days": days,
        },
        "supply": grown,
        "errors": list(row.errors or []),
    }
    risk = news.recent_risk(db, latest.symbol, latest.name) if latest else []
    own: set[str] = set()
    if latest:
        alias = news.CoinAlias(latest.symbol, latest.name)
        own = {f for _, n in risk for f in news.about_coin(n, alias)}
    out["red_flags"] = red_flags(out, [code for code, _ in risk], own)
    return out


def record_market_rows(db: Session, rows: list[MarketRow]) -> None:
    """Called by each research cycle: daily supply snapshot + latest 7-day sparkline per coin.

    Only flushes: the caller commits (the research cycle wraps it in a savepoint)."""
    now = utcnow()
    today = now.date()
    ids = [r.coingecko_id for r in rows]
    have_today = set(
        db.scalars(
            select(SupplySnapshot.coingecko_id).where(
                SupplySnapshot.day == today, SupplySnapshot.coingecko_id.in_(ids)
            )
        ).all()
    )
    lines = {
        s.coingecko_id: s
        for s in db.scalars(select(AssetSparkline).where(AssetSparkline.coingecko_id.in_(ids)))
    }
    for r in rows:
        if r.circulating_supply and r.coingecko_id not in have_today:
            have_today.add(r.coingecko_id)
            db.add(
                SupplySnapshot(
                    coingecko_id=r.coingecko_id,
                    day=today,
                    circulating=r.circulating_supply,
                    total=r.total_supply,
                    max_supply=r.max_supply,
                    captured_at=now,
                )
            )
        if r.sparkline_7d:
            line = lines.get(r.coingecko_id)
            if line is None:
                line = AssetSparkline(coingecko_id=r.coingecko_id)
                db.add(line)
                lines[r.coingecko_id] = line
            line.points, line.retrieved_at = [round(v, 8) for v in r.sparkline_7d], now
    db.flush()
