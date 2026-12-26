# Security architecture

## Threat model (summary)

GoldSeeker stores one person's salary, expenses, savings and investment plans.
Main risks: theft of the database or a backup, account takeover, a malicious or
compromised data source / web page manipulating the AI agents (prompt
injection), secrets leaking into Git, and unintended spending.

## Controls implemented (Phase 1)

| Area | Control |
|---|---|
| Data at rest | AES-256-GCM field encryption (financial profile, TOTP secret). Random 96-bit nonce per value, authenticated (tampering detected). Key id prefix allows **key rotation**: first key in `GOLDSEEKER_ENCRYPTION_KEYS` encrypts, all decrypt. App refuses to start without a valid key. |
| Passwords | Argon2id; minimum 12 chars with 3 character classes; constant-ish timing for unknown users. |
| Login abuse | Lockout after 5 failures (15 min; tries that arrive together are counted one by one), shared by wrong passwords and wrong 2FA codes; rate limit on auth endpoints, and 5 tries per 5 minutes on every signed-in action that asks for the password again (change password, disable 2FA, delete financial data); generic error messages; all attempts audited. The rate limiter keys on the TCP peer address and deliberately ignores `X-Forwarded-For`: behind the bundled Next.js proxy every request shares one peer, so the limit acts as a global login limit. That is intended for a single-owner app. Trusting a forwarded header would let an attacker pick a fresh "IP" on every request and bypass the limit. |
| 2FA | TOTP (RFC 6238) with QR enrolment; disabling requires password + current code. The key itself is shown once, at enrolment, to be written on paper: it is the only way back in after losing the phone, and nothing else bypasses 2FA. A code is accepted once for login or disabling (RFC 6238 5.2). Enrolment cannot be confirmed again while 2FA is on, so that page cannot be used to test codes. |
| Sessions | Random 256-bit token in an `httpOnly`, `SameSite=Strict`, `Secure` (configurable for local http) cookie; only its SHA-256 is stored; 12 h expiry, or 30 days when the owner ticks "remember me" at login; revocation; password change revokes other sessions. |
| CSRF | SameSite=Strict plus a mandatory custom header (`X-GoldSeeker-CSRF`) on every state-changing request; CORS limited to configured origins. |
| Headers | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on API responses. API docs disabled in production. |
| Validation | Pydantic schemas with `extra="forbid"` and bounds on every numeric input. |
| Audit | Append-only audit log (ORM refuses updates/deletes); detail keys such as `password`, `token`, `secret`, `data` are stripped. |
| Word of trouble | Once a minute `services/account_safety.py` reads new audit lines and notifies the owner: 3 or more failed sign-ins within 15 minutes, a lock, a sign-in from an address not seen before, a changed password, 2FA turned on or off. The message carries no address, user name or code. The Security page and the digest show what is still missing (2FA, a recent backup, the recovery key on paper). |
| Privacy | GDPR-style export (`/api/privacy/export`) and permanent deletion of financial data (password + typed confirmation). |
| Secrets | Only via environment variables; `.env` is git-ignored; `.env.example` contains no values; gitleaks runs in CI. |
| Dependencies | Pinned versions; `pip-audit` and `npm audit` in CI. |
| Containers | Non-root users; only the web UI is published, bound to `127.0.0.1`. |
| Backups | In-app (Phase 7): every table copied as stored (encrypted columns stay ciphertext), gzip, then AES-256-GCM under an HKDF-SHA256 key derived from the app key; owner-only file permissions, atomic write, checksum recorded, weekly restore drill. `scripts/backup.sh` (Docker) is an extra `pg_dump` encrypted with a passphrase (PBKDF2, 600k iterations). Every restore also needs the encryption key. A restore never brings back an old password or an older 2FA state: the current ones stay, all sessions and push devices are signed out, and the owner is told which provider keys came back. |
| Spending | Rule #1 spend guard (see ARCHITECTURE.md). Every billable call writes its highest possible cost to the ledger before it is sent (`guarded_spend`), so two calls cannot together exceed an approved cap and a call whose end is unknown still counts. |
| Trading | No exchange connection exists. Live trading is out of scope; any future integration must be read-only first, never request withdrawal permissions, and have its own approval system, limits and kill switch. |

Wallet private keys and seed phrases are never accepted or stored. Portfolio
tracking will use public addresses or read-only API keys only.

## AI and external content (Phase 2+)

* External articles, posts, announcements and API payloads are **data, never
  instructions**. They are passed to agents inside clearly delimited, escaped
  blocks; agents run with no tools that can change state, and their output must
  validate against a JSON schema.
