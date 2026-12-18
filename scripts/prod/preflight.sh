#!/usr/bin/env bash
# Production launch checklist, automated (Phase 12).
#   scripts/prod/preflight.sh                 every check, on the running stack
#   scripts/prod/preflight.sh --config-only   settings and files only (deploy.sh runs this)
# Prints PASS / WARN / FAIL per item and exits 1 when anything FAILs. What a script cannot
# check (authorised test calls, legal review) is listed at the end: docs/DEPLOYMENT.md.
source "$(dirname "$0")/lib.sh"

fails=0; warns=0
pass() { printf '  PASS  %s\n' "$*"; }
warn() { printf '  WARN  %s\n' "$*"; warns=$((warns + 1)); }
fail() { printf '  FAIL  %s\n' "$*"; fails=$((fails + 1)); }
check() { local what="$1"; shift; if "$@" >/dev/null 2>&1; then pass "$what"; else fail "$what"; fi; }

echo "Configuration ($ENV_FILE)"
[ "$(env_value APP_ENV)" = production ] && pass "APP_ENV=production" || fail "APP_ENV is not production"
if grep -E '^[A-Z_]+=.*change-me' "$ENV_FILE" | cut -d= -f1 | grep -q .; then
    fail "placeholder secrets left: $(grep -E '^[A-Z_]+=.*change-me' "$ENV_FILE" | cut -d= -f1 | tr '\n' ' ')"
else pass "no placeholder secrets"; fi
[ "${#DOMAIN}" -gt 3 ] && [ "$DOMAIN" != app.example.com ] && pass "DOMAIN=$DOMAIN" || fail "DOMAIN is not set"
[ "$(env_value LOG_LEVEL)" != DEBUG ] && pass "debug logging off" || fail "LOG_LEVEL=DEBUG in production"
secret="$(env_value SECRET_KEY)"
[ "${#secret}" -ge 40 ] && pass "SECRET_KEY is long" || fail "SECRET_KEY is shorter than 40 characters"
[[ "$(env_value IMAGE_REGISTRY)" != *OWNER/REPOSITORY* ]] && pass "IMAGE_REGISTRY set" || fail "IMAGE_REGISTRY still ghcr.io/OWNER/REPOSITORY"
if [ -s secrets/alert_webhook_url ]; then pass "alert webhook configured"; else fail "secrets/alert_webhook_url is missing or empty"; fi
if [ "$(uname -s)" = Linux ]; then
    perms="$(stat -c %a "$ENV_FILE")"
    [ "$perms" = 600 ] || [ "$perms" = 400 ] && pass "$ENV_FILE readable by its owner only" || fail "$ENV_FILE is mode $perms: chmod 600 $ENV_FILE"
fi
provider="$(env_value TELEPHONY_PROVIDER)"
if [ "$provider" = asterisk ] || [ "$provider" = twilio ]; then
    [ -n "$(env_value AI_COMPANY_NAME)" ] && pass "AI_COMPANY_NAME set (said in every greeting)" || fail "AI_COMPANY_NAME empty: outbound calls are refused"
    [ -n "$(env_value TELEPHONY_CALLER_ID)" ] && pass "TELEPHONY_CALLER_ID set" || fail "TELEPHONY_CALLER_ID empty"
    [ -n "$(env_value TELEPHONY_HANDOFF_TARGETS)" ] && pass "human handoff configured" || warn "no TELEPHONY_HANDOFF_TARGETS: customers cannot reach a person"
fi
if [ "$provider" = asterisk ]; then
    [[ ",$(env_value COMPOSE_PROFILES)," == *",telephony,"* ]] && pass "telephony profile on" || fail "TELEPHONY_PROVIDER=asterisk needs COMPOSE_PROFILES=...,telephony"
    [ -n "$(env_value ASTERISK_EXTERNAL_ADDRESS)" ] && pass "ASTERISK_EXTERNAL_ADDRESS set" || fail "ASTERISK_EXTERNAL_ADDRESS empty"
    [ -n "$(env_value SIP_TRUNK_HOST)" ] && pass "SIP trunk configured" || fail "SIP_TRUNK_HOST empty"
fi
models="$(env_value MODELS_DIR)"; models="${models:-./models}"
[ -d "$models/stt" ] && pass "speech-to-text models in $models/stt" || fail "no $models/stt (python -m app.stt.download)"
[ -d "$models/tts/$(env_value TTS_MODEL)" ] && pass "text-to-speech model $(env_value TTS_MODEL)" || fail "no $models/tts/$(env_value TTS_MODEL)"
check "compose configuration valid" dc config -q

[ "${1:-}" = --config-only ] && { [ "$fails" = 0 ] || exit 1; exit 0; }

echo "Running services"
for s in proxy frontend backend postgres backup prometheus alertmanager node-exporter blackbox certbot; do
    h="$(container_health "$s")"
    case "$h" in healthy|running) pass "$s $h" ;; *) fail "$s $h" ;; esac
