#!/usr/bin/env bash
# Go back to the release before the last successful deploy (Phase 12):
#   scripts/prod/rollback.sh            the previous release (.deploy/previous_tag)
#   scripts/prod/rollback.sh <tag>      a given release (see .deploy/history)
# The database is not changed: migrations only add, and the earlier code skips migrations
# it does not know (app/database/migrate.py). To undo data changes as well, restore the
# pre-deploy backup with restore-db.sh.
source "$(dirname "$0")/lib.sh"

target="${1:-$(cat .deploy/previous_tag 2>/dev/null || true)}"
[ -n "$target" ] || { echo "No previous release recorded; give a tag (see .deploy/history)." >&2; exit 1; }
current="$(env_value IMAGE_TAG)"
log "Rolling back from $current to $target"
"$(dirname "$0")/deploy.sh" "$target"
