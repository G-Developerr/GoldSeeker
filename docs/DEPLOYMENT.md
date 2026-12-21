# Deployment

## Option A — Docker Compose (recommended)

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

```bash
scripts/backup.sh                       # writes backups/goldseeker-<time>.dump.enc
scripts/restore.sh backups/<file>.enc   # asks for the passphrase and confirmation
```

A restore needs the backup, its passphrase **and** the same
`GOLDSEEKER_ENCRYPTION_KEYS`. Store copies of all three separately.

## Running 24/7 (needed for the 3-hour research cycle, Phase 5)

The cycle only runs while the stack is running. Options: an always-on home PC
or mini PC / Raspberry Pi 5, or a small VPS. Rule #1 applies: choosing paid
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
