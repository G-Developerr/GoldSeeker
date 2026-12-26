# GoldSeeker — Technical Architecture

GoldSeeker is a self-hosted, single-owner (multi-user ready) crypto research and
personal finance platform. Guiding principles, in priority order:

1. **Capital preservation first.** Hard limits live in code, never in prompts.
2. **Rule #1: no money is spent without the owner's explicit approval.**
3. **No fabricated data.** Unknown values stay unknown and are shown as such.
4. **Numbers come from deterministic code; AI interprets, it does not calculate.**
5. **Self-hostable and portable.** No dependency on a proprietary hosted platform.

## System overview

```
 Browser ──► Next.js (frontend, :3000)
               │  /api/* proxied (same-origin, SameSite=Strict cookie)
               ▼
            FastAPI (backend, :8000) ──► PostgreSQL (TimescaleDB later for candles)
               │
               ├─ services/finance_engine   deterministic money math (Phase 1)
               ├─ services/protection       hard capital-protection limits (Phase 1)
               ├─ services/spend_guard      Rule #1 enforcement (Phase 1)
               ├─ services/venues           trading venues + fee estimates (Phase 1)
               ├─ providers/*               free data adapters: CoinGecko, Binance, Kraken, Crypto.com (Phase 2)
               ├─ services/research         funnel scan, filters, technicals, signal ledger (Phase 2)
               ├─ services/scheduler        3-hour cycle, DB lock, stale-cycle recovery (Phase 2)
               ├─ services/agent_nlu        understands questions offline: topic, coins, numbers, follow-ups (0.10)
               ├─ services/agent_skills     read-only lookups that write the assistant's answers (0.10)
               ├─ services/agent_rules      everyday questions by their words: what the owner has, the app, platforms (0.31)
               ├─ services/agent_answers    their answers, from the owner's records and the stored research (0.31)
               ├─ services/agent_ahead      sales before they are made, reminders, the calendar, the owner's past (0.32)
               ├─ services/agent_care       tax, papers, waiting, the monthly plan, Revolut X (0.33)
               ├─ services/agent_pages      which page does what; labels equal the menu (0.31)
               └─ ai/*                      optional local LLM narrative; agents B–H (Phase 3–4)
```

## Components

| Layer | Technology | Notes |
|---|---|---|
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4 | Greek-first UI, dark/gold theme, responsive |
| API | FastAPI, Pydantic v2 | Typed schemas, strict validation (`extra="forbid"`) |
| Persistence | SQLAlchemy 2, Alembic | PostgreSQL in production; SQLite for tests/lite mode |
| Security | Argon2id, AES-256-GCM, TOTP | See [SECURITY.md](SECURITY.md) |
| Jobs | In-process asyncio scheduler + DB cycle lock with heartbeat | No overlapping cycles; a cycle silent for 30 min is marked failed |
| AI (Phase 2) | Provider-independent LLM interface | Local Ollama by default (free); paid models only via Rule #1 |
| Packaging | Docker Compose; desktop wrapper in Phase 8 | |

### Why the research numbers are not produced by the LLM

Indicators, scores, risk, position size, fees and probabilities are computed by
tested Python code. LLM agents summarise evidence, look for contradictions and
explain. Every agent output is structured (JSON schema) and cites sources. This
keeps the system reproducible and stops a model from "inventing" a probability.

## Backend layout

```
backend/
  app/
    core/       config, encryption, database types, password/TOTP helpers
    models/     SQLAlchemy models (one file per domain)
    schemas/    Pydantic payloads (financial profile, summaries)
    services/   business logic (pure where possible)
    api/        HTTP routers (thin: validation + calling services)
  alembic/      migrations (checked against the models in tests and CI)
  tests/        pytest suite (runs on SQLite and PostgreSQL)
```

## Key flows

**Financial profile approval.** `PUT /api/finance/profile/draft` stores a new
encrypted version with status `draft`. The UI shows a field-level diff and a
preview of the resulting limits. Only `POST /api/finance/profile/approve` makes
it `active`; the previous version becomes `superseded`. Nothing reads drafts for
calculations.

