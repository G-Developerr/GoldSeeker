# Development roadmap

Each phase ends with: automated tests passing (SQLite + PostgreSQL), lint and
type checks, dependency audit, documentation update, and a pushed commit.
A feature is listed as done only when it is implemented **and** tested.

## Phase 1 — Foundation ✅

- [x] Architecture, database design, security architecture, rulebook (docs/)
- [x] FastAPI backend, PostgreSQL + Alembic migrations (verified up/down)
- [x] Owner setup, login, lockout, rate limiting, sessions, TOTP 2FA, audit log
- [x] AES-256-GCM encryption with key rotation
- [x] Financial profile with draft → approve/reject versioning and diff
- [x] Finance engine and capital protection profiles
- [x] Trading venues (Revolut X active, Revolut app, Crypto.com, Binance, Kraken), fee comparison
- [x] Rule #1 spend guard, budgets, requests, ledger
- [x] GDPR export and financial-data deletion
- [x] Next.js dashboard (Greek), responsive, honest "planned" markers
- [x] Docker Compose stack, encrypted backup/restore scripts (tested)
- [x] GitHub Actions CI (tests, lint, types, build, audits, Docker build, gitleaks)

## Phase 2 — Market intelligence ✅

- [x] Provider framework: retrieval timestamps, client-side throttling, retries with
      backoff and `Retry-After`, payload validation, `provider_status` health table
- [x] Free adapters: CoinGecko (Demo key optional), Binance public market data,
      Kraken and Crypto.com listings
- [x] Per-venue listings: synced from public APIs (Binance, Kraken, Crypto.com) or
      maintained by the owner (Revolut X / Revolut app have no public listing endpoint)
- [x] Funnel scan of the top 250 assets: stablecoin, wrapped/derivative, size,
      liquidity, wash-trading, extreme move, stale data and venue filters
- [x] Deterministic technical analysis (EMA 20/50/100/200, RSI, MACD, Bollinger,
      ATR, volatility, drawdown, swing support/resistance, 4h trend) with tests
- [x] Live spread check from the order book for candidates
- [x] Research cycle every 3 hours (in-process scheduler, DB lock, stale-cycle
      recovery) plus manual runs
- [x] Immutable signal ledger (ORM guard + PostgreSQL trigger) from the first run
- [x] Greek deterministic summary; optional local Ollama narrative that only
      rephrases computed facts
- [x] Dashboard: Research Center, Market, Data Sources, listing editor

Moved on purpose (so Phase 2 shows no half-built screens):
DeFiLlama, GitHub activity, tokenomics and RSS news → Phase 3; agents B/F/G/H
and STRONG / POTENTIAL statuses → Phase 4; Binance data archive and outcome
tracking → Phase 6.

## Desktop app (brought forward from Phase 8) ✅

- [x] One-click app for Windows, macOS (Apple Silicon) and Linux: bundled Python
      server serves the API and the static dashboard on 127.0.0.1, SQLite in the
      user's data folder, encryption key created on first start, automatic migrations
- [x] GitHub Actions builds all three, starts each build (smoke test) and publishes
      a Release for every `v*` tag

- [x] Own window (Edge WebView2 / WebKit), Windows installer, gold-on-black icon
- [x] "Remember me" (30-day session) kept in the window's own profile inside the data folder

