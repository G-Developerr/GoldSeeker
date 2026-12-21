#!/usr/bin/env bash
# Encrypted database backup for the Docker Compose stack.
# Usage: scripts/backup.sh [output_dir]        (run from the repository root)
# The passphrase is read from GOLDSEEKER_BACKUP_PASSPHRASE or asked interactively.
# NOTE: financial fields are also encrypted with GOLDSEEKER_ENCRYPTION_KEYS, so a
# restore needs BOTH this backup (and its passphrase) AND your .env encryption key.
set -euo pipefail

out_dir="${1:-backups}"
mkdir -p "$out_dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
file="$out_dir/goldseeker-$stamp.dump.enc"

if [[ -z "${GOLDSEEKER_BACKUP_PASSPHRASE:-}" ]]; then
  read -r -s -p "Backup passphrase: " GOLDSEEKER_BACKUP_PASSPHRASE; echo
fi
export GOLDSEEKER_BACKUP_PASSPHRASE

docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass env:GOLDSEEKER_BACKUP_PASSPHRASE \
  > "$file"

chmod 600 "$file"
echo "Backup written: $file"
