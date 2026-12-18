#!/bin/sh
# Database backups (Phase 12). Runs in the `backup` container (postgres image, same major
# version as the database) and keeps:
#   daily/   the last BACKUP_KEEP_DAILY daily dumps
#   weekly/  the last BACKUP_KEEP_WEEKLY Sunday dumps
#   manual/  dumps made by scripts/backup-now.sh and before every deploy (never deleted here)
# Every dump is checked with pg_restore --list before it counts as a success.
# The product knowledge (embeddings) is stored in PostgreSQL too, so it is in every dump.
#
#   backup.sh loop          wait for BACKUP_HOUR (UTC) every day, then back up
#   backup.sh once [label]  one dump now into manual/
set -eu

dir=/backups
textfile=/textfile/sales_agent_backup.prom
mkdir -p "$dir/daily" "$dir/weekly" "$dir/manual"

report() { # $1 = success (1|0); written for node-exporter's textfile collector
    [ -d /textfile ] || return 0
    now=$(date +%s)
    {
        echo "# HELP sales_agent_backup_last_run_timestamp_seconds Last backup attempt"
        echo "# TYPE sales_agent_backup_last_run_timestamp_seconds gauge"
        echo "sales_agent_backup_last_run_timestamp_seconds $now"
        echo "# HELP sales_agent_backup_last_run_success 1 when the last backup worked"
        echo "# TYPE sales_agent_backup_last_run_success gauge"
        echo "sales_agent_backup_last_run_success $1"
        if [ "$1" = 1 ]; then
            echo "# HELP sales_agent_backup_last_success_timestamp_seconds Last successful backup"
            echo "# TYPE sales_agent_backup_last_success_timestamp_seconds gauge"
            echo "sales_agent_backup_last_success_timestamp_seconds $now"
        elif [ -f "$textfile" ]; then
            grep '^sales_agent_backup_last_success_timestamp_seconds\|^# .*last_success' "$textfile" || true
        fi
    } > "$textfile.tmp" && mv "$textfile.tmp" "$textfile"
}

dump() { # $1 = folder, $2 = label
    name="$1/${POSTGRES_DB}-$(date -u +%Y%m%dT%H%M%SZ)${2:+-$2}.dump"
    if pg_dump --format=custom --compress=6 --no-owner --file="$name.partial" \
        && pg_restore --list "$name.partial" >/dev/null \
        && mv "$name.partial" "$name"; then
        (cd "$1" && sha256sum "$(basename "$name")" > "$(basename "$name").sha256")
        echo "Backup written: $name ($(du -h "$name" | cut -f1))"
        report 1
    else
        rm -f "$name.partial"
        echo "BACKUP FAILED" >&2
        report 0
        return 1
    fi
}

prune() { # $1 = folder, $2 = how many to keep
    ls -1t "$1"/*.dump 2>/dev/null | tail -n "+$(( $2 + 1 ))" | while read -r old; do
        rm -f "$old" "$old.sha256"
        echo "Removed old backup: $old"
    done
}

daily() {
    dump "$dir/daily" "" || return 1
    if [ "$(date -u +%u)" = 7 ]; then  # Sunday: also keep it as a weekly backup
        latest=$(ls -1t "$dir"/daily/*.dump | head -1)
        cp "$latest" "$dir/weekly/" && (cd "$dir/weekly" && sha256sum "$(basename "$latest")" > "$(basename "$latest").sha256")
    fi
    prune "$dir/daily" "${BACKUP_KEEP_DAILY:-7}"
    prune "$dir/weekly" "${BACKUP_KEEP_WEEKLY:-4}"
}

case "${1:-loop}" in
    once) dump "$dir/manual" "${2:-manual}" ;;
    loop)
        hour="${BACKUP_HOUR:-2}"
        echo "Daily backups at ${hour}:00 UTC into $dir (keep ${BACKUP_KEEP_DAILY:-7} daily, ${BACKUP_KEEP_WEEKLY:-4} weekly)."
        until pg_isready -q; do sleep 5; done
        # A first backup right away when there is none yet.
        ls "$dir"/daily/*.dump >/dev/null 2>&1 || daily || true
        while :; do
            now=$(date -u +%s)
            next=$(( now - now % 86400 + hour * 3600 ))
            [ "$next" -le "$now" ] && next=$(( next + 86400 ))
            sleep $(( next - now ))
            daily || true
        done ;;
    *) echo "usage: backup.sh loop | once [label]" >&2; exit 2 ;;
esac