Still in Phase 8: code signing (paid: Rule #1), auto-update.

## Phase 3 — Fundamentals, news & charts (mostly done)

- [x] Asset page: candlestick chart (4h / 1d / 1w) from Binance candles in euro, EMA 20/50/200,
      volume, support / resistance / invalidation lines; score history; indicators
- [x] 7-day sparklines on the Market page (CoinGecko, shape only)
- [x] DeFiLlama: TVL with 7/30-day change, 30-day fees and revenue (protocol families summed);
      chains by TVL
- [x] GitHub activity: last push, commits in 4 weeks / 12 months, stars, archived
- [x] Tokenomics: circulating / total / max supply, FDV, FDV ÷ market cap, own daily supply
      snapshots for 30-day inflation (needs 28+ days of history before it shows a number)
- [x] News from official RSS feeds (CoinDesk, Cointelegraph, Decrypt, Ethereum Foundation blog):
      parsed with defusedxml, sanitised, coins tagged and risk words flagged, kept 90 days
- [x] Red flags per asset (risk headlines in the last 72 h, dilution, inflation, TVL drop,
      stale or archived code). Informative only: the score that weighs them is Phase 4
- [x] After each cycle: news refresh and the candidates' fundamentals, best effort

Still open: token unlock schedules (no free reliable source: shown as unknown), public explorers
(Etherscan-compatible, Solana RPC), exchange flow heuristics, transfer vs purchase
classification and holder concentration (need labelled wallets), paid sources (Nansen, Arkham,
Glassnode, CryptoQuant, Santiment) as locked adapters.

## Assistant (0.4.0) ✅

- [x] Named assistant ("Τζίνι" by default, renamable), in the sidebar and header, with a chat page
- [x] Free answers grounded in the app's data (cycle, candidates, one asset, news, limits)
- [x] Optional local Ollama; optional Claude API, only with a key and a Rule #1 budget, never
      over the cap; which brain answered and the cost are shown on every answer
- [x] Chat history stored locally; can be cleared

## Phase 4 — Investment intelligence (0.5.0) ✅

- [x] Multi-factor score (technical, liquidity, fundamentals, news, market climate) with
      owner-configurable weights; composite over known factors with recorded coverage
- [x] Risk vetoes that override any score; POTENTIAL OPPORTUNITY / STRONG RESEARCH CANDIDATE only
      with fundamentals and news known; the evaluation is stored with the immutable assessment
      and in the signal ledger
- [x] Agent G: position size from the limits, the stop and the venue's fees (unknown fees → none),
      with concentration (40 %) and correlated-exposure (60 %) caps
- [x] Agent H: validator with veto (stale price, stop distance, reward/risk after fees, limits,
      evidence)
- [x] Scenarios for €50…€1,000 and a custom amount, after fees, marking losses above the risk limit
- [x] Watchlist (encrypted notes, price alerts, score history), portfolio (hand-recorded buys and
      sells, encrypted), P&L after fees (average cost) with CSV export, drawdown tracking
- [x] Opportunity Fund: unused monthly budget, hard cap of 3 monthly caps, per-use owner approval
- [x] Risk page: every limit and how close the owner is, correlations, scoring weights

## Phase 5 — Automation (0.6.0) ✅

- [x] Daily report once per Europe/Athens day (hour configurable) from the latest finished cycle,
      with a diff vs the previous report: new/dropped candidates, status and score changes,
      invalidations, regime change, red-flag headlines, failed cycles, stale data warning
- [x] In-app notifications with unread badge; Telegram and email with the owner's own bot/mailbox
      (free), test message, credentials encrypted
- [x] Deduplication per event and window; quiet hours with a morning digest; optional immediate
      critical alerts
- [x] Events: upgraded candidates, watchlist price/invalidation alerts, held assets below
      invalidation, critical headlines, risk limits, Rule #1 requests, failed cycles
- [x] External messages never contain amounts from the financial profile or the portfolio

## Phase 6 — Learning (0.7.0) ✅

- [x] Signal outcomes at 1/7/30/90/180 days from the signal's own Binance pair, written once:
      entry = first open after publication, exit = last close before the horizon, euro returns via
      EURUSDT, MAE/MFE, stop/target touched and which came first (same candle = "both", not guessed)
- [x] Benchmarks over the same window: BTC, ETH (euro) and cash (0 %)
- [x] Statistics per "episode" (first signal of a coin after 7+ days) so repeats every 3 hours do not
      inflate hit rates; per status; small-sample warning
- [x] Brier score with base-rate reference and skill, calibration table (score / 100 vs observed)
- [x] Paper trading: virtual euro account, live Binance prices, the venue's taker fee and spread
      estimate, unknown fees refuse the trade; stops/targets close positions automatically (hourly
      candles + live price, gaps fill at the open); equity curve, drawdown, vs BTC; encrypted
- [x] Backtesting lab: the real technical engine replayed day by day (no look-ahead), fees and
      slippage, walk-forward parameter choice on training windows only, the live rule run unchanged,
      BTC / equal-weight buy-and-hold / cash, in- vs out-of-sample gap, calibration by status, stated
      limits (technical part only, survivorship bias)

## Phase 7 — ERP completion (0.8.0) ✅

- [x] Historical reports, month by month (Athens calendar): research cycles, signals and episodes,
      7/30-day outcomes in euro (average, median, hit rate, vs BTC, Brier), paper trading, the
      owner's buys/sells/realized P&L/fees, Rule #1 spend; unknown months stay empty, not 0;
      CSV for Excel (decimal comma, BOM) and print-to-PDF
- [x] System health: database and size, last successful cycle, 7-day cycle results, provider
      failures/staleness, background jobs (last success/failure, consecutive failures, 7-day error
      log without amounts), backups and restore drill, free disk space, notification delivery,
      outcome backlog, Rule #1 spend and local AI
- [x] Encrypted backups: logical copy of every table (SQLite and PostgreSQL alike), encrypted
      columns stay ciphertext inside, whole file gzip + AES-256-GCM under an HKDF key from the app
      key, atomic write, owner-only permissions; daily/weekly/off, retention, folder of choice
- [x] Restore drill: weekly (and on demand) full restore of the newest backup into a throw-away
      in-memory database, row counts against the manifest, encrypted values decrypt, checksum
      against the recorded one; failures are notifications
- [x] Restore from a listed backup or an uploaded file: checked by the drill first, safety backup of
      the current state, one transaction, sessions cleared; recovery key for another computer

## Between phases — Signals and import (0.9.0) ✅

- [x] Pre-registered rule study on 45 coins ([SIGNAL_STUDY.md](SIGNAL_STUDY.md)): the live rule now
      enters only while BTC closes above its EMA200, trails the stop 3 x ATR and has no fixed target
- [x] The same rule in research, backtests (next to the old rule) and, optionally, paper positions
- [x] Notification when BTC's daily close crosses its EMA200
- [x] Import of the Revolut X statement with preview and duplicate detection
      ([REVOLUT_IMPORT.md](REVOLUT_IMPORT.md))

## Between phases — A smarter assistant (0.10.0) ✅

- [x] Offline question understanding for Greek, greeklish and typos: phonetic keys, cue scores and a
      small classifier trained on ~2,600 example questions (`backend/tools/train_nlu.py`); 83 % right
      topic and coin on 102 held-out questions (69 % with hand-written cues alone)
- [x] 28 read-only skills: live price, levels, why it moved, risk, fundamentals, comparison, screener,
      news search by topic, limits and size, portfolio, paper, accuracy, rule, scenarios, fees,
      glossary, schedule, health…
- [x] Coins outside the scan are looked up live; fundamentals are fetched when missing
- [x] Follow-up questions, links, sources and suggested next questions
- [x] Private answers stay local and encrypted; numbers in model answers are checked against the facts
- [x] Ollama model picker (cloud models are hidden)
- [x] Full review of the app (money, research and automation, screens): every finding fixed with a
      regression test on the backend (`tests/test_money_fixes.py`, `tests/test_audit_fixes.py`)

## Between phases — Is it worth it? (0.11.0) ✅

- [x] Comparison with a fixed monthly BTC/ETH purchase, for the paper account and the real
      portfolio: same money, same prices, same fees, daily curve and an honest "too early" note
- [x] The assistant's weekly review every Sunday: market, research, signal results, paper and real
      portfolio, warnings, Rule #1 and what is left to do; written once, encrypted
- [x] Two new assistant topics (the comparison and the week); held-out score unchanged at 83 %
- [x] Backups made by an older version are upgraded and open in the new one

## Between phases — Works with the window closed (0.12.0) ✅

- [x] Windows: a background engine separate from the window; closing the window stops nothing
- [x] Icon next to the clock (open, close completely, new notifications by title only)
- [x] Starts with Windows without a window; both choices in System Health
- [x] The installer stops the engine before an update or removal (`--quit`)
- [x] CI on real Windows: window closed, engine alive, single instance, start-up entry, clean stop,
      install, update while running, uninstall

## Between phases — Decision journal and accountant (0.13.0) ✅

- [x] Decision journal: why you bought, sold or stayed out, for real and paper trades; editable for
      24 hours, then locked; counted only when written within 48 hours of the trade
- [x] Results after 7, 30 and 90 days in euro next to Bitcoin; results by reason and by confidence, with
      no conclusion before 8 decisions
- [x] Yearly statement for the accountant: average cost and FIFO side by side, holdings at both ends of
      the year, CSV and print; no tax advice
- [x] Two new assistant topics (decisions, statement), a journal section in the weekly review
- [x] The personal data export now covers portfolio, paper trades, watchlist, journal, reviews,
      notifications and assistant messages
- [x] Printing: card titles were missing and wide tables were cut off

## Between phases — A clearer first screen (0.14.0) ✅

- [x] New Overview: what needs you now, goals with rings, discipline streak, your coins, week-over-week
      ranking, a box that asks the assistant
- [x] Goals and streak reward the process (practice, written reasons, safety), never how often you trade
- [x] Search from anywhere (Ctrl+K): pages, coins or a question for the assistant; menu groups fold
- [x] Assistant topic "today": what to do now, goals and streak, answered on this computer only
- [x] Simpler transaction form (total euro and coins), a tap-to-open glossary on 12 pages, questions
      before deleting, the action log in plain Greek
- [x] Bug hunt: drawdown after an old-dated trade, Rule #1 after a restore, weekly results window, two
      rounding rules, repeated or lost notifications, blank expenses counted as zero, "1.234" ambiguity

## Between phases — Before you buy (0.15.0) ✅

- [x] "Before you buy" page: one coin and one amount against the approved limits, the plan checks, the
      latest research, fees and the owner's own history; red, yellow or green with every reason
- [x] It reuses sizing (G) and the validator (H), can only hold back, never says "buy" and stores nothing
- [x] The assistant answers "should I put 50 € in SOL?" from the same check, on this computer only
- [x] "At a glance" on every coin page: what the research numbers mean in everyday words
- [x] Financial profile in five steps, ending in the same draft that needs approval

## Between phases — Every device (0.16.0) ✅

- [x] Phone and tablet: the same app, served by the owner's computer over the owner's own Tailscale network.
      Off by default; needs 2FA; only devices of the same Tailscale account; never public (SECURITY.md)
- [x] Installs on the home screen (manifest, icons, service worker that keeps program files only, offline page)
- [x] Phone screens: bottom bar, finger-sized controls, charts that let the page scroll, holdings as rows
- [x] macOS and Linux: works with the window closed and starts with the computer, like Windows
- [x] macOS Intel build; Linux as `.tar.gz` (a zip loses the executable permission)
- [x] Signed-in devices: list, sign out one or all others
- [x] Assistant: phone, tablet, other computers, lost phone
- [x] Motion: cards, charts, menu, chat. Transform and opacity only, none at rest, none on numbers, and off when
      the device asks for less motion
- [x] 2FA key shown at enrolment, to write down: without it a lost phone locked the owner out for good

## Between phases — Sturdier (0.17.0) ✅

- [x] A failed refresh keeps the page and what is being typed, says so, and offers to try again (every page)
- [x] Figures reload by themselves on a window left open for hours, without losing scroll or text
- [x] Upgrade guide in System Health (Windows, macOS, Linux); the assistant answers "how do I update?"
- [x] The desktop app copies its database before a new version changes it, puts it back if that fails, and
      leaves a database of a newer version alone
- [x] Bug hunt over all screens: stale time in the transaction form, an answer for the previous coin in
      "Before you buy", lost questions to the assistant, "1.234" in price alerts, sign-out that did not happen,
      data left on a signed-out device, chart jumping back, zero shown as gain or loss

## Between phases — Requests to the developer (0.18.0) ✅

- [x] The assistant recognises "it is broken", "I want ..." and what it cannot answer, and drafts a request:
      what was asked, what happened, what has to be done, technical facts
- [x] Unexpected errors (an API call, an answer, a page, a job failing three times in a row) draft one by themselves
- [x] The owner reads, edits and sends it: GitHub's own form, or one press with a key limited to this repository's issues
- [x] The reply and the version that fixes it come back to the page and as a notification

How a request is worked on: [IMPROVEMENTS.md](IMPROVEMENTS.md).

## Between phases — Every phone, iPhone first (0.19.0) ✅

- [x] All pages checked in WebKit, the engine of Safari, at iPhone sizes; lists, dates and tick boxes look and fit the same
- [x] Notifications on the lock screen of a phone or tablet (Web Push): free, turned on by the owner on the device itself
- [x] Files are saved through the system's own menu in the installed iPhone app, which has no downloads
- [x] Launch picture for every iPhone since 2014, unread count on the icon
- [ ] Try it on a real iPhone (needs the owner's device)

## Between phases — Tested three times over (0.20.0) ✅

- [x] The app tries itself on the owner's press: storage, encryption, money rules against known results, assistant, records,
      clock, every free source, and whether two sources agree on a price (`services/selftest.py`, System Health, assistant)
- [x] A page never waits long for a source that does not answer; background cycles keep their full patience
- [x] Row numbers in addresses are checked; System Health explains a "partial" scan that only needs the platform's coin list
- [x] The packaged app from an empty folder, killed in the middle of a scan, without internet, and over data of 0.9, 0.12 and 0.18

## Between phases — You see it work (0.21.0) ✅
- [x] The live line: while a scan, a backtest or the self-test runs, its real stage and percentage, with motion that costs nothing at rest
- [x] CI refuses personal details in files and in the authors of new commits (`tools/check_private.py`)

## Between phases — Smart Money (0.22.0) ✅
- [x] Taker buys against sells and average trade size per coin, compared with its own past half year (`services/flows.py`)
- [x] Page, card on every coin, answers of the assistant; nothing new is downloaded
- [x] Measured before it was built: no reliable effect on the next week, so it stays out of scores, signals and limits
- [ ] Wallets and exchange flows: only with a reliable free list of who owns which address

## Between phases — The assistant follows the conversation (0.23.0) ✅
- [x] Two questions in one sentence get two answers
- [x] Short follow-ups keep the coin and the amount
- [x] About 440 new training examples. On questions written without seeing the code, right topic at first sight: 82% → 86% (mixed set), 50% → 66% (hard set: half of it double questions and follow-ups)

## Between phases — Prices every five minutes, and a bug hunt (0.24.0) ✅
- [x] Prices of held and watched coins every 5 minutes (`services/live_prices.py`, one free request): alerts, portfolio, invalidation levels
- [x] An alert is told once per crossing; the assistant prepares one from a sentence and the owner saves it
- [x] Two independent audits: 18 proven faults fixed, each with a test (`tests/test_hunt_024.py`); five of them let a protection limit be bypassed or fire wrongly
- [x] Backups are written and tried piece by piece: a year of scans needs about 200 MB of memory instead of 2.4 GB
- [x] A row for every filtered coin of every scan was kept for ever (about 440 MB a year): packed since 0.26.0, nothing deleted

## Between phases — Second bug hunt: sign-in, spending, screens (0.25.0) ✅
- [x] A paid call is in the spend ledger before it is sent, at its highest possible cost, so closing the app cannot hide it
- [x] A restore keeps today's password and 2FA, signs every device out and names the keys that came back
- [x] Sign-in: parallel wrong passwords all count, one owner only, a password change beats a sign-in in flight
- [x] The assistant subtracts what was already bought from the limit and gives the real reason for a zero
- [x] Two independent audits: 27 proven faults fixed (12 backend, `tests/test_hunt_025.py`; 15 on the screens)

## Between phases — Breaches, similar cases, real expenses (0.26.0) ✅
- [x] A sale at the stop is counted with the market fee; an unknown spread is said (`services/sizing.py`)
- [x] Opportunity Fund: what was spent above a month's cap is taken off the balance
- [x] A phone whose 30-day sign-in ran out gets one last notification (`services/push.py`)
- [x] Scans older than 90 days: rows of coins that were only filtered are packed into one compressed row per scan (`services/archive.py`); the copy is compared value by value before anything is removed
- [x] Breaches per project from DeFiLlama, matched by id: serious and recent = veto, older = lower score
- [x] "What happened in similar cases" with sample, range and period (`services/evidence.py`, docs/SIGNAL_STUDY.md)
- [x] Real income and expenses per month next to the plan, encrypted; never moves a limit (`services/actuals.py`)
- [x] Screen tests of the real app on every pull request: computer, Android, Safari's engine (`frontend/e2e`)

## Between phases — Ecosystems, wallets, other venues (0.27.0) ✅
- [x] Networks (value locked, DEX volume, fees over 30 days), 14 sectors, ETH/BTC, coins ahead of Bitcoin (`services/landscape.py`)
- [x] Wallets watched by public address: Bitcoin, Ethereum, Solana; a private key or recovery phrase is refused and not kept (`services/wallets.py`)
- [x] Funding and open positions per coin, description only: no score, signal or limit reads them (`providers/futures.py`)
- [x] Fibonacci and volume by price on the chart, description only (`services/chart_studies.py`)
- [x] Reliability labels on news (`services/news_trust.py`)
- [x] Import of trades from Binance and Kraken files (`services/exchange_import.py`, docs/REVOLUT_IMPORT.md)

Not built, no free and reliable source: token unlock calendars, labelled wallets, X and Reddit.

## Between phases — One page, the owner's coins, the account (0.28.0) ✅
- [x] The digest is the first page: one ranked list from the whole app, computed when it opens (`services/digest.py`)
- [x] Coins bought, held in a wallet, on paper or watched are analysed in every scan, outside the funnel (`services/own_coins.py`)
- [x] Notifications about wrong passwords, a lock, a new device and changes of the account (`services/account_safety.py`)
- [x] A headline is a risk only when it is about crypto, and a coin's own only when the title names it

## Between phases — Every hour, less risk, the whole truth (0.29.0) ✅
- [x] Technical picture and levels of the owner's coins every hour, in memory only (`services/pulse.py`); a big move or a broken level is told at once
- [x] Midday and evening message, only when something important is new since the last one (`digest.news_since`)
- [x] New coins in circulation from a free year of daily counts, and an estimate of the next ones when the pace is steady (`services/supply.py`)
- [x] A coin wilder than Bitcoin gets a proportionally smaller limit; never a bigger one (`services/sizing.py`)
- [x] Table of truth: every published signal as the rule would have lived it, losses included (`services/truth.py`)
- [x] The slow trend next to our rule, virtual money only, from 2026-12-21 (`services/race.py`, docs/SIGNAL_STUDY.md)

## Between phases — The guard, the pilot, a strict check of everything (0.30.0) ✅
- [x] A trailing stop for every coin really bought, from the rule of the app; it warns and never sells (`services/guard.py`)
- [x] All stops together against the month's loss limit, falls of Bitcoin, a pause after three losing sales in a row
- [x] New signals become positions by themselves, virtual money only, off by default (`services/autopaper.py`)
- [x] Money, prices, messages, start and update of the database checked for mistakes; one test for each in `tests/test_audit_030.py`
- [x] The assistant knows orders, budgets, "how do I", past days, and keeps what is said about income encrypted
- [x] More motion in the style of the app, transform and opacity only (`app/motion.css`, `components/motion.tsx`)

## Between phases — The assistant answers about what the owner has (0.31.0) ✅
- [x] Everyday questions about the owner's coins, risks, fees, dates and break-even (`services/agent_rules.py`, `agent_answers.py`, `agent_pages.py`)
- [x] Why a coin is not a candidate, from the stored evaluation; the rule's own words, never an order
- [x] An unknown price or fee and an old price are said, not hidden; one test for each finding of an independent review (`tests/test_agent_review_031.py`)
- [x] Ready questions by topic on the chat page, each one tested against the assistant (`lib/questions.ts`)
- [x] The guard starts a new stop after a broken one, never lower; break-even price on the portfolio page
- [x] The stops are read before the morning digest is written; a theft elsewhere is no longer shown as the coin's own
- [x] Weekly review: fees of the week and what the pilot bought

## Between phases — Before selling, reminders, what is coming (0.32.0) ✅
- [x] "Before you sell": what stays in the hand after fees, the result, what is left, the month (`services/presell.py`)
- [x] Reminders read out of the owner's Greek words, checked and saved by the owner, told once (`services/reminders.py`)
- [x] A calendar of the Fed, US inflation, the ECB and quarterly options, in the digest and before a purchase (`services/events.py`)
- [x] How much Bitcoin moves on Fed days, measured (`docs/SIGNAL_STUDY.md`)
- [x] The assistant on sales, the calendar, the best month, days under the EMA200, coins stronger than Bitcoin (`services/agent_ahead.py`)
- [x] Links and next questions of private answers are encrypted

To do before the end of 2027: the calendar's dates for 2028.

## Between phases — Tax, Revolut X, waiting, monthly plan (0.33.0) ✅
- [x] The Greek tax on crypto gains from 2027 as an estimate: distance from the 500 € line, what one sale changes (`services/tax.py`)
- [x] A folder of encrypted papers that prove purchases, downloaded as one file (`services/proofs.py`)
- [x] Revolut X, read only: signed GET requests to five addresses, no code that orders (`providers/revolut_x.py`, `services/revolut_link.py`)
- [x] A day of waiting before buying a coin that has already run up, and what the price did meanwhile (`services/cooling.py`)
- [x] A monthly plan in Bitcoin and Ethereum inside every limit, with a reminder (`services/monthly_plan.py`)
- [x] Both ideas measured on past data first, with the plan written before the numbers (`docs/SIGNAL_STUDY.md`)

Open: a try with a real Revolut X account.

## Between phases — The whole day on one page, livelier movements (0.34.0) ✅
- [x] What the owner's coins did in 24 hours, in euro, without counting new money as a gain (`services/day_result.py`)
- [x] Eight figures at a glance, a bar with the parts of the page, fuller money and market cards, the app's own accuracy
- [x] The same serious news of three or more coins is one line, on the page and in the messages (`digest.fold`)
- [x] The assistant's eye: same drawing, its own random blinks and glances, wider pupil, looks around during a scan
- [x] A light that draws the small charts, cards that rise when they come into sight, a sliding mark on rows of choices

## Between phases — The course of the portfolio, a map of the market, while you were away (0.35.0) ✅
- [x] What everything is worth against the money put in, day by day, and what each coin brought in a stretch (`services/portfolio_path.py`)
- [x] A map of the market: the large coins as boxes, 24 hours or 7 days, the owner's own marked
- [x] What the rule waits for: Bitcoin against its EMA200, how earlier waits went, which coins wait with it (`services/btc_gate.py`)
- [x] What changed since the digest was last opened (`services/since_visit.py`), also from the assistant
- [x] The end of a theft (money returned, withdrawals open again) is no longer read as a new one; security breaches are
- [x] Files by drag and drop, a page for wrong addresses in Greek, charts that are drawn when they come into sight

## Between phases — An update that always goes in (0.35.1) ✅
- [x] The installer closes a running version, also one that does not listen, before it touches a file (`desktop/installer.iss`)
- [x] The icon of the new version replaces an open window of an older one instead of showing it
- [x] The version next to the name of the app; the installer speaks Greek

## Phase 8 — Distribution

- [x] Upgrade guide (0.17.0)
- [x] «Ενημέρωση»: the app finds a newer version and puts it in when the owner presses the button (0.36.0, `services/updates.py`)
- [x] A stuck engine is replaced, and a port that belongs to another program is left to it (0.36.1)
- [x] A limit that the financial profile itself fills says so, and where to look (0.36.2)
- [x] «Σε ποιο να μπω;» in the daily digest: one answer with names, also when it is none (0.36.2, `services/entries.py`)
- [x] A small window at the top right of every page puts the new version in with one press (0.36.3)
- [x] New versions go in while the app stays open: only the parts that change, tried beside the running version, and the one
      before comes back by itself (0.37.0, `app/parts.py`, `desktop/launcher.py`, `desktop/inapp_test.py`)
- [x] After an update the page says once what changed (0.37.1)
- [x] A coin that only Bitcoin holds back says so; no «used up» budget when nothing was spent (0.37.2)
- [x] The chart goes back a month, three, six, a year or to the first price there is (0.38.0)
- [x] «Σε ποιο να μπω;» after every scan, first on the page and as a message; the best coins behind Bitcoin's door get every other
      check, shown one by one (0.38.0, `services/entries.py`)
- [x] A small ✕ on everything of the digest, with the way back in the notifications (0.38.0, `services/tuck.py`)
- [x] A third virtual line: our rule without Bitcoin's door (0.38.0, `services/race.py`)
- [x] Requests leave with one press or one word to the assistant, and "sent" is checked on GitHub (0.39.0, `services/improvements.py`)
- [x] New notifications come out inside the app, on every page; other ways are folded away until asked for (0.39.0)
- [x] Every time on the 24-hour clock, said in words where it is chosen (0.39.0, `components/when.tsx`)
- [x] «Πες το πιο απλά»: the last answer's terms in easy words (0.39.0)
- [x] The daily digest in everyday words, with its difficult ones explained at the bottom (0.40.0)
- [x] The app says whether it runs the newest version, and which one is being tested (0.41.0, `coming` in `latest.json`)
- [x] The coins of Revolut X by themselves, fees of any platform from the assistant, plainer words (0.44.0)
- [x] GoldSeeker by itself inside the iPhone, also with the computer off, with the same data (0.45.0, `phone/`, [PHONE.md](PHONE.md))
- [x] The computer and the phone show the price of the same moment, the last full five minutes; passwords can be looked at (0.45.1)
- [x] The published fees of every platform, and paper trades that say what to do when the rule waits (0.43.0)
- [x] One choice of range for the price chart, each with its own candles, and a menu that scrolls by itself (0.42.0)
- [x] The installer waits for an antivirus that reads the new program, and the app opens in one process while it does (0.36.0)

Open: code signing (paid: only with the owner's OK).
