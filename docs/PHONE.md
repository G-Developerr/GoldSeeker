# GoldSeeker inside the phone

The whole app runs by itself inside an iPhone, also with the computer switched off, on the same data. No App Store, no
server, no subscription: everything here is free and must stay free (Rule #1).

The computer is the main one. The phone works on a copy, and what is written there enters the computer only after the
owner's yes.

## The parts

| Part | Where | What it does |
|---|---|---|
| The page | public repository `GoldSeeker-iPhone`, branch `gh-pages`, served by GitHub Pages | Files only: the same frontend and backend that run on the computer, and Python for browsers (Pyodide). No data, no key |
| The locked copy | private repository `GoldSeeker-Data`, branch `pc` | One file, AES-256-GCM. Written by the computer after every change and every scan |
| What the phone wrote | the same private repository, branch `phone-<number>` | One locked file for each phone: the actions the computer has not answered yet |
| Public sources | `GoldSeeker-iPhone`, branch `mirror` | News (title, link, date and the summary of the feed, never an article) and futures prices, which a browser may not ask directly. Copied every half hour by a free GitHub Action (`phone/mirror.py`) |

The names of the repositories are the settings `phone_data_repo` and `phone_page` (`backend/app/core/config.py`).

## Inside the phone

* `phone/sw.js` (service worker) brings every file down once, checks its SHA-256 against `files.json` and keeps it. From then on the
  app opens without internet. A newer version comes in quietly and takes over when the owner presses «Reload».
* `phone/worker.js` runs Python in a Web Worker, so that the page never freezes. `phone/boot.py` puts in place what a browser does
  not have (threads, sockets) and hands every request of the page to the same FastAPI app. A second worker, which ends with its job,
  does the scan. It loads only what a scan needs and uses the compiled parts of the first, because iOS closes a page that takes too
  much memory.
* `phone/ready.mjs` turns every `.py` into bytecode while the page is built, with the same Python that will read it. Without it the phone
  would do that work at every opening.
* `backend/app/services/phone_app.py`: the data on the phone, the pairing, what may be changed there (`ALLOWED`).
  `backend/app/services/agent_phone.py`: what the assistant says differently there.
* `frontend/src/lib/phone.ts` and `components/phone.tsx`: installing, opening, pairing, syncing. `PHONE` (`lib/where.ts`) is fixed when
  the page is built.
* The database is kept in the browser's storage (IndexedDB) after every change. In Safari's own tab iOS may delete it, so the page asks for
  the Home Screen first. An app on the Home Screen keeps it.

## How the data travels

1. The owner turns the link on, on the computer, with password and 2FA (`services/phone_link.py`). The computer checks that the repository is
   private, writes the first copy and shows a QR code with the address, the GitHub key and the key of the lock.
2. The phone reads the code, takes the copy and opens it. Later it looks for a newer one when it opens, every two minutes while it is open, and
   when the owner asks.
3. Each action on the phone becomes an entry: which rows it added, changed or removed, and what was there before (`services/phone_data.py`). The entries go,
   locked, to the phone's own branch.
4. The computer looks every minute. New entries become a notification: «Έγραψες κάτι στο κινητό: να το προσθέσω;». After a yes it makes a
   backup and adds them one by one. What no longer fits is left out and said with its reason: a row that changed on the computer too keeps the
   computer's value, and nothing can be sold twice.
5. The answers travel with the next copy, and the phone forgets the entries that were answered.

«Κλείσιμο σύνδεσης» on the computer leaves a last locked message: the phone erases itself the next time it opens with internet.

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
pair, every page, write on the phone, yes on the computer, no internet, a scan, closing the link. The browser goes out through a proxy
that answers for every other address, so its own rules for them (CORS) are tested too. `GOLDSEEKER_E2E_WEBKIT=1` runs them in Safari's
engine. On a Mac with Xcode, `python3 phone/ios_test.py ../site pictures --internet` opens the page in Safari of Apple's iPhone simulator.
`backend/tests/test_phone_link.py` and `test_phone_program.py` hold the rules of the data.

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
