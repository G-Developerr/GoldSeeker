# Deployment

## Option 0 — Desktop app (simplest, one computer)

One program, no Docker/Python/Node needed. Download the zip for your system from
the repository's **Releases** page (built by `.github/workflows/desktop.yml` for
Windows x64, macOS (Apple Silicon and Intel) and Linux x64 whenever a `v*` tag is pushed).
On Windows run `GoldSeeker-Setup-<version>.exe` (per-user install, desktop and
Start-menu shortcuts, uninstaller; built with Inno Setup). On macOS move
`GoldSeeker.app` to Applications. On Linux run
`tar xzf GoldSeeker-*.tar.gz` and then `./GoldSeeker/GoldSeeker`.

* The bundled Python server serves the API **and** the dashboard (a static
  Next.js export) on `http://127.0.0.1:8765` only. Windows and macOS show it in
  the app's own window (pywebview: Edge WebView2 / WebKit, private mode, no
  console). If the window cannot open, or on
  Linux, the browser is used instead. Errors are shown in a dialog and logged.
* **Works with the window closed**, on every system. The program opens only the window and starts the engine
  (`GoldSeeker --background`: server, scheduler and, on Windows, a tray icon) when none is running. The engine
  starts with the computer (Windows: `HKCU\\...\\CurrentVersion\\Run`; macOS: `~/Library/LaunchAgents`; Linux:
  `~/.config/autostart`) and stops from the tray icon, from System Health or with
  `GoldSeeker --quit` (the installer uses that before an update). Choices are kept in `desktop.json`;
  `control.json` exists while the engine runs. Nothing runs while the computer is off or asleep.
* **iPhone, also with the computer off** (optional, off by default): the page «Κινητό & τάμπλετ» shows what to do. How it is
  built and published: [PHONE.md](PHONE.md).
