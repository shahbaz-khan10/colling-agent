#!/bin/sh
# Runs inside the nginx container before nginx starts (Phase 12).
# 1. Without a certificate for $DOMAIN yet, make a temporary self-signed one so nginx can
#    start and answer the Let's Encrypt challenge (scripts/init-letsencrypt.sh replaces it).
# 2. Reload nginx every 6 hours so a renewed certificate is picked up.
set -eu
live="/etc/letsencrypt/live/${DOMAIN}"
if [ ! -s "$live/fullchain.pem" ]; then
    echo "No certificate for ${DOMAIN} yet: creating a temporary self-signed one."
    command -v openssl >/dev/null 2>&1 || apk add --no-cache openssl >/dev/null
    mkdir -p "$live"
    openssl req -x509 -nodes -newkey rsa:2048 -days 30 \
        -keyout "$live/privkey.pem" -out "$live/fullchain.pem" \
        -subj "/CN=${DOMAIN}" -addext "subjectAltName=DNS:${DOMAIN}" >/dev/null 2>&1
fi
( while :; do sleep 21600; nginx -s reload; done ) &