**Capital protection.** `finance_engine.compute_summary` derives: disposable
income, emergency-reserve target and gap, phase (`deficit` / `build_reserve` /
`invest`), monthly crypto cap, max monthly loss, exposure headroom. While the
reserve is incomplete the real-money cap is €0 (paper trading only). Limits are
rounded down; costs are rounded up.

**Rule #1.** Any code path that may cost money must call
`spend_guard.authorize_spend()` first and `record_spend()` after. Without an
active owner-approved budget with remaining room, authorisation raises
`SpendNotApproved`. Unanswered requests expire and count as rejections. The
ledger always records the real cost; overruns are audited and block further use.
`guarded_spend()` commits a row at the highest possible cost before the call is sent;
`record_spend(..., held)` turns it into the real cost and a refused call removes it. If the
app is closed or the database fails in between, the highest cost stays.
A paid call that was sent but never answered is recorded at the reserved maximum
and never retried automatically: it may have been billed.

**Venues.** Each venue has a fee model (maker/taker or flat), optional minimum
fee and spread estimate, limit-order support and MiCA status. One venue is
active; mode `active_only` or `cheapest_enabled` drives where recommendations
are priced (Phase 4). Unknown fees are `NULL` and fee estimates refuse to guess.

## Research engine — funnel design

Implemented in Phase 2 (`services/research.py`):

1. **Universe**: top 250 assets by market cap from CoinGecko (EUR prices).
2. **Filters** (`services/filters.py`): stablecoins, wrapped/staked derivatives,
   market cap < €50M, volume < €5M, volume/market-cap outside 0.002–1.5, |24h| > 40 %,
   price older than 60 min, not listed on the owner's venue(s).
3. **Deep analysis** of at most 40 survivors (highest volume; BTC/ETH always, for
   the market regime): 365 daily + 200 4h Binance candles → deterministic
   technical score 0–100 (trend 30, momentum 25, structure 20, risk 25) and red flags.
   Assets whose annualised volatility is below 5 % are pegged (stablecoins under
   any name) and are dropped.
   Candles are in the pair's quote currency (usually USDT). The median ratio of
   CoinGecko EUR price to Binance price across all analysed assets is the market
   FX rate; levels (support, resistance, invalidation) are converted to EUR with
   it. An asset whose own ratio is more than 8 % away is dropped as
   `price_mismatch` (a different coin behind the same ticker, or stale data).
   Without a rate (fewer than 3 samples) EUR levels stay unknown and no candidate
   is published.
4. **Market regime** from BTC's trend and breadth (share of analysed assets above
   their EMA50). **Entry gate** (`services/rule.py`, engine 4.0.0): candidates are
   published only while Bitcoin's last completed daily close is above its EMA200;
   below it, or with unknown Bitcoin data, none are, and each asset held back
   records the reason. See [SIGNAL_STUDY.md](SIGNAL_STUDY.md) for why.
5. **Spread check** on the live order book; > 0.5 % → HIGH RISK.
6. **Output**: at most 10 WAIT FOR CONFIRMATION candidates; zero is valid.
   Every asset's outcome is stored (`asset_assessments`, immutable) and every
   candidate is written to `signal_ledger`.

**The owner's own coins** (`services/own_coins.py`: bought, in a watched wallet, on paper, on the
watchlist; at most 60) are analysed in every scan even when a filter drops them, they fall below the
40-asset cap or they are outside the top 250. Such a row keeps `stage = "filtered"` with `own_coin`
first among its reasons, plus its technical figures and multi-factor score. It never enters the funnel
counts, breadth, flow, FX reference, candidates or ledger, so the rule and its record are the same with
or without it. The multi-factor check may make its status more careful, never better.

**Digest** (`services/digest.py`, `GET /api/intelligence/digest`, the first page). Built from the app's
own records when it opens; nothing is fetched and nothing personal is stored. One ranked list (urgent,
important, to do, to know): the owner's coins against their state about a day earlier, limits, spend
requests, wallets, market turns, failing parts, account protection. The morning notification takes the
titles of its first lines, never an amount or a result.

