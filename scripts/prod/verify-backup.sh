#!/usr/bin/env bash
# Prove that a backup can be restored (Phase 12):  scripts/prod/verify-backup.sh [dump file]
# Restores the newest dump (or the one given) into a temporary database next to the live
# one, compares row counts with the live database, then drops ONLY the temporary database.
# Run it after setting up and then monthly (docs/DEPLOYMENT.md).
source "$(dirname "$0")/lib.sh"

backup_dir="$(env_value BACKUP_DIR)"; backup_dir="${backup_dir:-./backups}"
file="${1:-$(ls -1t "$backup_dir"/daily/*.dump "$backup_dir"/manual/*.dump 2>/dev/null | head -1)}"
[ -n "$file" ] && [ -f "$file" ] || { echo "No backup found in $backup_dir" >&2; exit 1; }
name="$(basename "$file")"; folder="$(basename "$(dirname "$file")")"
db="$(env_value POSTGRES_DB)"
scratch="restore_check_$(date -u +%Y%m%d%H%M%S)"

log "Checking the checksum of $name"
(cd "$(dirname "$file")" && sha256sum -c "$name.sha256")

psql_() { in_backup psql -v ON_ERROR_STOP=1 -qAt "$@"; }
trap 'psql_ -d postgres -c "DROP DATABASE IF EXISTS \"$scratch\"" >/dev/null 2>&1 || true' EXIT

log "Restoring into the temporary database $scratch"
psql_ -d postgres -c "CREATE DATABASE \"$scratch\""
in_backup pg_restore --no-owner --exit-on-error -d "$scratch" "/backups/$folder/$name"

count_rows() { # $1 database
    psql_ -d "$1" -c "SELECT string_agg(format('%s=%s', relname, n), ' ' ORDER BY relname) FROM (
        SELECT c.relname, (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text::int AS n
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = 'r' AND n.nspname = 'public') t"
}
restored="$(count_rows "$scratch")"
revision="$(psql_ -d "$scratch" -c "SELECT version_num FROM alembic_version")"
log "Restored schema revision: $revision"
log "Rows in the backup: $restored"
tables="$(echo "$restored" | wc -w)"
[ "$tables" -ge 10 ] || { log "FAILED: only $tables tables restored"; exit 1; }
log "Rows now (live):    $(count_rows "$db")"
log "OK: $name restores ($tables tables). The live database was not touched."
