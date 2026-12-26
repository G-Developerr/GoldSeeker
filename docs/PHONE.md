# GoldSeeker inside the phone

The whole app runs by itself inside an iPhone, also with the computer switched off, on the same data. No App Store, no
server, no subscription: everything here is free and must stay free (Rule #1).

The computer is the main one. The phone works on a copy, and what is written there enters the computer only after the
owner's yes.

## The parts

| Part | Where | What it does |
|---|---|---|
| The page | public repository `GoldSeeker-iPhone`, branch `gh-pages`, served by GitHub Pages | Files only: the same frontend and backend that run on the computer, and Python for browsers (Pyodide). No data, no key |
| The locked copy | private repository `GoldSeeker-Data`, branch `pc` | `data.bin` with everything the owner writes, and next to it the bulky things (each scan, the pictures of the market, each paper) as files of their own, all of them AES-256-GCM. Written by the computer after every change and every scan |
| What the phone wrote | the same private repository, branch `phone-<number>` | One locked file for each phone, with the actions the computer has not answered yet, and the papers that go with them |
| The end of a link | the same private repository, branch `over-<number>` | A locked word that stays after «Κλείσιμο σύνδεσης», so that a phone that opens months later still learns it, also when the computer has a new link by then |
| Public sources | `GoldSeeker-iPhone`, branch `mirror` | News (title, link, date and the summary of the feed, never an article) and futures prices, which a browser may not ask directly. Copied every half hour by a free GitHub Action (`phone/mirror.py`) |

The names of the repositories are the settings `phone_data_repo` and `phone_page` (`backend/app/core/config.py`).

## Inside the phone

* `phone/sw.js` (service worker) brings every file down once, checks its SHA-256 against `files.json` and keeps it. From then on the
  app opens without internet. A newer version comes in quietly and takes over when the owner presses «Reload». It also hands the
  engine its rules: the list of the only addresses that it can reach.
* `phone/worker.js` runs Python in a Web Worker, so that the page never freezes. `phone/boot.py` puts in place what a browser does
  not have (threads, sockets) and hands every request of the page to the same FastAPI app. The worker does one thing at a time, and
  long things in small turns, so that the pages answer in between. A second worker, which ends with its job, does the scan. It loads
  only what a scan needs and uses the compiled parts of the first, because iOS closes a page that takes too much memory.
* `phone/ready.mjs` turns every `.py` into bytecode while the page is built, with the same Python that will read it. Without it the phone
  would do that work at every opening.
* `backend/app/services/phone_app.py`: the data on the phone, the pairing, what may be changed there (`ALLOWED`).
  `backend/app/services/agent_phone.py`: what the assistant says differently there.
* `frontend/src/lib/phone.ts` and `components/phone.tsx`: installing, opening, pairing, syncing. `PHONE` (`lib/where.ts`) is fixed when
  the page is built.
* The database is kept in the browser's storage (IndexedDB) after every change, before anything of it is sent. In Safari's own tab iOS
  may delete it, so the page asks for the Home Screen first. An app on the Home Screen keeps it.

## How the data travels

1. The owner turns the link on, on the computer, with password and 2FA (`services/phone_link.py`). The computer checks that the repository is
   private, writes the first copy and shows a QR code with the address, the GitHub key and the key of the lock.
2. The phone reads the code, takes the copy and opens it. Later it looks for a newer one when it opens, every two minutes while it is open, and
   when the owner asks. Only the files that it does not have yet come down. A paper comes when it is opened for the first time.
3. Each action on the phone becomes an entry: which rows it added, changed or removed, and what was there before (`services/phone_data.py`). The entries go,
   locked, to the phone's own branch.
4. The computer looks every minute. New entries become a notification: «Έγραψες κάτι στο κινητό: να το προσθέσω;». After a yes it makes a
   backup and adds them one by one. What no longer fits is left out and said with its reason: a row that changed on the computer too keeps the
   computer's value, and nothing can be sold twice. A purchase that is on the computer already is said and not added again; one that only
   looks like it goes in if the owner says that it is another one.
   A correction (a movement that was deleted and written again, with what depends on it) goes in whole or not at all (`services/phone_units.py`).
   What every row may hold is checked twice, before it is shown and after it is laid (`services/phone_check.py`).
5. The answers travel with the next copy, and the phone forgets the entries that were answered.

Both devices number their rows by themselves, so on the phone every row keeps the number it had when a newer copy comes, and what is
written there takes numbers that the computer never reaches (`services/phone_numbers.py`): a page that was open meanwhile changes its own
row or none. The numbers themselves do not travel.

Prices do not travel: each device asks the exchange itself, so the phone has them with the computer off too. Both ask for the price
at the last full five minutes of the clock (`live_prices.mark`), never for «now», so they show the same figure whenever they ask. An
open page loads its figures again when a new price came (`prices_at`). What asks for this very second stays its own: a paper buy or
sale, and the last candle of a chart.

Small things (messages with the assistant, notifications that were read) are shown together, without a question for each.

## When something goes wrong

Each of these has its test (`e2e-phone/trouble.spec.ts`, `test_phone_side.py`, `test_phone_trouble.py`,
`test_phone_threads.py`, `test_phone_review.py`, `test_phone_numbers.py`).

* **The phone has no room.** An action counts only when it has been kept. When that fails everything goes back to what is kept, the owner
  is told, and nothing of it is sent.
* **The storage of the phone goes away for some seconds**, as after a while in the background. It is asked again for five seconds. After that the action
  did not happen, and nothing else happens before everything is back to what is kept.
* **A clock is wrong.** What was written «later than now» is not lost: the computer says that the clocks do not agree, adds nothing and waits for a second yes.
* **A scan does not come back** (no memory, too slow, the app was closed). The next one that starts by itself waits three hours; the owner's button always works.
* **A newer version comes in slowly.** The one that is here opens at once.
* **What the computer keeps about the link is damaged.** It says so and asks for a new link. The rest of the app, and deleting the financial data, go on.
* **A file comes down in half, or GitHub lost one.** Every file is checked against its number. A copy goes in whole or not at all; what is
  missing goes up again.
* **The key of GitHub ends.** Both sides say so. The owner gives a new key on the computer and reads the code again on the phone: what was
  written there still waits.
* **A source does not answer.** The phone does one thing at a time, so a page would wait for it too. It is asked once, for eight seconds at the
  most; what the app looks at by itself waits for four, and then leaves that source alone for two minutes (`in_a_hurry` in
  `providers/base.py`). On the computer nothing of this changes.
* **The app is open twice** (two tabs). The one that opened last works, the other one stops and offers «Χρήση εδώ».
* **The phone goes back in time** (it could not keep something, or was restored). Entries get new numbers, so nothing of it is taken for
  something that was answered.
* **A lost phone.** «Κλείσιμο σύνδεσης» on the computer first: the phone erases itself the next time it opens with internet. The old key of
  GitHub stays for some days, because the phone reads that word with it, and is deleted afterwards. The new phone gets a new key.
* **The computer fails in the middle of an answer.** The row and its answer are written in one step: nothing goes in twice, and what was not
  answered still waits.

What does not travel, and why: [SECURITY.md](SECURITY.md).

## Limits

* iOS stops every app of this kind when it is closed. Research, prices and reminders run on the phone only while it is open; the computer
  does the rest when it is on.
* Only on the computer: account and 2FA, backups, budgets of Rule #1, keys of other services, Telegram and email, Revolut X, backtests, updates of
  the computer.
* iOS 16.4 or newer.

## Build and test

```bash
cd frontend && npm ci && GOLDSEEKER_DESKTOP=1 NEXT_PUBLIC_GOLDSEEKER_DESKTOP=1 npm run build && cd ..   # the computer's pages, for the tests
python phone/build.py ../site                                 # needs the backend's Python packages; brings Pyodide the first time
cd frontend
GOLDSEEKER_PHONE_SITE=$PWD/../../site npx playwright test -c playwright.phone.config.ts --trace off
```

The screen tests start a made-up computer and a made-up GitHub (`backend/tests/phone_server.py`) and go through the whole path: install,
pair, every page, write on the phone, yes on the computer, no internet, a scan, closing the link, and what may go wrong. The browser goes out through a proxy
that answers for every other address, so its own rules for them (CORS) are tested too. `GOLDSEEKER_E2E_WEBKIT=1` runs them in Safari's
engine. On a Mac with Xcode, `python3 phone/ios_test.py ../site pictures --internet` opens the page in Safari of Apple's iPhone simulator.
`backend/tests/test_phone_*.py` hold the rules of the data; `test_phone_actions.py` does everything that the phone allows, and compares both
sides after the yes.

## Publish

The page has the version of the app (`APP_VERSION`) and goes out together with the update of the computer, from the same commit:

```bash
python tools/publish_phone.py ../site ../GoldSeeker-iPhone    # a local copy of the public repository; prints the two pushes
```

It checks every file and writes two branches without history, so the public repository does not grow.

GitHub switches the scheduled copy of the public sources off after 60 days without any activity in the repository, and says so by mail.
Each publishing of a new version counts as activity; Actions → Public sources → Enable switches it on again. Without it the phone shows
the news and futures prices as unavailable, nothing else changes.

The first time only: a public repository `GoldSeeker-iPhone` (Pages is free for public repositories; Settings → Pages → branch
`gh-pages`), and a private one `GoldSeeker-Data` with one file in it, so that it is not empty. Both stay under the owner's account.
`GoldSeeker-iPhone` must stay public when the main repository becomes private: it is only the program, and the phone reads it.
