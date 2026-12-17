# Dashboard and analytics (Phase 10)

All figures are counted from existing rows when a page is opened: `calls`, `leads`,
`crm_activities`, `sales_outcomes`, `lead_assessments`, `conversation_messages` and
`conversation_events`. There is no statistics table and no example data.

| Page | Content |
| ---- | ------- |
| `/` | 12 key figures with the change since the period before, calls, funnel |
| `/sales` | Leads, conversion rate, wish to buy, confirmed sales, products, funnel, the leads themselves |
| `/analytics` | Tabs: calls, AI agent, reports |
| `/system` | Service health and planned modules (was the old dashboard) |

## What the figures mean

| Figure | Definition |
| ------ | ---------- |
| Period | Days in `TELEPHONY_TIMEZONE`. A running period is compared with the same part of the one before (today until 14:00 with yesterday until 14:00) |
| Change in % | Only if the first call or customer is at least as old as the previous period, and the old value is not 0 |
| Calls | Calls that have ended, by start time. Each is exactly one of: answered, missed (incoming), not reached (outgoing), failed (technical) |
| Total customers | All customers at the end of the period, not only new ones |
| Interested, qualified, converted, lost leads | Leads that got this status in the period and were not set back since |
| Conversion rate | Of the leads **created** in the period, the share that is converted now |
| Want to buy | Leads whose conversation in the period showed a wish to buy, without a confirmed purchase. **Not a sale** |
| Confirmed sale | A purchase in `sales_outcomes`, which always has an order reference and was reported by a person or order system |
| Confirmed amount | Sum per currency, only of purchases reported with an amount. Converting a lead in the CRM stores no amount |
| Product interest | Leads that talked about the product, or have it entered. A lead can count for several products |
| Funnel | Leads created in the period and the furthest stage each reached. A lost lead counts as far as it had come. A stage opens its leads |

AI agent (answered calls with an AI conversation):

| Figure | Source |
| ------ | ------ |
| Response time | `tts_started.response_ms`: end of the customer's speech to the first sound of the answer |
| Speech recognition | `stt_completed` |
| Ollama | Total time that Ollama itself reports per answer |
| Speech generation | `tts_started`: until the first part of the answer is ready |
| Interrupted | `ai_interrupted` while an answer was spoken (not for fixed sentences) |
| Failed | Call failed, or ended by `audio_failed`, `interrupted`, `server_shutdown`, `provider_disconnected` |
| Completed | Not failed, and the customer said something. It says nothing about a sale |

## Filters

Period (today, 7 days, 30 days, this month, own dates up to 731 days), product, current lead
status, call outcome. They are in the page address and apply to every figure and export.
With a product or lead status, only calls linked to such a lead count. With a call outcome,
leads count if they had such a call in the period.

## API

`GET /api/v1/analytics/` + `overview`, `calls`, `sales`, `leads`, `agent-performance`,
`conversion-funnel`, `filters`, `reports`.

Parameters: `period` (`today|7d|30d|month|custom`), `date_from`, `date_to`, `product_id`,
`lead_status`, `call_outcome`; `bucket` (`day|week|month`) for calls, sales and
agent-performance; `stage`, `q`, `limit`, `offset` for leads; `type`
(`daily_calls|weekly_calls|monthly_sales|lead_performance|agent_performance`) and `format`
(`json|csv|xlsx`) for reports. Unknown or wrong parameters give 422.

The older `GET /api/v1/sales/analytics` (API key) is unchanged.

## Rights and privacy

- Every endpoint needs a login. Users see what they see in the CRM: owners and admins the
  whole organization; members only unassigned customers and their own.
- Exports use the same rights and filters. They hold customer names, but no phone numbers
  or e-mail addresses. Each export is logged with user, type and row count, without content.
- Text that looks like a formula is neutralized in CSV and stored as text in Excel.
- When a customer is erased, a confirmed sale keeps counting for owners and admins, without
  any link to the person (`sales_outcomes.organization_id`).

## Speed

Migration `8d12806b8f0a` adds indexes on calls (organization, start), timeline
(organization, kind, time), leads (created) and outcomes (time). Measured on the development
PC with 100,000 calls, 1.2 million events and 600,000 messages in 3 organizations: all
endpoints under 0.3 s for 30 days; for a whole year up to about 1 s (AI agent).

## Limits

- The figures are not live; reload the page or change a filter.
- Erasing a customer deletes the conversation, so its AI times disappear too.
- Browser conversations (Live Conversation page) are not phone calls and are not counted.
- Lead status history starts with Phase 9.
- A report has at most 50,000 leads.