* **Seeing the computer from a phone or tablet** (optional, off by default): install [Tailscale](https://tailscale.com/download) on the
  computer and on the phone with the same account, then follow the page "Κινητό & τάμπλετ". The Personal plan is free for
  non-commercial use ([pricing](https://tailscale.com/pricing), checked December 2026); sign up with a public
  email such as Gmail, because an address on your own domain starts a trial of a paid plan. The app runs
  `tailscale serve` (port 443, or 8443 when 443 is taken) towards `127.0.0.1`; no router port is opened. Turn access off
  in the app before uninstalling, otherwise `tailscale serve --https=443 off` removes what is left. On Linux
  Tailscale may first ask for `sudo tailscale set --operator=$USER`.
* Data folder: `%LOCALAPPDATA%\GoldSeeker` (Windows),
  `~/Library/Application Support/GoldSeeker` (macOS), `~/.local/share/goldseeker`
  (Linux); override with `GOLDSEEKER_DATA_DIR`. It holds `goldseeker.db` (SQLite,
  WAL mode), `encryption.key` (created on first start, owner-only permissions)
  and `goldseeker.log`.
* The app refuses to start when `encryption.key` is missing but the database exists:
  put the recovery key back there (the saved recovery file works as it is). It also refuses a key that
  opens nothing in the database.
* **Back up from inside the app** (Security page) and keep the recovery key. By hand: close the
  program completely and copy `goldseeker.db` and `encryption.key` together, with `goldseeker.db-wal`
  and `-shm` if they are there (after a crash they hold the newest rows). When putting a copy back,
  delete the `-wal`/`-shm` of the old database first. The key sits on the same disk as the data, so use full-disk encryption
  (BitLocker / FileVault) to protect it at rest.
* Migrations run automatically at start. Port: `GOLDSEEKER_PORT` (default 8765).
  Starting it twice shows the window that is already open.
* The builds are not code-signed (that costs money: Rule #1), so Windows
  SmartScreen and macOS Gatekeeper warn on first start; `ΔΙΑΒΑΣΕ-ΜΕ.txt` explains.

Build it yourself on the target system:

```bash
npm ci --prefix frontend
pip install -r backend/requirements.txt -r desktop/requirements.txt
python desktop/build.py        # -> installer (Windows, needs Inno Setup 6), .app in a zip (macOS) or tar.gz (Linux)
python desktop/smoke_test.py   # starts the build on a temporary data folder and checks it
```

On Windows, `desktop\build-windows.bat` (double-click) does all of this in a local
`.build-venv` and prints where the Setup.exe is. It needs Python 3.13, Node.js 22 and, for the
installer, Inno Setup 6 (`winget install JRSoftware.InnoSetup`); it uses no GitHub Actions minutes.

Apple silicon: GitHub is short of these machines, so pull requests build and test Windows, Linux and Intel
Macs only. A release (or Actions > Desktop app > Run workflow) also asks for the Apple silicon build; if no
machine comes, the release goes out without it. That build has then not been tested in the pull request.

Actions minutes: on a private repository macOS minutes count ten times and Windows twice.
While the repository is private, pull requests therefore run CI once and build only the Windows
installer; while it is public (free minutes) they build every system. The full build also runs for a release or by hand (Actions → Desktop app → Run workflow).

Publish a release: push a tag (`git tag v0.2.1 && git push origin v0.2.1`), or on
github.com open Releases → Draft a new release → choose a new tag such as `v0.2.1`
→ Publish. The workflow then builds the three zips and attaches them (a few minutes).
Every run also keeps the zips as downloadable artifacts on its Actions page.

## Option A — Docker Compose (server, 24/7)

Requirements: Docker Desktop (Windows/macOS) or Docker Engine + Compose plugin (Linux).

```bash
git clone https://github.com/G-Developerr/GoldSeeker.git
cd GoldSeeker
cp .env.example .env
python3 scripts/generate_secrets.py   # paste the printed values into .env
docker compose up -d --build
```

Open http://localhost:3000 and create the owner account. The database is kept
in the `pgdata` Docker volume.

Update to a new version:

```bash
git pull
docker compose up -d --build   # migrations run automatically on backend start
```

## Option B — Local development (no Docker)

```bash
# backend
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export GOLDSEEKER_ENCRYPTION_KEYS=$(python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())")
export GOLDSEEKER_COOKIE_SECURE=false
alembic upgrade head          # SQLite file goldseeker.db by default
uvicorn app.main:app --reload --port 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev                   # http://localhost:3000, proxies /api to :8000
```

Keep the generated key: the SQLite data is unreadable without it.

## Backups

The app makes an encrypted backup of the whole database every day (Security & Data page:
schedule, how many to keep, folder, "Backup now", download, restore) and tests the newest one
every week by restoring it into a throw-away database. Default folder: `backups` next to the
SQLite file (desktop), or `GOLDSEEKER_BACKUP_DIR` (Docker: the `backups` volume at `/backups`).
Pick a folder on another disk, a USB stick or a synced folder (OneDrive, Google Drive) so a
disk failure does not take the backups with it.

Every backup opens only with this install's encryption key. Download the **recovery key** once
(same page, after your password) and keep it offline. On a new computer, put it in
`encryption.key` in the data folder (desktop) or in `GOLDSEEKER_ENCRYPTION_KEYS` (Docker) before
the first start, then restore the backup file. A backup from an older version of the app opens in a
newer one (it is upgraded on the way in); a backup from a newer version needs that version.

Extra, for Docker: a raw PostgreSQL dump encrypted with a passphrase:

```bash
scripts/backup.sh                       # writes backups/goldseeker-<time>.dump.enc
scripts/restore.sh backups/<file>.enc   # asks for the passphrase and confirmation
```

A restore needs the backup, its passphrase **and** the same
`GOLDSEEKER_ENCRYPTION_KEYS`. Store copies of all three separately.

## Upgrading

Desktop: the steps per system are in the app (System Health). On Windows the app finds a newer version in the
repository `GoldSeeker-Updates` and puts it in when the owner presses «Ενημέρωση»; while that repository is private it
needs a fine-grained token with read-only Contents on it alone. A finished version is put there with
`tools/publish_update.py`, after its pull request was merged. When a new version changes
the database layout, the app first copies the database to `before-update` in the data folder (last two kept, the
financial data in it still encrypted), and puts it back if the change fails. A database from a newer version is not
touched: install that version again. "Delete financial data" also deletes these copies.

Docker: `git pull && docker compose up -d --build`; run `scripts/backup.sh` first.

## Running 24/7 (needed for the 3-hour research cycle)

The cycle only runs while the stack (or the desktop app) is running. Options: an
always-on home PC or mini PC / Raspberry Pi 5, or a small VPS. Free "sleeping"
hosts (e.g. Render's free web services) stop after a few idle minutes, so the
3-hour cycle would not run there; Vercel can host only the dashboard, not the
Python server and its scheduler. Rule #1 applies: choosing paid
hosting is the owner's decision.

When exposing the app beyond `localhost`, put it behind HTTPS (e.g. Caddy or a
Cloudflare Tunnel), keep `GOLDSEEKER_COOKIE_SECURE=true`, set
`GOLDSEEKER_CORS_ORIGINS` to the public URL, and enable 2FA.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Backend exits with "GOLDSEEKER_ENCRYPTION_KEYS is not set" | Add the key to `.env` (scripts/generate_secrets.py). |
| Login works but you are logged out immediately on http | Set `GOLDSEEKER_COOKIE_SECURE=false` for plain-http local use. |
| "Missing CSRF header" (403) | Call the API through the web UI or send `X-GoldSeeker-CSRF: 1`. |
| Account locked (423) | Wait 15 minutes after 5 failed logins. |
| Port 3000 busy | Set `GOLDSEEKER_PORT=3100` in `.env`. |
