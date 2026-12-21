#!/usr/bin/env bash
# Restore an encrypted backup into the Docker Compose database.
# Usage: scripts/restore.sh backups/goldseeker-YYYYMMDDTHHMMSSZ.dump.enc
# WARNING: replaces the current database contents.
set -euo pipefail

file="${1:?Usage: scripts/restore.sh <backup file>}"
[[ -f "$file" ]] || { echo "No such file: $file" >&2; exit 1; }

if [[ -z "${GOLDSEEKER_BACKUP_PASSPHRASE:-}" ]]; then
  read -r -s -p "Backup passphrase: " GOLDSEEKER_BACKUP_PASSPHRASE; echo
fi
export GOLDSEEKER_BACKUP_PASSPHRASE

read -r -p "This REPLACES the current GoldSeeker database. Type RESTORE to continue: " ok
[[ "$ok" == "RESTORE" ]] || { echo "Aborted."; exit 1; }

docker compose stop backend frontend
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:GOLDSEEKER_BACKUP_PASSPHRASE < "$file" \
  | docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner'
docker compose start backend frontend
echo "Restore complete."
