#!/usr/bin/env bash
# Restore the database from a backup (Phase 12):  scripts/prod/restore-db.sh <dump file>
#
# Nothing is deleted: the backup is restored into a NEW database, the backend and frontend
# are stopped, the live database is RENAMED to <db>_before_restore_<time>, the restored one
# takes its name, and everything starts again. Remove the old copy yourself once you are
# sure (DROP DATABASE ...), or rename it back to undo.
source "$(dirname "$0")/lib.sh"

file="${1:?usage: restore-db.sh <path to .dump in the backup folder>}"
[ -f "$file" ] || { echo "No such file: $file" >&2; exit 1; }
backup_dir="$(env_value BACKUP_DIR)"; backup_dir="${backup_dir:-./backups}"
case "$(cd "$(dirname "$file")" && pwd)" in
    "$(cd "$backup_dir" && pwd)"/*) ;;
    *) echo "Copy the dump into $backup_dir/manual/ first (the backup container reads that folder)." >&2; exit 1 ;;
esac
name="$(basename "$file")"; folder="$(basename "$(dirname "$file")")"
db="$(env_value POSTGRES_DB)"; stamp="$(date -u +%Y%m%d%H%M%S)"
incoming="${db}_incoming_${stamp}"; old="${db}_before_restore_${stamp}"
psql_() { in_backup psql -v ON_ERROR_STOP=1 -qAt "$@"; }

[ -f "$file.sha256" ] && (cd "$(dirname "$file")" && sha256sum -c "$name.sha256")
if [ "${YES:-0}" != 1 ]; then
    read -r -p "Replace the live database '$db' with $name? The current one is kept as '$old'. Type RESTORE: " answer
    [ "$answer" = RESTORE ] || { echo "Cancelled."; exit 1; }
fi

log "Restoring $name into $incoming"
psql_ -d postgres -c "CREATE DATABASE \"$incoming\""
if ! in_backup pg_restore --no-owner --exit-on-error -d "$incoming" "/backups/$folder/$name"; then
    psql_ -d postgres -c "DROP DATABASE \"$incoming\""
    log "The restore failed; the live database was not changed."; exit 1
fi
log "Stopping the backend and frontend"
dc stop frontend backend
psql_ -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$db' AND pid <> pg_backend_pid()" >/dev/null
psql_ -d postgres -c "ALTER DATABASE \"$db\" RENAME TO \"$old\""
psql_ -d postgres -c "ALTER DATABASE \"$incoming\" RENAME TO \"$db\""
log "Starting the backend and frontend"
dc up -d --no-build backend frontend
wait_until_healthy "${HEALTH_TIMEOUT:-600}" || { log "Not healthy: to undo, rename '$old' back to '$db'."; exit 1; }
log "Restored. The previous database is kept as '$old'."
