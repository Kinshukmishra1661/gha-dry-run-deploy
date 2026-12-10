#!/usr/bin/env bash
# Take a compressed backup before deploying. Prints the file path.
# Usage: DATABASE_URL=... bash scripts/backup.sh [out_dir]
set -euo pipefail
out_dir="${1:-backups}"
mkdir -p "$out_dir"
file="$out_dir/backup-$(date -u +%Y%m%dT%H%M%SZ).dump"
pg_dump --format=custom --no-owner --no-privileges --file="$file" "$DATABASE_URL"
sha256sum "$file" > "$file.sha256"
# A dump that can't be listed is not a backup.
pg_restore --list "$file" > /dev/null
echo "$file"