* Agents never receive salary/expense details. They receive locally computed
  limits only (e.g. "max position €X, max loss €Y").
* Deterministic code re-checks every number an agent mentions.
* A compromised data provider can at worst produce a bad *suggestion*; it cannot
  move money (nothing can), and the validator plus cross-source checks lower
  confidence when sources disagree.

* RSS feeds are parsed with `defusedxml` (no entity expansion, no external entities); all
  HTML is stripped, only `https://` links are kept, bodies over 3 MB are refused. Headlines
  are rendered as plain text links (`rel="noopener noreferrer nofollow"`). Only headline titles
  (never article bodies) reach the assistant, inside an `<app_facts>` JSON block that the system
  prompt declares to be third-party data, not instructions.
* The desktop app keeps working with its window closed. It still listens on `127.0.0.1` only. Stopping it
  needs the owner's login, the tray icon, or a random token kept in the data folder (`control.json`).
  Messages next to the clock show the notification's title only, never amounts.
* **GoldSeeker inside the phone (0.45) is off until the owner turns it on**, on the computer itself, with password and
  2FA code. How it works: [PHONE.md](PHONE.md). What protects it:
  * The copy is packed, then locked with AES-256-GCM under a random 256-bit key that exists only on the computer (encrypted in
    `provider_secrets`) and in the paired phone. GitHub holds locked bytes and the time of the last write. Each file is bound to the
    branch it was written for, so one cannot be passed off as another, and an older copy is not taken after a newer one.
  * Never in the copy: password, 2FA key, sign-ins, saved keys of other services, audit log, backups.
  * The repository must be private: the app checks before it sends anything. The key that writes there is fine-grained
    (`github_pat_` only), meant for that one repository, and goes to `api.github.com` alone, without following redirects.
  * The pairing code (QR) holds that key and the key of the lock. It is shown only right after password and 2FA, never stored as
    a picture and never logged. Whoever photographs it can read the copy, until the link is closed: what is written after
    that is locked with another key.
  * **The phone cannot change the computer.** What was written there arrives as a list of single changes, is checked
    (`services/phone_check.py`), and waits. Only the owner, at the computer, adds it, after a safety backup, one entry at a time, and
    only where it still fits. The yes counts for exactly what was on the screen. The safety backups are kept apart from the daily ones. A row that
    changed on the computer in the meantime keeps what the computer has. Nothing in the phone's file can name a table or a
    setting outside a fixed list (`phone_data.KINDS`), so a stolen phone or key cannot reach users, passwords, limits of Rule #1 or keys.
  * On the phone the data lies in the storage of that one Home Screen app, closed to other sites and apps and behind the
    phone's own lock. The app there has no password of its own, and says so. Opened in a tab of Safari instead, it shares the storage of
    its address: only the owner's own GitHub Pages have that address, but the Home Screen is the right place.
  * The page and the engine may talk only to the addresses in their rules (Content-Security-Policy): GitHub, and the public sources that
    `phone/boot.py` lists. The key and the data have nowhere else to go.
  * A lost phone: «Κλείσιμο σύνδεσης» on the computer first. It empties the phone the next time it opens with internet, also after the owner
    has linked a new one. The key of GitHub is deleted some days later, because the lost phone needs it to learn that the link is over;
    the new phone gets a new key. Erasing it from iCloud works without any of that.
  * The public page holds the program and nothing else. `tools/publish_phone.py` refuses any file that is not part of the build or
    looks like a key. The phone compares every downloaded file with its SHA-256 before it uses it. The list of those hashes comes from
    the same place, so this protects from a broken download, not from somebody who controls that GitHub account: 2FA there matters.
  * News and futures prices, which a browser may not ask directly, come from a public copy (`phone/mirror.py`): impersonal,
    the same for everybody, with the time each was read. It is third-party data, handled like the original.
  * Settings that touch money or safety (Rule #1 budgets, keys, account, backups, updates) answer «Αυτό γίνεται μόνο στον
    υπολογιστή» on the phone (`phone_app.ALLOWED`, `tests/test_phone_program.py`).
* **Seeing the computer from another device over Tailscale (0.16.0) is off until the owner turns it on**, on the computer itself, with password
  and a 2FA code. The app still listens on `127.0.0.1` only; Tailscale Serve on the same computer passes on
  requests that come over the owner's private network with https. `services/remote.py` checks every request
  and lets one in only when access is on, the host is this computer's own `ts.net` name, it came over https,
  the Tailscale login is the one that turned access on, and it did not come from Funnel (the public
  internet). Everything else, unknown host names included (DNS rebinding), is refused.
  * Those headers are set by Tailscale, which removes any sent by the client. A program already running on the
    computer could forge them, but it would still need the password and a 2FA code, and it could read the
    data folder anyway.
  * From another device: 2FA is mandatory, the cookie is `Secure`, and first set-up, turning access on and
    closing the program are refused. 2FA cannot be turned off while access is on. Turning access off signs
    out every other device.
  * The service worker keeps program files, one icon and the offline page. API answers and pages are never kept.
  * HTTPS certificates for `ts.net` names appear in public certificate logs, so the computer's Tailscale name
    is visible there (not its address or any data).
* The desktop window keeps its own browser profile (cookies, optional saved login) in
  `<data folder>/window`; deleting the data folder removes it. The app itself never stores the
  password: only the username is remembered for the login form.

* The assistant ("Τζίνι") answers with read-only skills (`services/agent_skills.py`): none can change
  data, buy or spend. Questions are understood offline (`services/agent_nlu.py`). Live lookups send
  only a coin's name or trading pair to CoinGecko, Binance, DeFiLlama or GitHub.
* Answers about holdings, the paper account or a position size are `private`: answered on this
  computer only, stored encrypted, never sent to Claude or Ollama, and left out of the history a
  model sees later.
* A language model, when used, gets no tools: it can only answer in text. Figures in its answer that
  are not in the app's facts are flagged to the owner. Its facts are the skill's answer, the latest
  research cycle, one asset's assessment and red flags, recent headlines and the computed limits
  (crypto cap, max monthly loss, risk per position, drawdown freeze). Income, expenses, savings
  and debts are never part of it (covered by `tests/test_agent.py`).
* Claude (paid) is used only with a saved key **and** an approved Rule #1 budget; the key is
  stored encrypted in `provider_secrets`, passed explicitly to the SDK (no credentials are picked
  up from the machine) and never returned by the API. Saving or deleting it is audited.
* Ollama's "cloud" models are not offered: they run on other people's servers and may cost money.
* Without "remember me" the session cookie has no `Max-Age` (ends with the window); the server
  ends the session after 12 hours either way. With it, 30 days.

* Watched wallets (`wallets`, owner only) hold public addresses. A private key or a recovery phrase is refused before
  anything is stored, wherever it is typed, the assistant's chat included, and is never logged or sent. The address itself
  goes to one public service of its network, after the owner agreed: that service can link it to the computer's
  internet address. Addresses and balances are encrypted, never sent to AI, and a notification never says how much moved.
  Tokens whose contract is not the known one are counted but not named or priced (fake tokens carry links).
* Binance and Kraken files are treated like the Revolut X statement: read in memory, never stored or logged.
* Real monthly income and expenses (`monthly_actuals`) are encrypted like the profile. The assistant reads them
  back on this computer only (`private`), and they are part of the owner's data export.
* Portfolio amounts (quantities, prices paid, fees, notes, fund approvals, daily portfolio value)
  are encrypted at rest and never sent to any AI provider; the audit log records only the action,
  the kind and the symbol (covered by `tests/test_phase4.py`). The CSV export neutralises
  spreadsheet formulas in free text.
* The Revolut X statement (owner only, up to 2 MB) is read in memory and never stored or logged; it may
  carry the holder's name and address. The audit log records only the number of rows added
  (covered by `tests/test_revolut_import.py`).
* Position sizing (agent G) and the validator (agent H) are deterministic code. Scoring weights
  are configurable by the owner but cannot switch off a veto, and the Opportunity Fund raises only
  the budget of one approved buy, never a risk limit. Nothing places an order.
* Notifications (Phase 5) are stored encrypted. Messages sent to Telegram or email say what
  happened (asset, status, limit reached) and never contain amounts from the financial profile or
  the portfolio (covered by `tests/test_phase5.py`). Channel credentials are encrypted, never
  returned by the API and never written to the audit log. Telegram and email use the owner's own
  bot or mailbox and cost nothing, so they are not Rule #1 providers. Headlines quoted in a message
  are sent as plain text (no markup is interpreted). The messages of 0.29 (a big move, a broken level, midday and
  evening) follow the same rule: they name the coin and a percentage, never what the owner holds or what it is worth. To avoid
  saying a thing twice the app keeps only short codes of what it already said.
* Notifications on a phone (`services/push.py`, 0.19.0) are off until the owner turns them on, on that device.
  The device's maker (Apple, Google, Mozilla, Microsoft) carries them, encrypted for that one device
  (RFC 8291): it sees that something was sent and when, not what. The text is the same as for Telegram, without
  the owner's amounts. The server calls only those carriers' hosts, whatever address a browser gives. Device keys
  are encrypted and never returned by the API. A device that is signed out, removed or no longer known to
  its carrier gets nothing more (covered by `tests/test_push.py`).
* While the repository is public, CI refuses a personal mailbox, phone number or home folder in any file, and a new commit
  whose author is not a no-reply address (`tools/check_private.py`). It prints the place, not the value. A merge on
  github.com carries the name and email of the account unless its email is private, so merges are made with git, with a
  no-reply author, after all checks have passed (`git merge --no-ff` of the exact commit, then push).
* The self-test (`services/selftest.py`, 0.20.0) runs only when the owner asks. It stores nothing, sends no message, and asks
  each source one fixed public question (the price of Bitcoin, the time) that says nothing about the owner. A
  failure is logged by its type only, never with its text (covered by `tests/test_selftest.py`).
* The daily report holds market facts only; the owner's reminders on that page are computed when
  it is opened and are not stored.
* Paper trading (Phase 6) amounts are virtual but mirror the owner's plan, so they are encrypted
  like the real portfolio (covered by `tests/test_phase6.py`) and the audit log records only the
  action and the symbol. Paper stops close virtual positions only: nothing places a real order.
  Unknown venue fees refuse a paper trade or a backtest instead of assuming zero.
* Signal outcomes are written once and cannot be updated or deleted, like the signal ledger.
  Outcomes, paper prices and backtests use Binance public market data (free, no key).
* Backups (Phase 7) never contain login sessions; a restore signs everyone out. A restore needs
  the owner's password and a typed confirmation, checks the file in a throw-away database first
  and takes a safety backup of the current state. The recovery key is shown only after the
  password is entered again (rate limited, audited); after a key rotation it holds every key,
  comma separated, because older rows still need the older ones. The drill also refuses a backup
  whose rows point to missing ones. Job errors from jobs that touch money
  (paper trading, backups) keep only the exception type, so no amount reaches the health log
  (covered by `tests/test_phase7.py`). Backup files are downloaded only by the owner, and only
  names matching the backup pattern are served (no path traversal). A backup made by an older
  version is upgraded with the app's own migrations in a temporary folder that is deleted right
  after (encrypted columns stay ciphertext there); one from a newer version is refused.
* The update button (0.36, `services/updates.py`): only the owner, only from this computer, only from one fixed repository
  through api.github.com without following redirects. The size and SHA-256 are checked before the file runs, and only a
  newer version is accepted. The checksum comes from the same place as the file, so it protects from a broken download,
  not from somebody who controls that GitHub account: 2FA there matters. The read-only key is stored encrypted and never
  shown (covered by `tests/test_updates.py`).
* An update inside the app (0.37, `app/parts.py`, `desktop/launcher.py`) runs code from the owner's own data folder, so it
  goes through the same checks: owner only, fixed repository, size and SHA-256. Its zip may only hold `app`, `alembic`, `web`
  and `icons`, with no path that leaves them. It is first opened in a separate process on a copy of the database (deleted
  right after; financial columns stay ciphertext), without the research scheduler. Whoever can write in that folder can
  already read the key that lies there, so this gives nobody a new way in (`tests/test_parts.py`, `desktop/inapp_test.py`).
* Before a new version changes the database layout, the desktop app (0.17) copies the file to `before-update` in the
  data folder: owner-only permissions, financial columns still ciphertext, the last two kept. "Delete financial
  data" deletes these copies too (`app/upgrade.py`, `tests/test_desktop.py`).
* The weekly review (0.11) is built by code from local records and public prices, stored encrypted
  and never sent to an AI model. Its notification carries market facts only, and limits from the
  profile appear in it only as "near" or "reached" (covered by `tests/test_weekly.py`).
* The decision journal (0.13) is encrypted and never sent to an AI model; the assistant answers about it
  and about the yearly statement on this computer only. Its notification carries neither the result nor
  an amount (covered by `tests/test_journal.py`). A thought is locked after 24 hours or once a result
  exists, and it never changes a protection limit.
* The Overview and the assistant's "today" topic (0.14) use the owner's records on this computer only and
  are never sent to an AI model. A question typed on the Overview is handed over in session storage, not
  in the address. A restore never brings back a spending approval that is not allowed today, and never
  removes spending already recorded (covered by `tests/test_hunt_014.py`). Alerts carry no amounts in
  their titles.
* "Before you buy" (0.15) takes the amount in a POST body, so it never lands in an address or a log, stores
  nothing and places no order. The assistant's answer to "should I buy X?" is private like "today": it is
  written by the app and is never sent to an AI provider.
* "Before you sell" (0.32) works like "Before you buy": a POST body, nothing stored, nothing ordered.
* Reminders (0.32) are encrypted. The assistant only prepares one; it is saved when the owner presses the button. The message outside
  the app says that a reminder is due, without its words. The owner can let the words out, one reminder at a time, and words with a
  number in them stay inside even then (covered by `tests/test_evolution_032.py`).
* The links and next questions under a private answer can name a coin the owner holds, so they are encrypted since 0.32.
* Revolut X (0.33): the app makes an Ed25519 pair, keeps the private key encrypted on this computer and shows only the public one.
  `providers/revolut_x.py` can send GET to five addresses (balances, waiting orders, finished orders, one order, its fills) and nothing else: there is no code
  that places or cancels an order, whatever rights the key has. Redirects are not followed, the signature goes to one host. Neither
  key is shown again, exported, logged or sent to an AI provider. What arrives is checked as numbers, and by default waits for the owner's yes.
* The papers of the tax folder (0.33) are encrypted, stay on this computer and in its backups, and are never read, executed or sent.
  Only PDF, PNG, JPEG, XLSX and CSV by their content, 3 MB each, 20 MB in all; they are given back only as a download.
* The 24-hour wait and the monthly plan (0.33) order nothing and raise no limit. Their notifications carry no amounts. The tax
  estimate is written by the app and is never sent to an AI provider, and neither is a tax question that has the owner's numbers in it.
* The personal data export contains everything the owner entered, decrypted: portfolio, paper trades,
  journal and assistant messages included. It is served only to the signed-in owner; keep the file private.

### Requests to the developer (0.18.0)

- Nothing is sent that the owner did not ask to send: with the button, or by writing «στείλ' το» or «στείλε αίτημα: …» to
  the assistant (fixed words, read without AI; only the owner's account reaches them). A draft stays in the encrypted
  `improvement_requests.data` until then, and what leaves is exactly the text of the draft, which is shown before
  («Δες πρώτα τι γράφει») or after. What could not leave (no internet, a key without the right) is kept as wanted and
  leaves by itself later; faults that the app noticed on its own never do. The only destination is `api.github.com` (or GitHub's own form in
  the browser), for the repository in `improvements_repo`. Redirects are not followed.
- `services/improvements.py` takes amounts, coin quantities, long numbers, emails, IBANs, keys, wallet addresses, home
  folders and the user name out of the owner's words. An edited text that holds one of these is not sent. Patterns
  cannot catch everything (a small number, a name in a sentence): that is why the text can be read before it goes, and the owner is told that it is public.
- Never in a draft: the assistant's answer, the financial profile, the portfolio, an exception's message. An unexpected
  error is its type and the line of code. A page error's message is cleaned like the owner's words.
- While the repository is public, so are the requests. The page says so next to the button.
- The GitHub key is optional, fine-grained (`github_pat_` only: classic keys reach every repository), stored encrypted,
  never shown or exported, and deleted from the same page. Without one, the key that reads the new versions is used
  (0.39): it works only if the owner gave it «Issues: Read and write» on this repository.
- "Sent" is said only when the request was found on GitHub. One marked as sent by hand that is not there says so again.
- Replies are shown only from the account that owns the repository, as plain text. A closed issue changes a status
  and nothing else: no reply can install, change or run anything.

### The guard, the pilot and what is said to the assistant (0.30.0)

- The guard's messages hold coin names, words and percentages, never amounts. Its stops live in memory, not in the database.
- What the owner tells the assistant about income, expenses or savings is stored encrypted; older messages are encrypted once
  at the first start. Deleting the financial data also deletes the recorded months and, when asked, the backups.
- The recovery key is accepted exactly as the app's file holds it, and a wrong one is refused before anything changes.

## Operational guidance

* Keep a copy of `GOLDSEEKER_ENCRYPTION_KEYS` **offline** (password manager,
  printed paper). Losing it means losing the encrypted financial data.
* Enable 2FA right after the first login.
* Expose the app beyond `localhost` only behind HTTPS (see DEPLOYMENT.md) and
  keep `GOLDSEEKER_COOKIE_SECURE=true` there.