Missing sources become `data_warnings` and lower the data-quality score; the
cycle fails openly when the universe cannot be fetched. Venue availability is
`NULL` (unknown) when no listing exists, never assumed: an asset counts as
unavailable only when every venue in scope has a known list. API-backed lists
(Binance, Kraken, Crypto.com) refresh automatically when older than 24 hours.

Phase 4 (`services/scoring.py`, engine 3.0.0): every asset that reaches the
spread check gets a multi-factor evaluation: technical, liquidity (volume +
spread), fundamentals (deductions for dilution, inflation, TVL drop, stale code),
news (risk headlines of 72 h) and market climate, weighted by owner-configurable
weights over the **known** factors only, with the coverage recorded. Vetoes
(critical news such as hacks, TVL collapse, archived code, technical high risk,
not on venue, wide spread, low data quality) remove the asset and free its slot.
POTENTIAL OPPORTUNITY (≥ 62, coverage ≥ 90 %) and STRONG RESEARCH CANDIDATE
(≥ 75, full coverage, not risk-off, at most one warning) require fundamentals and
recent news to be known; otherwise the asset stays WAIT FOR CONFIRMATION.

At request time, agent G (`services/sizing.py`) sizes a position from the
owner's limits: min(risk-to-stop incl. fees, monthly budget left, exposure
headroom, 40 % per asset, 60 % in correlated assets), with blockers for the
reserve phase, drawdown freeze, monthly loss, open positions and unknown fees.
Read-check-write steps on money records (transactions, imports, fund approvals,
paper trades, daily readings) run under one lock each (`core/locks.py`): the app
is a single process, and two requests must not pass the same check twice.
Agent H (`services/validator.py`) can only say no: stale price, stop over 25 %,
reward/risk under 1.5 after fees, owner limits, insufficient evidence.
Scenarios (`services/scenarios.py`) are "if the price moves X %" tables after
fees, never probabilities.

Phase 5 (`services/automation.py`): after every cycle the app checks, per owner,
new upgraded candidates, watchlist alerts, held assets below the invalidation
level an earlier cycle or signal had set (never the one computed from today's price), critical headlines for held/watched/candidate assets, risk limits (warn
at 75 %, blocked at 100 %) and pending Rule #1 requests, and stores a
notification for each (`services/notifications.py`). A `dedup_key` and a window
per kind stop repeats. Delivery to the phone (`services/push.py`), Telegram and email (`services/channels.py`) follows
the owner's choices; during quiet hours messages are held and sent afterwards as
one digest; a channel that does not answer keeps them held and is retried. Every scheduler tick also builds the daily report
(`services/daily_report.py`) once per Athens day after the chosen hour, from the
latest finished cycle, with a diff against the previous report. All of it is
best effort and never affects research.

Every cycle and recommendation is written to an immutable signal ledger from
day one, so calibration (Brier score) has data as early as possible.

Phase 6 (learning): every scheduler tick, at most every 15 minutes,
`services/outcomes.py` measures the signals whose 1/7/30/90/180-day horizon has
passed from Binance candles of the signal's own pair (entry = first open after
publication, exit = last close before the horizon, euro via EURUSDT, MAE/MFE,
stop/target order, BTC/ETH over the same window) and stores each outcome once.
Nothing is stored while Binance is unreachable: a network failure is not a result.
Statistics count episodes (first signal of a coin after 7+ days) and include a
Brier score against the base rate. `services/paper.py` runs a virtual euro
account at live prices with the venue's fees and checks paper stops/targets every
5 minutes. `services/backtest.py` replays `technical.analyse` day by day on
daily candles in a background thread, chooses parameters per training window
(walk-forward) and reports only the following test windows, next to the live
rule run unchanged, the rule it replaced and buy-and-hold benchmarks. A paper
position can follow the live rule: the trailing stop and the Bitcoin exit are
rebuilt from daily candles at each check, so days with the app closed are not missed.

Phase 7 (ERP completion): `services/jobs.py` records every background job's result
(`job_status`, `job_failures`) and `services/health.py` turns that, the cycles,
provider status, backups and disk space into the System Health page. Each tick,
`services/backups.py` writes the daily encrypted backup when due and runs the weekly
restore drill (full restore into a temporary SQLite file). `services/reports.py`
computes the monthly reports on request from immutable records.

