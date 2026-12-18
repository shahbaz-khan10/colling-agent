# CRM: customers, leads and follow-ups (Phase 9)

Keeps one record per customer, connects every phone call to it, and tracks leads and
follow-ups for the sales team. It uses the Phase 7 leads and the Phase 8 calls; there is
no second lead or call table.

## Start

```bash
cd backend
alembic upgrade head
# There is no public sign-up. This creates the first owner and asks for a password:
python -m app.auth.cli --email you@example.com --name "Your Name" --company "Your Company"
```

Then open `/customers` in the dashboard and sign in. Add colleagues under **Settings**.
Run the same command again to set a new password if you forget it.

Calls that ended before the first account existed are entered automatically within a few
minutes (while `CRM_BACKGROUND=true`).

## Who sees what

| Role | Sees | May also |
| --- | --- | --- |
| Owner | everything in the organization | manage all users |
| Admin | everything in the organization | erase customers, assign work, manage sales representatives |
| Sales representative (`member`) | customers that are unassigned, assigned to them, or have a lead or open follow-up assigned to them | take unassigned work or give back their own |

A record someone may not see answers 404. Another organization's data is never visible.
Calls without a customer (hidden number) are shown to admins only.

## Duplicates

A phone number (stored as `+923001234567`, however it was typed) or an e-mail address (lower
case) exists once per organization. The database enforces it. A name alone is not a
duplicate. The API answers 409, with the existing customer's id if you may see it.

## After a call

`CallService._finalize` → `app/crm/sync.py`, once per call:

1. Find the customer by number, or add one. Hidden numbers get no customer.
2. Connect the call and the Phase 7 lead to the customer.
3. Add what the customer said: requirements, objections, products, budget, time frame, intent.
4. Move the lead if there is a reason, and write that reason to the timeline.
5. Write a short summary: first one built from stored facts, then the Phase 7 model summary when it is ready.

Rules:

- An empty value never replaces a known one. A name is only filled in when it was unknown,
  and only from a sentence like "My name is Sara".
- Product, budget and time frame entered by a person are not changed by calls.
- Calls only move a lead forward: contacted → interested → follow up → qualified.
  A refusal makes it lost. Only new interest reopens it, and never if a person closed it.
- A refusal does not override a status of interested or higher that a person set; it is
  noted on the timeline. "Do not call me again" always does.
- A call never makes a lead converted. That needs a person or a confirmed purchase.
- A customer who asked for a person and did not get one gets a follow-up, due after
  `CRM_FOLLOW_UP_HOURS`. Only one is open at a time.

**Follow-ups never dial.** They are tasks for people. The Phase 8 rules for calls (consent,
do-not-call list, calling hours) are unchanged. A call follow-up cannot be planned for a
number on the do-not-call list, and planned ones are cancelled when a customer opts out.

## API

All need `Authorization: Bearer <token>` from `POST /api/v1/auth/login`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/auth/login`, `/auth/logout`, `/auth/password` | Sign in, sign out, change password |
| GET | `/auth/me`, `/auth/colleagues` | Yourself; people work can be assigned to |
| GET, POST, PATCH | `/auth/users`, `/auth/users/{id}` | Manage users (admin) |
| GET, POST | `/crm/customers` | Search, filter; add |
| GET, PUT, DELETE | `/crm/customers/{id}` | Read; change the sent fields; erase (admin) |
| GET | `/crm/customers/{id}/timeline` | Activity, newest first |
| POST | `/crm/customers/{id}/notes` | Note, or a contact by a person |
| GET, POST | `/crm/leads` | List, add |
| GET, PUT | `/crm/leads/{id}` | Detail with score reasons; change |
| GET | `/crm/calls`, `/crm/calls/{id}` | Call history; one call with transcript |
| GET, POST | `/crm/followups` | List (`overdue=true`), plan |
| PUT | `/crm/followups/{id}` | Move, complete, cancel, reopen |
| GET | `/crm/reminders` | Your overdue and next-24-hour follow-ups |

The Phase 7 `/sales` endpoints stay as they were, for other systems with the API key.

## Privacy and security

- Passwords: scrypt with a salt. Sessions: a random token, stored only as a hash; expires after
  `AUTH_SESSION_HOURS`. Eight wrong passwords lock an account's sign-in for 15 minutes.
- In the browser the token is in an httpOnly, SameSite=Strict cookie; scripts cannot read it. The
  Next.js server refuses changes coming from another website.
- Logs contain ids, not names, numbers, e-mail addresses or tokens.
- Phone conversations are no longer available through the open `/ai/conversations` endpoints.
- **Erase** removes the customer, leads, follow-ups, timeline, transcripts and recordings.
  Anonymous call figures stay. If the customer had refused calls, the number stays on the
  do-not-call list.
- `CRM_RETENTION_DAYS` erases customers without contact for that long. It is off by default.
  Customers with an open follow-up are kept.

Use HTTPS outside your own computer: without it, passwords travel unprotected.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `AUTH_SESSION_HOURS` | `12` | Sign in again after this time |
| `CRM_ORGANIZATION` | empty | Slug of the organization that owns phone calls. Only needed if there are several |
| `CRM_BACKGROUND` | `true` | Enter missed calls and apply retention |
| `CRM_FOLLOW_UP_HOURS` | `24` | Due time of an automatic follow-up |
| `CRM_RETENTION_DAYS` | `0` | `0` = never erase automatically |

## Limits

- Reminders are shown in the dashboard only; no e-mail or push message is sent.
- Two existing customers cannot be merged.
- All phone calls belong to one organization.
- Recordings are deleted by the telephony service, so it must be running for that.
- Chat and browser voice conversations are not linked to customers (they have no number).
- The sign-in limit is kept in memory: it restarts with the backend.
- Products, playground and voice pages need a sign-in too (Phase 11). Members can read the catalogue; only owners and admins change it.
