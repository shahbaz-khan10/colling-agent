# Asterisk 22 LTS with the two-way media WebSocket (chan_websocket, needs >= 22.6).
# Alpine's stable releases still package Asterisk 20.15, which does not have it,
# so this uses edge, pinned by digest. The build fails if the module is missing.
FROM alpine:edge@sha256:2dea97a48e36f00d50cb2bb9dda99384da355affd1e2041e85dcf20321d9cc83
RUN apk add --no-cache asterisk asterisk-sounds-en asterisk-sounds-moh asterisk-srtp \
 && test -f /usr/lib/asterisk/modules/chan_websocket.so
COPY entrypoint.sh /entrypoint.sh
RUN sed -i 's/\r$//' /entrypoint.sh && chmod +x /entrypoint.sh
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=6 \
    CMD asterisk -rx "core waitfullybooted" | grep -q "fully booted"
ENTRYPOINT ["/entrypoint.sh"]