0.24: `services/live_prices.py` asks Binance every 5 minutes (free) for the coins the
owner holds or follows and keeps the answers in memory: alerts, invalidation levels and the
portfolio use them when they are newer than the last cycle. A move over 30% must show twice in a
row, and the pair of another coin behind the same ticker is never used. Prices older than 6 hours
raise no alert. Since 0.45.1 the price is the close of the last full five minutes of the clock, so the
computer and the phone, which ask by themselves, show the same; the worth of paper positions too. Scores and signals still come only from a full cycle, which fails (and is tried
again) when the computer slept in the middle of it. Backups are one JSON document laid out in
lines, written and read a few hundred rows at a time; files of earlier versions still open.

0.11: `services/benchmark.py` answers "is this better than buying a fixed amount of BTC and ETH
every month?" for the paper account (same starting money) and for the real portfolio (same euros
on the same days; money from a sale that was used again is not new money). Both sides use the same
Binance daily closes in euro, the venue's fee and half spread, and are worth what selling would
bring. An unknown fee or price gives no result. `services/weekly.py` writes the weekly review when
the chosen Sunday hour has passed (or when the app opens later), with prices as they were at that
hour; without a connection it waits up to 24 hours.

0.13: `services/journal.py` keeps the reason behind each decision and measures it after 7, 30 and 90
days with the same code as the signal outcomes (first price after the decision, euro, next to
Bitcoin). A sale or a decision not to buy is right when the price falls. Moves under 1 % are neither.
Reasons are judged only after 8 counted decisions. `services/statement.py` builds the yearly statement
from the recorded trades with average cost and FIFO; every total is the sum of its rounded rows.

0.14: `services/today.py` builds the first screen from stored records only: no request, nothing saved.
The streak starts with the first written thought and breaks 48 hours after a trade without one; a day
without trades counts. `portfolio.before_change` keeps the drawdown when an older trade is added,
imported or deleted: the fall already measured is carried over, weighted by size. `backups` keeps the
spend ledger and revokes budgets that are not allowed today when it restores an older copy. Since 0.25 it
also keeps the current username, password and 2FA, and signs out every session and push device.

0.15: `services/precheck.py` answers "what if I buy this for so much" by calling `sizing`, `validator` and
`scenarios` and adding what they do not cover (amount over the limit, price that just ran up, averaging
down, a recent "not buying" note, paper months). It has no limits of its own except warnings, so the page,
the assistant and the opportunities list cannot disagree. `services/plain.py` turns the stored numbers of a
coin into sentences; a missing number gives no sentence.

0.26: `services/evidence.py` holds the result of one study of past signals and gives the group a coin belongs to, or says
that the cases are too few. `services/actuals.py` puts what the owner really earned and spent next to the approved profile;
its finding is a sentence, and only a new approved profile can move a limit. `services/archive.py` packs old scans.
`backend/tests/ui_server.py` runs the real app with a made-up market and no network for the screen tests in `frontend/e2e`.

0.27: `services/landscape.py` keeps the market pictures (networks, sectors, ETH/BTC every 12 hours, futures every 3) and
`services/wallets.py` the watched addresses (every 6 hours); both run from the minute's tick when the app is idle and never
hold up a scan. A network is "growing" only when value, volume and fees all rose over 5 %, and unknown when one is missing.
`services/chart_studies.py`, `services/news_trust.py` and the futures card describe: nothing in scoring, sizing or
protection reads them. `services/exchange_import.py` turns Binance and Kraken files into the rows of the Revolut X import.

