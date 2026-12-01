#!/usr/bin/env sh
# Nightly PostgreSQL backup for the HQ server, keeping the last 14 days.
#   crontab -e  ->  30 3 * * * cd /opt/tablesense && ./scripts/backup.sh >> backups/backup.log 2>&1
# Copy backups off the server too (e.g. rclone to Google Drive / Backblaze B2, ~free at this size).
set -eu
cd "$(dirname "$0")/.."
mkdir -p backups
file="backups/tablesense-$(date +%Y%m%d-%H%M).sql.gz"
docker compose exec -T db pg_dump -U tablesense --no-owner tablesense | gzip > "$file.tmp"
mv "$file.tmp" "$file"
find backups -name 'tablesense-*.sql.gz' -mtime +14 -delete
echo "$(date -Is) backup ok: $file ($(du -h "$file" | cut -f1))"
# Restore: gunzip -c backups/<file>.sql.gz | docker compose exec -T db psql -U tablesense tablesense
