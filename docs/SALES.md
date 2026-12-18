# Sales intelligence (Phase 7)

Helps the AI understand a customer, recommend a fitting product, answer objections
honestly and stop when the customer says no. It also keeps a lead for the team. It is
part of the existing conversation service, so chat, the voice page and phone calls use it.

## How a turn works

1. `state.read` reads the stored messages: needs, budget, timeline, objections, products
   discussed, decisions. Rules, not a second model call; about 35-85 ms per turn together
   with retrieval. The state is recomputed every turn, so a withdrawn turn leaves nothing.
2. `state.next_stage` picks the stage. `advisor` picks products from the Phase 6 catalogue:
   comparison, alternatives when one is unavailable or above the budget.
3. The model gets short guidance ("THIS CUSTOMER") and writes its own words. There is no script.
4. `guardrails` removes or replaces: unknown prices, discounts and facts, order claims,
   pressure, repeated questions, selling after a no, features of another product.
5. `sync` stores the lead, the score and the evidence.

A request for a person gets a fixed reply: selling stops and the lead is marked for
follow-up with the reason. On a call, the Phase 8 transfer runs as before.

If this module fails, the conversation continues without it.

## Rules it keeps

- An order is never reported as placed. Only an outcome recorded through the API is a purchase.
- A customer who declined is not called again, unless `consent.obtained_at` is later than the refusal.
- A price that is missing or outdated is not said.

## Score (0-100)

Interest, budget, requirements, readiness and timeline, each with a reason and the
customer's words. It sums up what was said; it is not a prediction.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `SALES_ENABLED` | `true` | `false`: conversations work as before Phase 7 |
| `SALES_PLAYBOOK_FILE` | empty | JSON with changes to stages, objections, weights, limits. Example: `config/sales_playbook.example.json` |
| `SALES_ANALYZE_AFTER_CALL` | `true` | The model summarises a finished call when no other call is active |

## API

Prefix `/api/v1/sales`. Every request needs `X-API-Key` (= `TELEPHONY_API_KEY`).

| Method | Path | |
| --- | --- | --- |
| GET | `/leads` | List and filter |
| GET, PATCH, DELETE | `/leads/{id}` | Details with evidence; name, follow-up done; delete |
| POST | `/leads/{id}/outcomes` | Confirmed purchase (order reference required), appointment, lost |
| GET | `/conversations/{id}` | Assessment of one conversation |
| POST | `/conversations/{id}/analyze` | Write the summary now |
| GET | `/analytics` | Calls, interested, qualified, objections, handoffs, purchase intent, confirmed purchases |
| GET | `/playbook` | The playbook in use |

## Database

Migration `86910114aa56`: `leads`, `lead_assessments`, `sales_outcomes`. One lead per phone
number, or per conversation when there is no number.

## Tests

    cd backend
    .venv\Scripts\python -m pytest tests/test_sales_units.py tests/test_sales_api.py
    .venv\Scripts\python -m pytest tests/test_sales_integration.py -s     # real models, empty catalogue
    python ../scripts/telephony_live_test.py sales                        # real SIP call, see TELEPHONY.md

## Limits

- Needs, objections and refusals are recognised by English rules. Unusual wording can be missed.
- The feature check compares words. It can miss a false claim phrased in other words
  (seen: "also stay in your ears" about a product without ear hooks).
- Currencies are not converted.
- Leads are shown on the CRM pages of the dashboard, after signing in: see [CRM.md](CRM.md).
- Leads hold personal data. There is no automatic deletion; use DELETE.