done
[[ ",$(env_value COMPOSE_PROFILES)," == *",local-ai,"* ]] && { h="$(container_health ollama)"; [ "$h" = healthy ] && pass "ollama healthy" || fail "ollama $h"; }
[ "$provider" = asterisk ] && { h="$(container_health asterisk)"; [ "$h" = running ] || [ "$h" = healthy ] && pass "asterisk $h" || fail "asterisk $h"; }

echo "HTTPS and access"
if curl -fsS --max-time 10 "https://$DOMAIN/healthz" >/dev/null 2>&1; then pass "https://$DOMAIN/healthz with a trusted certificate"
elif INSECURE=1 site_healthy; then warn "site answers, but the certificate is not trusted (run init-letsencrypt.sh)"
else fail "https://$DOMAIN/healthz does not answer"; fi
k=""; curl -fsS --max-time 10 "https://$DOMAIN/healthz" >/dev/null 2>&1 || k="-k"
code() { curl -s $k -o /dev/null -w '%{http_code}' --max-time 10 --resolve "$DOMAIN:443:127.0.0.1" "$@"; }
[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 --resolve "$DOMAIN:80:127.0.0.1" "http://$DOMAIN/")" = 301 ] && pass "HTTP redirects to HTTPS" || fail "HTTP does not redirect to HTTPS"
[ "$(code "https://$DOMAIN/api/products")" = 401 ] && pass "catalogue needs a sign-in (401)" || fail "catalogue answers without a sign-in"
[ "$(code "https://$DOMAIN/api/v1/products")" = 404 ] && pass "backend API not public (404)" || fail "backend API reachable from outside"
[ "$(code "https://$DOMAIN/metrics")" != 200 ] && pass "/metrics not public" || fail "/metrics is public"
curl -s $k --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/docs" | grep -qi swagger && fail "API docs are public" || pass "API docs not public"
curl -sI $k --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/" | grep -qi '^strict-transport-security' && pass "HSTS header" || fail "no HSTS header"

echo "Database, models and speech (from inside the backend)"
metrics="$(dc exec -T backend python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/metrics', timeout=30).read().decode())" 2>/dev/null || true)"
for part in database ai stt tts vad; do
    echo "$metrics" | grep -q "sales_agent_component_up{component=\"$part\"} 1.0" && pass "$part ready" || fail "$part not ready"
done
if [ "$provider" = asterisk ] || [ "$provider" = twilio ]; then
    echo "$metrics" | grep -q 'sales_agent_component_up{component="telephony"} 1.0' && pass "telephony connected" || fail "telephony not connected"
fi
dc exec -T backend python -m app.database.migrate >/dev/null 2>&1 && pass "database migrations at head" || fail "migrations failed"
if command -v ss >/dev/null; then
    open_ports="$(ss -Hltn | awk '{print $4}' | grep -vE '^(127\.|\[::1\])' | grep -oE '[0-9]+$' | sort -u | grep -xE '5432|8000|3000|11434|8088|9090|9093|9100|9115' || true)"
    [ -z "$open_ports" ] && pass "database, backend, Ollama, ARI and monitoring ports not open to the network" \
        || fail "listening on all addresses: $(echo $open_ports)"
else warn "ss not found: open ports not checked"; fi

echo "Backups and monitoring"
backup_dir="$(env_value BACKUP_DIR)"; backup_dir="${backup_dir:-./backups}"
latest="$(ls -1t "$backup_dir"/daily/*.dump "$backup_dir"/manual/*.dump 2>/dev/null | head -1)"
if [ -n "$latest" ] && [ $(( $(date +%s) - $(stat -c %Y "$latest") )) -lt 93600 ]; then pass "backup from the last 26 h: $(basename "$latest")"; else fail "no backup from the last 26 hours"; fi
prom="$(env_value PROMETHEUS_PORT)"; am="$(env_value ALERTMANAGER_PORT)"
targets="$(curl -s --max-time 5 "http://127.0.0.1:${prom:-9090}/api/v1/targets" || true)"
for job in backend node uptime; do
    echo "$targets" | grep -q "\"job\":\"$job\".\{0,400\}\"health\":\"up\"" && pass "Prometheus scrapes $job" || fail "Prometheus does not scrape $job"
done
curl -fsS --max-time 5 "http://127.0.0.1:${am:-9093}/-/ready" >/dev/null 2>&1 && pass "Alertmanager ready" || fail "Alertmanager not ready"

echo
echo "Not checked by this script (docs/DEPLOYMENT.md, 'Launch checklist'):"
echo "  - authorised end-to-end test calls (outbound, inbound, transfer, hang-up)"
echo "  - number, caller ID and calling permission in each target country; recording consent"
echo "  - a test alert reached the team; verify-backup.sh passed this month; rollback rehearsed"
echo
echo "$fails failed, $warns warnings."
[ "$fails" = 0 ]
