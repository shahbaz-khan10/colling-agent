# Production deployment (Phase 12)

How to run the AI Sales Calling Agent on a server, reach it at your own domain over HTTPS,
watch it, back it up and update it. Test results are in [PHASE_STATUS.md](PHASE_STATUS.md).

**Status:** every part below was built and tested on the development PC (Windows 10, Docker
Desktop, RTX 3050) under a test domain with a self-signed certificate. It has **not** been
deployed to a real server, domain or phone network yet: none was available.

Contents: [Architecture](#architecture) · [Server requirements](#server-requirements) ·
[First deployment](#first-deployment) · [Telephony](#telephony) · [Updates and rollback](#updates-and-rollback) ·
[CI/CD](#cicd) · [Monitoring](#monitoring-and-alerts) · [Backups](#backups-and-recovery) ·
[Security](#security) · [Launch checklist](#launch-checklist) · [Maintenance](#maintenance) ·
[Troubleshooting](#troubleshooting)

---

## Architecture

```
            Internet                                   one GPU server (Docker Compose)
 ┌──────────────────────┐   443/80   ┌─────────────────────────────────────────────────────────┐
 │ browsers (dashboard) │──────────▶│ proxy (nginx: HTTPS, rate limits, security headers)     │
 │ Twilio webhooks      │           │   ├─▶ frontend (Next.js)  ──internal──▶ backend         │
 └──────────────────────┘           │   └─▶ backend: only /api/v1/realtime/ws, Twilio paths    │
 ┌──────────────────────┐ SIP/RTP   │ backend (FastAPI + faster-whisper + Qwen3-TTS on GPU)   │
 │ SIP provider         │──────────▶│ asterisk (profile telephony) ◀─ARI─ backend             │
 └──────────────────────┘ (firewall │ postgres 17 (data, product embeddings)  ◀─ backup        │
                          allowlist)│ ollama (profile local-ai, GPU)  ─or─  remote AI gateway │
                                    │ prometheus, alertmanager, node/gpu/blackbox exporters   │
                                    └─────────────────────────────────────────────────────────┘
```

- **Why one GPU server:** speech-to-text and text-to-speech run inside the backend process,
  and a phone call needs an answer in about 2 s. They need an NVIDIA GPU; on a CPU an answer
  took 11-18 s (Phase 8). The model, the speech and the database are best on one machine.
- **Bigger model, separate AI server:** Ollama can run on another GPU server behind
  [deploy/ai-gateway](../deploy/ai-gateway/docker-compose.yml): HTTPS plus a key
  (`OLLAMA_API_KEY`), only the inference paths. The app server still needs a GPU for speech.
- **Vector storage:** the product embeddings are in PostgreSQL (`real[]`, Phase 6). There is
  no separate vector database, so the database backups include them.
- **Networks:** `internal` (database, backups, Asterisk) has no internet access. Only the proxy
  publishes ports, plus Asterisk's SIP/RTP with telephony. Prometheus (9090) and Alertmanager
  (9093) listen on 127.0.0.1 only.

Files: [docker-compose.prod.yml](../docker-compose.prod.yml), [docker-compose.gpu.yml](../docker-compose.gpu.yml),
[.env.production.example](../.env.production.example), [deploy/](../deploy), [scripts/prod/](../scripts/prod).

## Server requirements

Measured with `qwen3.5:9b` (6.6 GB), Whisper `small`, Qwen3-TTS 0.6B on an RTX 3050 8 GB:
all three fit, but with no room to spare.

| | Minimum (tested) | Recommended for production |
| - | - | - |
| GPU | NVIDIA, 8 GB VRAM (RTX 3050) | 16-24 GB VRAM (RTX 4080/4090, A4000/A5000, L4): a second call at once, a bigger model |
| CPU | 6 cores | 8+ cores |
| RAM | 16 GB | 32 GB |
| Disk | 60 GB SSD | 150 GB+ SSD (images 15 GB, models 10 GB, backups, metrics) |
| OS | Ubuntu 24.04 LTS, NVIDIA driver 560+, Docker 27+ with Compose v2, NVIDIA Container Toolkit | same |
| Network | public IPv4, ports 80/443 (and SIP/RTP for Asterisk) | same, static IP |

A small VPS without a GPU **cannot** run this: not the model, not the speech. Phone calls with
one RTX 3050 handle one conversation at a time (`CONV_MAX_SESSIONS`).

## First deployment

On the server, as a user in the `docker` group:

```bash
# 1. Software (Ubuntu 24.04)
sudo apt-get update && sudo apt-get install -y git curl
curl -fsSL https://get.docker.com | sh && sudo usermod -aG docker "$USER"   # log in again
# NVIDIA driver and Container Toolkit: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/
docker run --rm --gpus all nvidia/cuda:12.6.3-base-ubuntu24.04 nvidia-smi   # must list the GPU

# 2. Code
git clone https://github.com/<owner>/<repo>.git /opt/sales-agent && cd /opt/sales-agent

# 3. Settings and secrets
python3 scripts/generate_env.py --production     # .env with random secrets, mode 600
nano .env                                         # DOMAIN, LETSENCRYPT_EMAIL, IMAGE_REGISTRY, AI_COMPANY_NAME, ...
umask 077; printf '%s' 'https://hooks.slack.com/services/...' > secrets/alert_webhook_url

# 4. Speech models (once; never downloaded on start), with the backend image itself
#    (or copy the models/ folder from a machine that has them: about 3 GB)
for m in stt tts; do
  docker run --rm -e HF_HUB_OFFLINE=0 -e HF_HOME=/tmp/hf -e STT_MODEL_DIR=/models/stt -e TTS_MODEL_DIR=/models/tts \
    -v "$PWD/models:/models" --user "$(id -u)" --entrypoint python \
    "$(grep ^IMAGE_REGISTRY= .env | cut -d= -f2)/backend:<commit id>" -m app.$m.download
done

# 5. Images: log in to the registry (a read-only token is enough), then deploy a commit
echo "$GHCR_READ_TOKEN" | docker login ghcr.io -u <github user> --password-stdin
INSECURE=1 scripts/prod/deploy.sh <commit id>     # first time: self-signed certificate

# 6. The AI model (with COMPOSE_PROFILES=local-ai)
docker compose exec ollama ollama pull qwen3.5:9b
docker compose exec ollama ollama pull bge-m3
docker compose restart backend

# 7. Domain and HTTPS: DNS first, then the real certificate
#    DNS at your registrar:  A  app.example.com  -> <server IPv4>   (AAAA for IPv6, optional)
dig +short app.example.com                        # must print the server's address
scripts/prod/init-letsencrypt.sh                  # STAGING=1 first if you are unsure
# 8. First user (owner) and the checklist
docker compose exec backend python -m app.auth.cli --email you@example.com --name "Your Name" --company "Your Company"
scripts/prod/preflight.sh
scripts/prod/verify-backup.sh
```

Building on the server instead of pulling (no registry): `BUILD=1 scripts/prod/deploy.sh <name>`.

### Firewall

Docker's published ports bypass `ufw`. Use the provider's firewall (security group), or the
`DOCKER-USER` chain. Allow in:

| Port | From | For |
| ---- | ---- | --- |
| 22/tcp | your admin addresses | SSH |
| 80/tcp, 443/tcp | anywhere | dashboard, Let's Encrypt, Twilio |
| 5060/udp, 10000-10200/udp | **only your SIP provider's addresses** | Asterisk (profile telephony) |

Everything else closed. Never open 5432 (database), 8000 (backend), 8088 (ARI: whoever reaches
it can place calls), 11434 (Ollama), 9090/9093 (monitoring).

Example with the `DOCKER-USER` chain (SIP provider `198.51.100.0/24`, interface `eth0`):

```bash
sudo iptables -I DOCKER-USER -i eth0 -p udp -m multiport --dports 5060,10000:10200 ! -s 198.51.100.0/24 -j DROP
sudo apt-get install -y iptables-persistent && sudo netfilter-persistent save
```

## Telephony

Nothing in this section has been tried on the public phone network yet (Phase 8 status).
Before any customer is called:

1. **Provider and number.** Choose a SIP trunk provider or Twilio that sells numbers in the
   target country and allows outbound AI calls there. In Pakistan, check the PTA rules for
   telemarketing and caller ID; in the US, TCPA consent and DNC rules; in the UK/EU, Ofcom /
   PECR / GDPR. Get the number and calling permissions in writing.
2. **Settings** in `.env`: `TELEPHONY_PROVIDER`, `TELEPHONY_CALLER_ID` (yours), `TELEPHONY_ALLOWED_COUNTRIES`,
   `TELEPHONY_OUTBOUND_HOURS`, `TELEPHONY_HANDOFF_TARGETS`, `AI_COMPANY_NAME`, and either
   - Asterisk: `COMPOSE_PROFILES=local-ai,telephony`, `ASTERISK_EXTERNAL_ADDRESS` (public IP),
     `SIP_TRUNK_*` from the provider, firewall rule above; or
   - Twilio: `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`; `TELEPHONY_PUBLIC_URL` defaults to
     `https://$DOMAIN`. Webhooks are signed; unsigned requests are refused (tested in Phase 8).
3. **Identity.** Every greeting says the caller is an AI assistant (`TELEPHONY_*_GREETING`
   must keep "AI": the backend refuses greetings that do not). Do not change that.
4. **Recording** stays off (`TELEPHONY_RECORDING_ENABLED=false`) until consent rules for each
   country are clear. Recordings are only downloadable with the API key, and deleted after
   `TELEPHONY_RECORDING_RETENTION_DAYS`.
5. **Authorised test calls**, with numbers whose owners agreed, in this order. Use
   `TELEPHONY_TEST_EXTENSIONS` / your own mobile:

   | Test | How | Expect |
   | ---- | --- | ------ |
   | Health | `curl -s -H "X-API-Key: $KEY" https://$DOMAIN/...` is not public: use `docker compose exec backend python -c "..."` or the dashboard Calls page | `/api/v1/telephony/health` connected |
   | Outbound | `POST /api/v1/calls` with your own number | rings, AI greeting names the company and says it is an AI |
   | Conversation | ask about a product | answers from the catalogue, ~2 s |
   | Interruption | talk over the AI | it stops and listens |
   | Transfer | "can I talk to a person" | `TELEPHONY_HANDOFF_TARGETS` rings |
   | Inbound | call the number | inbound greeting; outside `TELEPHONY_BUSINESS_HOURS` the closed message |
   | Busy / no answer / reject | call a busy line, let it ring, reject | status `busy`, `no_answer`, `rejected` |
   | Hang-up | hang up mid-sentence | status `completed`, call row closed |
   | Provider loss | stop the trunk / Asterisk | `TelephonyDisconnected` alert in 2 min, calls end cleanly |
   | Do not call | add your number, try again | refused |

   Write the results down (date, provider, number, outcome) in PHASE_STATUS.md.

## Updates and rollback

```bash
scripts/prod/deploy.sh <commit id>    # or the Deploy workflow on GitHub
scripts/prod/rollback.sh              # back to the release before the last deploy
scripts/prod/rollback.sh <commit id>  # any earlier release (.deploy/history)
```

`deploy.sh`: checks the settings, backs up the database (`backups/manual/*-pre-deploy-<tag>.dump`),
pulls the images, starts them, waits up to `HEALTH_TIMEOUT` (600 s: the speech models take a
few minutes to load) until every container is healthy **and** `https://$DOMAIN/healthz`
answers. If not, it starts the previous release again by itself and exits 1.

**Migrations** run when the backend starts (`python -m app.database.migrate`). They must only
add (tables, columns, indexes) so the previous release still runs; remove things one release
later. An earlier release on a newer database skips the migrations it does not know instead
of failing. To undo the data changes too, restore the pre-deploy backup (below).

`down -v` is never part of a deploy: it would delete the database volume.

## CI/CD

[.github/workflows/ci.yml](../.github/workflows/ci.yml), on every push and pull request:

- backend: `ruff check`, migrations on an empty PostgreSQL, the whole test suite (tests
  that need Ollama or the speech models are skipped there);
- frontend: typecheck, production build, Playwright on desktop and mobile;
- deployment files: compose validation, `shellcheck`, `nginx -t`, `promtool`, `amtool`;
- on the `calling_agent` branch, after everything passed: images to
  `ghcr.io/<owner>/<repo>/{backend,frontend,asterisk}:<commit id>`.

[.github/workflows/deploy.yml](../.github/workflows/deploy.yml): after CI passed on
`calling_agent`, waits for a person to approve in the `production` environment, then runs
`scripts/prod/deploy.sh <commit id>` on the server over SSH and checks the public address.
"Run workflow" with an earlier commit id rolls back.

Set up once on GitHub:

1. Settings > Environments > New `production` > Required reviewers: who may approve.
2. Settings > Secrets and variables > Actions:
   - variables `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_PATH` (e.g. `/opt/sales-agent`), `PUBLIC_URL` (`https://app.example.com`);
   - secrets `DEPLOY_SSH_KEY` (a new key used only for this; its public half in the server
     user's `~/.ssh/authorized_keys`) and `DEPLOY_KNOWN_HOSTS` (`ssh-keyscan <server>`).
3. On the server: `docker login ghcr.io` with a token that can read packages.

Without `DEPLOY_HOST` the deploy job is skipped, so nothing is deployed by accident.

## Monitoring and alerts

Prometheus scrapes every 30 s and keeps 30 days. Look at it over SSH:
`ssh -L 9090:127.0.0.1:9090 -L 9093:127.0.0.1:9093 server`, then http://localhost:9090/alerts.

| Watched | Source | Alert (after) |
| ------- | ------ | ------------- |
| Site up over HTTPS, certificate | blackbox probe of `https://$DOMAIN/healthz` | `SiteDown` (2 m), `CertificateExpiresSoon` (< 14 days) |
| Backend | `up{job="backend"}` | `BackendMetricsMissing` (2 m) |
| Database | `sales_agent_component_up{component="database"}` | `DatabaseDown` (1 m) |
| Ollama and the model | `component="ai"` | `AIModelUnavailable` (2 m) |
| Speech-to-text, text-to-speech | `component="stt"`, `"tts"` | `SpeechToTextDown`, `TextToSpeechDown` (5 m) |
| Telephony provider | `component="telephony"` | `TelephonyDisconnected` (2 m) |
| Failed calls | `sales_agent_calls_ended_recent{status="failed"}` (last 15 min) | `ManyFailedCalls` (≥ 3) |
| API errors | `sales_agent_http_requests_total` | `APIErrors` (> 5 % 5xx for 5 m) |
| Response time | `sales_agent_http_request_duration_seconds` | `SlowAPI` (p95 > 2 s, model/speech routes excluded) |
| CPU, RAM, disk | node-exporter | `HighCPU`, `LowMemory`, `LowDisk` |
| GPU temperature, memory | nvidia_gpu_exporter | `GPUHot`, `GPUMemoryFull`, `GPUMissing` |
| Backups | backup job via node-exporter textfile | `BackupMissing` (> 26 h), `BackupNeverRan` |

Alerts go to the Slack-compatible webhook in `secrets/alert_webhook_url` (Slack, Mattermost,
Rocket.Chat; Discord with `/slack` appended). Metrics carry route templates, statuses and
component names, never phone numbers, names or messages. Logs are JSON, rotated (5 × 20 MB per
container); nginx logs leave out query strings.

Send a test alert after setup:

```bash
docker compose exec alertmanager amtool alert add TestAlert severity=warning \
  summary="Test alert from the sales agent" --alertmanager.url=http://127.0.0.1:9093
```

## Backups and recovery

- **Daily** `pg_dump` at `BACKUP_HOUR` (UTC) into `backups/daily` (7 kept), Sundays also into
  `backups/weekly` (4 kept); before every deploy into `backups/manual` (kept until you delete
  them). Each dump is checked with `pg_restore --list` and gets a `.sha256`.
- The product embeddings are in the database, so they are in every dump. Ollama models and
  speech models are not backed up: download them again. Settings: keep `.env` and
  `secrets/` in a password manager. Nothing else on the server is needed.
- **Off the server:** a backup on the same disk does not survive the server. Copy `backups/`
  every day, e.g. with `rclone` to object storage with versioning:

  ```bash
  # crontab -e   (03:30, after the 02:00 backup)
  30 3 * * * rclone sync /opt/sales-agent/backups remote:sales-agent-backups --backup-dir remote:sales-agent-backups-old/$(date +\%F)
  ```

Commands:

```bash
scripts/prod/backup-now.sh [label]           # a dump now
scripts/prod/verify-backup.sh [file]         # restore into a temporary database and compare; monthly
scripts/prod/restore-db.sh backups/daily/sales_agent-20270101T020000Z.dump
```

`restore-db.sh` never deletes: it restores into a new database, stops the backend, **renames**
the live database to `<db>_before_restore_<time>`, gives the restored one its name and starts
again. To undo, rename them back. Drop the old copy only when you are sure.

**Recovery of a lost server:** new server, [First deployment](#first-deployment) steps 1-5 with
the saved `.env` and `secrets/`, copy the latest dump into `backups/manual/`, then
`restore-db.sh` it, `init-letsencrypt.sh`, `preflight.sh`.

## Security

| Check | How it is handled |
| ----- | ----------------- |
| HTTPS | nginx: HTTP → 301 HTTPS, TLS 1.2/1.3, HSTS (1 year), Let's Encrypt with automatic renewal |
| Sign-in | dashboard and API need a sign-in or the API key (Phase 11); the session cookie is `HttpOnly; Secure; SameSite=Strict` |
| Roles | owner / admin / member; only owners and admins change the catalogue; CRM rules per role (Phase 9) |
| Rate limits | nginx per address: sign-in 10/min, API 20/s (bursts allowed); the backend also slows password guessing per account |
| Backend exposure | only the voice WebSocket and Twilio's signed webhooks pass the proxy; `/metrics`, `/docs`, the API itself do not |
| Database | no published port, an internal network without internet access, a generated password |
| Secrets | in `.env` (mode 600) and `secrets/`, never in Git (`.gitignore`); the backend refuses to start in production with placeholder secrets or `CORS_ORIGINS=*` |
| Webhooks | Twilio signatures checked (Phase 8); ARI never published |
| Customer data | metrics and alerts carry no customer data; logs carry ids, not message text; recordings off by default, API key needed, deleted after the retention period |
| Containers | backend and frontend run as non-root users; memory limits; images pinned |
| AI identity | every greeting says it is an AI assistant; the backend refuses greetings without it |

## Launch checklist

`scripts/prod/preflight.sh` checks the first group automatically. Do not take customer calls
until every box is ticked.

- [ ] `preflight.sh`: 0 failed (settings, placeholders, services healthy, HTTPS with a trusted certificate, HTTP redirect,
      sign-in required, backend/metrics/docs not public, HSTS, database, model, STT, TTS, migrations, backups, Prometheus, Alertmanager)
- [ ] `verify-backup.sh` passed, and the off-server copy exists
- [ ] A test alert reached the team
- [ ] A rollback was rehearsed (`rollback.sh`, then deploy again)
- [ ] Number, caller ID and permission to call confirmed for each target country; recording consent decided
- [ ] Every authorised test call in [Telephony](#telephony) passed and was written down
- [ ] Owner account created; no test users left; `AI_COMPANY_NAME` correct

## Maintenance

| When | What |
| ---- | ---- |
| Every release | `deploy.sh` (or the workflow); watch the alerts for an hour |
| Weekly | look at Prometheus alerts and disk; `docker system prune -f` (keeps volumes and running images) |
| Monthly | `verify-backup.sh`; `sudo apt-get upgrade` and reboot in a quiet hour; check certificate expiry alert is silent |
| New model | `docker compose exec ollama ollama pull <model>`, set `OLLAMA_MODEL`, `docker compose up -d backend`; try it on a test call first |
| Image updates | change the pinned versions in `docker-compose.prod.yml` in a branch; CI checks the configuration |

## Troubleshooting

| Symptom | Look at |
| ------- | ------- |
| `deploy.sh` rolled back | its output shows the last 40 backend log lines; `docker compose logs backend` |
| Backend unhealthy for minutes after start | the speech models are loading (2-4 min); `docker compose logs -f backend` |
| `AIModelUnavailable` | `docker compose exec ollama ollama list`; the remote gateway's key; `OLLAMA_BASE_URL` |
| `TextToSpeechDown` | `docker compose exec backend nvidia-smi`; models in `MODELS_DIR/tts`; GPU memory (`GPUMemoryFull`) |
| Certificate errors | `docker compose logs certbot`; DNS still points here; port 80 open |
| 429 Too Many Requests | `RATE_LIMIT_API` / `RATE_LIMIT_LOGIN` in `.env`, then `docker compose up -d proxy` |
| Calls fail | `docker compose logs asterisk backend`; firewall allowlist; `SIP_TRUNK_*`; provider portal |
