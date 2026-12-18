#!/usr/bin/env bash
# Get the first Let's Encrypt certificate for $DOMAIN (Phase 12). Run once, after the DNS
# record points to this server and ports 80 and 443 are open. certbot renews it after that.
#   STAGING=1 scripts/prod/init-letsencrypt.sh    test against Let's Encrypt's staging CA first
source "$(dirname "$0")/lib.sh"

email="$(env_value LETSENCRYPT_EMAIL)"
[ -n "$DOMAIN" ] && [ "$DOMAIN" != app.example.com ] || { echo "Set DOMAIN in $ENV_FILE" >&2; exit 1; }
[ -n "$email" ] && [ "$email" != ops@example.com ] || { echo "Set LETSENCRYPT_EMAIL in $ENV_FILE" >&2; exit 1; }
staging=""; [ "${STAGING:-0}" = 1 ] && staging="--staging"

log "Starting nginx with a temporary certificate"
dc up -d --no-build proxy certbot
log "Removing the temporary certificate (nginx keeps serving it from memory)"
dc run --rm --no-deps --entrypoint sh certbot -c \
    "rm -rf /etc/letsencrypt/live/$DOMAIN /etc/letsencrypt/archive/$DOMAIN /etc/letsencrypt/renewal/$DOMAIN.conf"
log "Asking Let's Encrypt for $DOMAIN"
dc run --rm --no-deps --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
    -d "$DOMAIN" --email "$email" --agree-tos --no-eff-email --rsa-key-size 4096 $staging
dc exec proxy nginx -s reload
log "Done. Check: curl -I https://$DOMAIN"
