# Telephony (Phase 8)

The AI agent makes and receives phone calls through a telephony provider. The
conversation itself is the Phase 5 engine, unchanged in how it listens and answers.

> **Not yet proven:** no call over the public telephone network has been made. That
> needs a SIP trunk or a Twilio account, and this project has neither. What has been
> tested is real SIP calls between two Asterisk servers on one machine.

## Provider

| Option | Verdict |
| ------ | ------- |
| **Asterisk + a SIP trunk** (default) | Open source, runs locally without an account, 16 kHz audio over a WebSocket, and works with any phone company that offers SIP. You run it yourself. |
| **Twilio** (adapter included) | Nothing to host, but it needs a public https address, uses 8 kHz audio, and its SIP page says it has no voice-enabled numbers in Pakistan. Tested only against a simulated Twilio. |
| FreeSWITCH | Comparable to Asterisk. Not evaluated in detail. |

### Pakistan: numbers and prices

Read from the providers' pages in December 2026. Confirm before buying.

| Provider | What its page says |
| -------- | ------------------ |
| Twilio | No voice-enabled Pakistani numbers. Calls to Pakistan $0.155/min, mobile $0.180/min, plus $0.0044/min for the audio stream |
| Telnyx | Pakistani local numbers from $42.50/month; needs a letter of intent and proof of address |
| AVOXI | Local and toll-free numbers, price on request |

A local operator's SIP trunk is probably the best fit for calls inside Pakistan; ask
for a price. The PTA has rules on unsolicited calls and a do-not-call register. Their
current text was not reviewed here: **get legal advice before calling customers.**

## How a call works

```
customer's phone ── SIP trunk ── Asterisk ──(WebSocket, 16 kHz PCM)── backend
                                    │                                   │
                          ARI events and commands            MediaStream (telephony/media.py)
                                                                        │
                                          VAD → Whisper → Ollama + catalogue → Qwen3-TTS
```

- Audio flows both ways continuously. Nothing is recorded and uploaded first.
- Asterisk converts the phone codec (A-law/mu-law) once; the engine gets 16 kHz PCM.
- Playback marks tell the engine what the customer has really heard. When they
  interrupt, queued speech is dropped.
- Phones often send nothing during silence. Gaps are filled with silence, otherwise
  the end of a sentence would never be noticed.
- The greeting says that this is an AI and cannot be interrupted. The settings refuse
  a greeting that does not mention AI.
- "Let me talk to a person" and "stop calling me" are recognised by rules (English
  only), not by the language model.

| Code (`backend/app/telephony/`) | Purpose |
| ---- | ------- |
| `providers/base.py` | The interface every provider implements |
| `providers/asterisk.py`, `providers/twilio.py` | The two adapters |
| `service.py` | Permission checks, call states, hold, transfer, history |
| `session.py` | Connects call audio to the conversation engine |
| `intents.py`, `numbers.py`, `store.py` | Spoken requests, number rules, database |

## Run it locally (no phone company, no cost)

Add to `.env`:

```
TELEPHONY_PROVIDER=asterisk
TELEPHONY_API_KEY=<at least 24 random characters>
ASTERISK_ARI_PASSWORD=<random>
AI_COMPANY_NAME=<your company>
ASTERISK_SOFTPHONE_PASSWORD=<random>
TELEPHONY_TEST_EXTENSIONS=7001
TELEPHONY_HANDOFF_TARGETS=7002
TTS_PRELOAD_MODEL=true
```

```powershell
docker compose -f docker-compose.yml -f docker-compose.telephony.yml up -d --build --no-deps asterisk
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Wait for `Call phrases are ready` in the log (under a minute on a GPU, about two on a CPU). Then
register a softphone (Linphone, MicroSIP) as `7001` at `127.0.0.1:5060` with the
softphone password. Dial **7000** to talk to the agent, or have it call you:

```powershell
$headers = @{ "X-API-Key" = "<TELEPHONY_API_KEY>" }
$body = @{ phone_number = "7001"; authorized_by = "Your name"
  consent = @{ confirmed = $true; source = "my own phone" } } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/v1/calls/outbound -Method Post -Headers $headers -Body $body -ContentType application/json