0.29: `services/pulse.py` reads the candles of the owner's coins every hour and keeps the picture in memory; a scan stays the
record. With each five-minute price it looks for a big move (measured in that coin's own usual days) or a level of completed
days that was left behind in two checks in a row. `automation.run_updates` speaks at midday and in the evening only when
`digest.news_since` finds something that no earlier message of the day covered; only fingerprints of what was said are stored.
`services/supply.py` divides a free year of daily market values by the prices, throws away jumps that are taken back, and
estimates the next one only from a steady pace. `services/truth.py` follows every published signal as the rule would have, once;
a finished result is never worked out again. `services/race.py` works out our rule and the slow trend (`services/slow_trend.py`)
from the same fixed day every time, so it does not depend on the installation. Truth and race are read by pages and the assistant only.

0.30: `services/guard.py` works out, every hour and from daily candles, the trailing stop of the app's rule for each coin really
bought; it is kept in memory, so days with the app closed are not missed, and an unknown price gives no stop. It also sums what
every stop hit together would cost, what a fall of Bitcoin would do (an unknown sensitivity counts double) and proposes a pause
after three losing sales in a row. It has no way to sell and raises no limit. `services/autopaper.py` turns new signals into paper
positions when the owner has switched it on; it knows only `paper`, never a real account. A coin bought with another coin is
marked `exchanged` in the transaction's encrypted data, so the drawdown unit does not take it for new money.

0.32: `services/presell.py` works out a sale with the portfolio's own average cost and the venue's market fee; it stores nothing.
`services/said_time.py` reads a day and an hour out of Greek (or Greeklish) words; what it does not understand gives no time, and the owner picks it. `services/reminders.py` tells a reminder from the minute's tick, once; the
assistant only prepares one, the owner saves it. `services/events.py` holds dates copied from the official calendars, with the day
they were read, up to the end of 2027; past that it says that it does not know. Nothing in scoring or sizing reads it.

0.33: `services/tax.py` estimates the Greek tax of a year from the owner's own movements: average cost, the calendar year of the sale in
Athens, 10 % of the whole gain when it is above 500 € after older losses, and a second figure in which purchases without a paper cost nothing. Rates and the choice
about swaps are constants at the top of the file. `services/proofs.py` holds the papers. `services/revolut_link.py` reads Revolut X
once an hour through `providers/revolut_x.py` and hands what it finds to the same check as the CSV files. What cannot go in yet is kept by its order number and asked for again. `services/cooling.py` suggests a day
of waiting and measures it afterwards. `services/monthly_plan.py` takes every amount from `sizing.size`: a limit can only cut it.

0.34: `services/day_result.py` is the one place that says what a day did in euro: the value now, less the value 24 hours ago, less the net
cash put in. A coin without a fresh price is named, never counted as zero. The digest and the assistant both take it from `digest.build`.
`digest.fold` joins coins with the same single serious reason; `top` keeps them all, `folded` is what is shown and sent.
`GET /api/notifications/unread-count` also says whether a scan runs, for the assistant's eye. Movements live in `app/motion.css`,
`components/motion.tsx` and `lib/arrivals.ts`: only transform, opacity and clip-path, and none of them when the device asks for less motion.

0.35: `services/portfolio_path.py` rebuilds every day of the portfolio from the movements and Binance's daily closes; nothing is stored. A
day with a price that is not known stays empty, unless the app wrote that day's value down itself. `services/btc_gate.py` reads the same
`rule.btc_trend` as the research and only counts what happened before. `services/since_visit.py` keeps two times per user in the settings
(this visit and the one before, openings within three hours are one) and no amount. In the news rules `hack_after` takes the place of
`hack` when the words are about money that came back; a headline that also reports a new loss stays `hack`.

0.37: the installed program is Python, the libraries and `desktop/launcher.py`. What changes with every version (`app`, `alembic`,
the pages) is one zip of 2-3 MB, unpacked to `<data>/app/<version>`. The launcher opens the newest one made for exactly this program
(`base`: a hash of the requirements, the Python version and `SHELL`), and the one before it when a new one does not open twice or fails
at once. The engine hands over to a new process on the same port; the window follows it (`desktop.follow_engine`) and stays open.

0.45: the same backend and the same pages also run by themselves inside a phone's browser (Python for WebAssembly), on a copy of the
data that travels locked through the owner's private GitHub repository. The computer stays the main one. See [PHONE.md](PHONE.md).
`sys.platform == "emscripten"` (`app/core/device.py`) is the only question the backend asks to know where it runs.

`backend/app/upgrade.py` updates a second file, which takes the place
of the database only when it is finished, so an update cut off half way leaves everything as it was.

## Time

All timestamps are stored in UTC (`UTCDateTime` rejects naive datetimes) and
displayed in Europe/Athens.
