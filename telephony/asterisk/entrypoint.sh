#!/bin/sh
# Writes the Asterisk configuration from environment variables, then starts it.
# No credentials live in the image or in the repository.
set -eu

: "${ASTERISK_ARI_USERNAME:?is required}"
: "${ASTERISK_ARI_PASSWORD:?is required}"
APP="${ASTERISK_ARI_APP:-sales-agent}"
RTP_START="${ASTERISK_RTP_START:-10000}"
RTP_END="${ASTERISK_RTP_END:-10040}"
# Address phones and the SIP provider must send audio to. Docker's internal
# address is not reachable from outside, so this is needed for anything
# outside the compose network.
EXTERNAL_ADDRESS="${ASTERISK_EXTERNAL_ADDRESS:-}"
C=/etc/asterisk
umask 027
mkdir -p "$C"

cat > $C/asterisk.conf <<CONF
[directories]
astrundir => /var/run/asterisk
[options]
documentation_language = en_US
CONF

# Modules this setup does not use. Besides log noise and attack surface, pjproject
# has a fixed limit of SIP modules: with all of them loaded, NAT support fails.
{
  printf '[modules]\nautoload = yes\n'
  for M in chan_dongle chan_unistim chan_mgcp chan_skinny chan_iax2 chan_rtp chan_console \
           chan_audiosocket res_phoneprov res_pjsip_phoneprov_provider res_stun_monitor \
           res_pjsip_notify res_parking res_calendar res_http_media_cache res_hep \
           res_hep_pjsip res_hep_rtcp pbx_dundi pbx_lua pbx_ael app_confbridge app_page \
           app_agent_pool app_amd app_festival app_followme app_voicemail app_minivm \
           app_alarmreceiver app_queue app_adsiprog app_getcpeid app_system cdr_csv cdr_manager \
           cdr_sqlite3_custom cdr_custom cel_manager cel_custom cel_sqlite3_custom \
           app_voicemail_imap app_voicemail_odbc res_smdi res_adsi res_clialiases \
           res_pjsip_config_wizard res_pjsip_t38 res_pjsip_mwi res_pjsip_mwi_body_generator \
           res_pjsip_pidf_body_generator res_pjsip_pidf_digium_body_supplement \
           res_pjsip_pidf_eyebeam_body_supplement res_pjsip_xpidf_body_generator \
           res_pjsip_dialog_info_body_generator res_pjsip_exten_state res_pjsip_publish_asterisk \
           res_pjsip_outbound_publish res_pjsip_one_touch_record_info res_pjsip_messaging \
           res_pjsip_send_to_voicemail res_pjsip_transport_websocket res_pjsip_aoc \
           res_pjsip_refer res_pjsip_history res_pjsip_phoneprov_provider; do
    printf 'noload = %s.so\n' "$M"
  done
} > $C/modules.conf

cat > $C/logger.conf <<CONF
[general]
[logfiles]
console = notice,warning,error
CONF

cat > $C/http.conf <<CONF
[general]
enabled = yes
bindaddr = 0.0.0.0
bindport = 8088
CONF

cat > $C/ari.conf <<CONF
[general]
enabled = yes
websocket_write_timeout = 1000
[$ASTERISK_ARI_USERNAME]
type = user
read_only = no
password_format = plain
password = $ASTERISK_ARI_PASSWORD
CONF

cat > $C/rtp.conf <<CONF
[general]
rtpstart = $RTP_START
rtpend = $RTP_END
strictrtp = yes
CONF

MOH_DIR=$(dirname "$(find /var/lib/asterisk /usr/share/asterisk -name 'macroform-cold_day*' 2>/dev/null | head -1)")
cat > $C/musiconhold.conf <<CONF
[default]
mode = files
directory = ${MOH_DIR}
CONF

# --- Dialplan: every incoming call goes to the AI application ------------------
# There is deliberately no route from a phone or the trunk back out to the
# trunk: only the backend can place paid calls.
cat > $C/extensions.conf <<CONF
[general]
static = yes
writeprotect = yes

[from-trunk]
exten => _X.,1,Goto(ai,\${EXTEN},1)
exten => _+X.,1,Goto(ai,\${EXTEN},1)

[from-phone]
exten => 7000,1,Goto(ai,\${EXTEN},1)

[ai]
exten => _[+0-9].,1,Stasis($APP,inbound,\${EXTEN})
 same => n,Hangup(34)
CONF

# --- SIP ----------------------------------------------------------------------
NAT=""
if [ -n "$EXTERNAL_ADDRESS" ]; then
  NAT="external_media_address = $EXTERNAL_ADDRESS
