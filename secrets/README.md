# secrets/

Files here are never committed (see `.gitignore`). Each holds one secret on one line.

| File | Used by | Content |
| ---- | ------- | ------- |
| `alert_webhook_url` | Alertmanager | Slack-compatible incoming webhook for alerts (Slack, Mattermost, Rocket.Chat, or Discord's webhook address followed by `/slack`) |

Create with `umask 077; printf '%s' 'https://hooks.slack.com/services/...' > secrets/alert_webhook_url`.
