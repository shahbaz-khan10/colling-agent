#!/usr/bin/env bash
# Shared by the production scripts (Phase 12). Source it; do not run it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
ENV_FILE="${ENV_FILE:-.env}"
[ -f "$ENV_FILE" ] || { echo "No $ENV_FILE: create it with python3 scripts/generate_env.py --production" >&2; exit 1; }

dc() { docker compose --env-file "$ENV_FILE" "$@"; }

# A command in a one-off container of the backup service (database tools, /backups mounted),
# whether or not the backup service itself is running:  in_backup pg_restore --list ...
in_backup() { local cmd="$1"; shift; dc run --rm --no-deps -T --entrypoint "$cmd" backup "$@"; }

# A value from the env file (no `source`: values may contain spaces or $).
env_value() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- || true; }

set_env_value() { # $1 name, $2 value: changes the line in place, adds it when missing
    if grep -qE "^$1=" "$ENV_FILE"; then
        sed -i.bak -e "s|^$1=.*|$1=$2|" "$ENV_FILE" && rm -f "$ENV_FILE.bak"
    else
        printf '%s=%s\n' "$1" "$2" >> "$ENV_FILE"
    fi
}

DOMAIN="$(env_value DOMAIN)"
log() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }

# The public health check, through the real proxy and certificate on this machine.
# INSECURE=1 accepts a self-signed certificate (test machines, before Let's Encrypt).
site_healthy() {
    local k=""; [ "${INSECURE:-0}" = 1 ] && k="-k"
    curl -fsS $k --max-time 10 --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/healthz" >/dev/null 2>&1
}

container_health() { # $1 service -> healthy | starting | unhealthy | missing | running (no check)
    local id; id="$(dc ps -q "$1" 2>/dev/null | head -1)"
    [ -n "$id" ] || { echo missing; return; }
    docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id"
}

wait_until_healthy() { # $1 seconds
    local deadline=$(( $(date +%s) + $1 )) s
    while [ "$(date +%s)" -lt "$deadline" ]; do
        local all=1
        for s in postgres backend frontend proxy; do
            [ "$(container_health "$s")" = healthy ] || all=0
        done
        if [ "$all" = 1 ] && site_healthy; then return 0; fi
        sleep 5
    done
    for s in postgres backend frontend proxy; do log "  $s: $(container_health "$s")"; done
    return 1
}