external_signaling_address = $EXTERNAL_ADDRESS
local_net = ${ASTERISK_LOCAL_NET:-172.16.0.0/12}"
fi
cat > $C/pjsip.conf <<CONF
[global]
type = global
user_agent = sales-agent-pbx

[transport-udp]
type = transport
protocol = udp
bind = 0.0.0.0:5060
$NAT

[phone](!)
type = endpoint
transport = transport-udp
context = from-phone
disallow = all
allow = g722,ulaw,alaw
direct_media = no
rtp_symmetric = yes
force_rport = yes
rewrite_contact = yes
CONF

# Softphones (7001 = test customer, 7002 = human colleague).
if [ -n "${ASTERISK_SOFTPHONE_PASSWORD:-}" ]; then
  for EXT in 7001 7002; do
    cat >> $C/pjsip.conf <<CONF

[$EXT](phone)
auth = $EXT-auth
aors = $EXT
callerid = "Phone $EXT" <$EXT>

[$EXT-auth]
type = auth
auth_type = digest
username = $EXT
password = $ASTERISK_SOFTPHONE_PASSWORD

[$EXT]
type = aor
max_contacts = 1
remove_existing = yes
CONF
  done
fi

# Simulated phones (docker compose --profile telephony-test).
if [ -n "${ASTERISK_TEST_PHONE_HOST:-}" ]; then
  for EXT in 7901 7902 7903 7904 7905 7906; do
    cat >> $C/pjsip.conf <<CONF

[$EXT](phone)
aors = $EXT

[$EXT]
type = aor
contact = sip:$EXT@$ASTERISK_TEST_PHONE_HOST:5060
CONF
  done
  cat >> $C/pjsip.conf <<CONF

[7901-identify]
type = identify
endpoint = 7901
match = $ASTERISK_TEST_PHONE_HOST
CONF
fi

# SIP trunk from a telephone company (needed for real phone numbers).
if [ -n "${SIP_TRUNK_HOST:-}" ]; then
  CODECS="${SIP_TRUNK_CODECS:-alaw,ulaw}"
  PORT="${SIP_TRUNK_PORT:-5060}"
  cat >> $C/pjsip.conf <<CONF

[trunk]
type = endpoint
transport = transport-udp
context = from-trunk
disallow = all
allow = $CODECS
direct_media = no
rtp_symmetric = yes
force_rport = yes
aors = trunk
from_domain = ${SIP_TRUNK_FROM_DOMAIN:-$SIP_TRUNK_HOST}
CONF
  # Where the phone company reads our number (TELEPHONY_CALLER_ID): most want the
  # account name in From and the number in P-Asserted-Identity; some want it in From.
  if [ "${SIP_TRUNK_CALLER_ID_IN:-pai}" = "pai" ]; then
    printf 'send_pai = yes\ntrust_id_outbound = yes\n' >> $C/pjsip.conf
    [ -z "${SIP_TRUNK_USERNAME:-}" ] || echo "from_user = $SIP_TRUNK_USERNAME" >> $C/pjsip.conf
  fi
  if [ -n "${SIP_TRUNK_USERNAME:-}" ]; then
    cat >> $C/pjsip.conf <<CONF
outbound_auth = trunk-auth

[trunk-auth]
type = auth
auth_type = digest
username = $SIP_TRUNK_USERNAME
password = ${SIP_TRUNK_PASSWORD:-}
CONF
    if [ "${SIP_TRUNK_REGISTER:-true}" = "true" ]; then
      cat >> $C/pjsip.conf <<CONF

[trunk-registration]
type = registration
transport = transport-udp
outbound_auth = trunk-auth
server_uri = sip:$SIP_TRUNK_HOST:$PORT
client_uri = sip:$SIP_TRUNK_USERNAME@$SIP_TRUNK_HOST
contact_user = $SIP_TRUNK_USERNAME
retry_interval = 60
CONF
    fi
  fi
  cat >> $C/pjsip.conf <<CONF

[trunk]
type = aor
contact = sip:$SIP_TRUNK_HOST:$PORT
qualify_frequency = 60

[trunk-identify]
type = identify
endpoint = trunk
match = ${SIP_TRUNK_MATCH:-$SIP_TRUNK_HOST}
CONF
fi

mkdir -p /var/spool/asterisk/recording /var/run/asterisk /var/log/asterisk
chown -R asterisk:asterisk $C /var/spool/asterisk /var/run/asterisk /var/log/asterisk
exec asterisk -f -U asterisk -G asterisk -p
