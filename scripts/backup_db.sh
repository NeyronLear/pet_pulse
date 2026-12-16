#!/bin/bash
# Бэкап PostgreSQL из контейнера db.
# Запускается из каталога с docker-compose.yml (на сервере — ~/app):
#   sudo bash backup_db.sh
# Кладёт сжатые дампы в ./backups и удаляет архивы старше KEEP_DAYS дней.

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$APP_DIR/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"

umask 077
mkdir -p "$BACKUP_DIR"
cd "$APP_DIR"

STAMP="$(date -u +%Y%m%d-%H%M%S)"
FILE="$BACKUP_DIR/db-$STAMP.sql.gz"
TMP="$FILE.tmp"

# -T: без TTY (работает из cron); логин/база берутся из окружения контейнера
if ! docker compose exec -T db sh -c 'pg_dump --clean --if-exists -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
    | gzip > "$TMP"; then
    rm -f "$TMP"
    echo "backup failed: pg_dump error" >&2
    exit 1
fi

if [ ! -s "$TMP" ]; then
    rm -f "$TMP"
    echo "backup failed: empty dump" >&2
    exit 1
fi

mv "$TMP" "$FILE"
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'db-*.sql.gz' -mtime +"$KEEP_DAYS" -delete

echo "backup: $FILE"
