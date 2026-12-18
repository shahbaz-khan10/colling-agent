#!/usr/bin/env bash
# Deploy a release (Phase 12):  scripts/prod/deploy.sh <image tag>
#
#  1. checks the configuration,
#  2. backs up the database (backups/manual/*-pre-deploy-<tag>.dump),
#  3. pulls the images (BUILD=1 builds them here instead),
#  4. starts them; the backend applies new migrations (additive only),
#  5. waits until every container is healthy AND https://$DOMAIN/healthz answers,
#  6. on failure starts the previous release again and exits 1.
#
# Data is never deleted: volumes are kept, and `down -v` is never used.
source "$(dirname "$0")/lib.sh"

tag="${1:?usage: deploy.sh <image tag>}"
timeout="${HEALTH_TIMEOUT:-600}"  # the speech models take a few minutes to load
registry="$(env_value IMAGE_REGISTRY)"
previous="$(env_value IMAGE_TAG)"
mkdir -p .deploy

log "Checking the configuration"
dc config -q
"$(dirname "$0")/preflight.sh" --config-only

if [ "$(container_health postgres)" = healthy ]; then
    log "Backing up the database before the deploy"
    in_backup /bin/sh /backup.sh once "pre-deploy-${tag}"
else
    log "The database is not running yet (first deploy): no backup to take"
fi

set_env_value IMAGE_TAG "$tag"
start() {
    if [ "${BUILD:-0}" = 1 ]; then
        dc build
    else
        local images=(backend frontend)
        [[ ",$(env_value COMPOSE_PROFILES)," == *",telephony,"* ]] && images+=(asterisk)
        for image in "${images[@]}"; do
            # Tags are commit ids and never change: an image already here is not pulled again.
            ref="$registry/$image:$(env_value IMAGE_TAG)"
            docker image inspect "$ref" >/dev/null 2>&1 || docker pull "$ref"
        done
        dc pull --ignore-buildable --quiet
    fi
    dc up -d --no-build --remove-orphans
}

log "Starting release $tag (previous: $previous)"
if start && wait_until_healthy "$timeout"; then
    echo "$previous" > .deploy/previous_tag
    printf '%s %s\n' "$(date -u +%FT%TZ)" "$tag" >> .deploy/history
    log "Release $tag is live and healthy."
    exit 0
fi

log "Release $tag did not start or is not healthy (limit ${timeout}s). Backend log (last 40 lines):"
dc logs --tail 40 backend || true
if [ -n "$previous" ] && [ "$previous" != "$tag" ]; then
    log "Rolling back to $previous"
    set_env_value IMAGE_TAG "$previous"
    BUILD=0 start || true
    if wait_until_healthy "$timeout"; then
        log "Rolled back: $previous is live again. Fix $tag before deploying it again."
    else
        log "The rollback is not healthy either: see docs/DEPLOYMENT.md, 'Recovery'."
    fi
fi
exit 1