```

The softphone route is configured but was not tried with a real softphone.

### Automatic live test

A second Asterisk plays the customer and the colleague. Set
`ASTERISK_TEST_PHONE_HOST=testphone`,
`TELEPHONY_TEST_EXTENSIONS=7901,7902,7903,7904,7905,7906`,
`TELEPHONY_HANDOFF_TARGETS=7905,7902`, `TELEPHONY_OUTBOUND_HOURS=` (empty),
`TELEPHONY_RING_TIMEOUT_S=8`, `TELEPHONY_MAX_ATTEMPTS_PER_DAY=100`,
`TELEPHONY_CALLS_PER_MINUTE=60` and `CONV_SILENCE_TIMEOUT_S=60`, then:

```powershell
docker compose -f docker-compose.yml -f docker-compose.telephony.yml --profile telephony-test up -d --no-deps asterisk testphone
$env:TELEPHONY_API_KEY = "..."; $env:ASTERISK_ARI_PASSWORD = "..."
backend\.venv\Scripts\python.exe scripts\telephony_live_test.py
```

The `provider_lost` scenario kills and restarts the Asterisk container.

## Connect real phone numbers

1. Get a SIP trunk and a number, and put `SIP_TRUNK_HOST`, `SIP_TRUNK_USERNAME`,
   `SIP_TRUNK_PASSWORD` and `TELEPHONY_CALLER_ID` in `.env`.
2. Set `SIP_BIND_ADDRESS=0.0.0.0` and `ASTERISK_EXTERNAL_ADDRESS` to the public IP.
   Allow UDP 5060 and 10000-10040 in the firewall **from the provider's addresses only**.
   Never expose port 8088.
3. If customers see the wrong number, try `SIP_TRUNK_CALLER_ID_IN=from`.
4. `GET /api/v1/telephony/health` must show `can_dial_numbers: true`.
5. Call your own phone first. Then check: hang-up from both sides, interruption,
   transfer, and the caller ID shown.

SIP and audio are not encrypted (no TLS/SRTP). Use a VPN or private link if the
provider's network is not trusted.

**Twilio instead:** set `TELEPHONY_PROVIDER=twilio`, `TWILIO_ACCOUNT_SID`,
`TWILIO_AUTH_TOKEN`, `TELEPHONY_PUBLIC_URL=https://...` and `TELEPHONY_CALLER_ID`.
Point the number's voice webhook at `/api/v1/calls/inbound/webhook`. Hold and
recording are not available.

## API

Everything needs the `X-API-Key` header except health and the signed webhooks.

| Method and path (`/api/v1`) | Purpose |
| ---- | ---- |
| `POST /calls/outbound` | Start a call. Needs `authorized_by` and `consent`; send an `Idempotency-Key` to make retries safe |
| `GET /calls`, `GET /calls/{id}` | History; one call with its transcript |
| `POST /calls/{id}/hangup` | End it |
| `POST /calls/{id}/transfer` | Ring a colleague. `handoff_status` is `completed` only after they answer |
| `POST /calls/{id}/hold`, `/resume` | Hold music (Asterisk) |
| `GET`, `DELETE /calls/{id}/recording` | Download or delete a recording |
| `POST /calls/inbound/webhook`, `/calls/{id}/webhook/{kind}` | For Twilio; checked by signature |
| `GET /telephony/health` | Readiness and what is missing |
| `GET`, `POST /telephony/do-not-call`, `DELETE /telephony/do-not-call/{number}` | Numbers that are never called |

## Rules that protect customers and you

- A call is refused without consent, without a company name, outside calling hours,
  to a number on the do-not-call list, to a country that is not enabled, to a
  premium-rate number, or over the limits (per minute, and per number per day).
- `consent` is what the person placing the call states. The system stores it as
  evidence but cannot check that it is true.
- One active call per number, also enforced by a database index.
- "Stop calling me" adds the number to the do-not-call list and ends the call.
- Calls are transferred only to `TELEPHONY_HANDOFF_TARGETS`.
- Recording is off by default. It also needs `consent.recording`, is announced in the
  greeting, and is deleted after `TELEPHONY_RECORDING_RETENTION_DAYS`. Incoming calls
  are never recorded.
- Asterisk has no route from a phone or the trunk back to the trunk, so only the
  backend can place paid calls.

All settings are described in `.env.example`.

## Limits

- **Answer time.** With streamed speech on the GPU (RTX 3050, 8 GB) answers started
  1.4-2.1 s after the end of the question was detected (three replies in simulated calls;
  2.3-3.6 s with `TTS_STREAMING=false`). On the CPU it was 11-18 s. "One moment, please."
  fills longer waits. A person answers in under a second, so this is not natural yet.
- **GPU memory is nearly full** with Ollama, Whisper and the speech model together
  (about 7.8 of 8 GB). Other programs that use the GPU can slow calls down.
- Run one backend process. Active calls live in its memory and end when it restarts.
- The colleague gets the call without a spoken summary. The transcript is in the API.
- Voicemail is not detected: the agent would talk to the machine.
- No calling screen in the dashboard yet.
- A call is linked to its lead after the first useful words ([SALES.md](SALES.md)).
- Calls need the backend on the host: its Docker image has no speech model. In Docker it
  connects to Asterisk, but telephony health answers `503` and no calls are taken.
