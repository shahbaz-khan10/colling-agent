#!/bin/sh
# A simulated customer phone for tests: a separate SIP endpoint that really
# answers, rejects, is busy, talks and records what it hears.
#   7901 answers, controlled by the test script    7902 busy      7903 rejects
#   7904 rings without answering                   7905 a human colleague
#   7906 number does not exist
set -eu
: "${PBX_HOST:=asterisk}"
C=/etc/asterisk
cat > $C/asterisk.conf <<CONF
[directories]
astrundir => /var/run/asterisk
[options]
documentation_language = en_US
CONF
printf '[modules]\nautoload = yes\nnoload = chan_websocket.so\n' > $C/modules.conf
printf '[general]\n[logfiles]\nconsole = notice,warning,error\n' > $C/logger.conf
printf '[general]\nenabled = yes\nbindaddr = 0.0.0.0\nbindport = 8088\n' > $C/http.conf
printf '[general]\nenabled = yes\n[phone]\ntype = user\nread_only = no\npassword_format = plain\npassword = %s\n' "${TEST_PHONE_ARI_PASSWORD:?is required}" > $C/ari.conf
printf '[general]\nrtpstart = 20000\nrtpend = 20040\n' > $C/rtp.conf
cat > $C/extensions.conf <<'CONF'
[phone]
exten => 7901,1,Answer()
 same => n,MixMonitor(${UNIQUEID}.wav,r(/calls/heard-${UNIQUEID}.wav))
 same => n,Stasis(phone,customer)
 same => n,Hangup()
exten => 7902,1,Busy(1)
exten => 7903,1,Hangup(21)
exten => 7904,1,Ringing()
 same => n,Wait(120)
exten => 7905,1,Ringing()
 same => n,Wait(1)
 same => n,Answer()
 same => n,MixMonitor(${UNIQUEID}.wav,r(/calls/colleague-${UNIQUEID}.wav))
 same => n,Stasis(phone,colleague)
 same => n,Hangup()
exten => 7906,1,Hangup(1)
CONF
cat > $C/pjsip.conf <<CONF
[transport-udp]
type = transport
protocol = udp
bind = 0.0.0.0:5060
[pbx]
type = endpoint
transport = transport-udp
context = phone
disallow = all
allow = ${TEST_PHONE_CODECS:-alaw}
direct_media = no
aors = pbx
[pbx]
type = aor
contact = sip:$PBX_HOST:5060
[pbx-identify]
type = identify
endpoint = pbx
match = $PBX_HOST
CONF
mkdir -p /calls /var/spool/asterisk/monitor /var/run/asterisk
chown -R asterisk:asterisk $C /calls /var/spool/asterisk /var/run/asterisk
exec asterisk -f -U asterisk -G asterisk -p
