#!/usr/bin/env bash
# Nightly dump of the application database of one stack copy.
#   backup-db.sh /opt/kamenpro            -> /opt/kamenpro-backups/kamenpro-YYYY-MM-DD.sql.gz
#   backup-db.sh /opt/kamenpro-test kamenpro-test
# Keeps the last $KEEP_DAYS days (14 by default).
set -euo pipefail

DIR="${1:?stack directory}"
PROJECT="${2:-$(basename "$DIR")}"
BACKUPS="${BACKUPS:-/opt/kamenpro-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"

cd "$DIR"
# only the two values we need: .env may hold lines a shell would not accept
env_value() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- | tr -d "'\""; }
DB_USER=$(env_value DB_USER)
DB_NAME=$(env_value DB_NAME)

mkdir -p "$BACKUPS"
target="$BACKUPS/$PROJECT-$(date +%F).sql.gz"

docker compose -p "$PROJECT" --env-file .env -f docker-compose.yml exec -T database-postgres \
  pg_dump -U "${DB_USER:-appuser}" "${DB_NAME:-appdb}" | gzip > "$target.tmp"

# an empty or truncated dump must not replace a good one
[ "$(stat -c %s "$target.tmp")" -gt 1000 ] || { echo "dump of $PROJECT is suspiciously small" >&2; rm -f "$target.tmp"; exit 1; }
mv "$target.tmp" "$target"

find "$BACKUPS" -name "$PROJECT-*.sql.gz" -mtime "+$KEEP_DAYS" -delete
echo "$target $(stat -c %s "$target") bytes"
