#!/usr/bin/env bash
# A database backup now, into backups/manual/ (Phase 12):  scripts/prod/backup-now.sh [label]
source "$(dirname "$0")/lib.sh"
in_backup /bin/sh /backup.sh once "${1:-manual}"
