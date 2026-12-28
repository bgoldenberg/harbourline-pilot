# ADR 4: Tickets live in Postgres, and only a signed-in reviewer can change one

- **Status:** Accepted
- **Date:** 2026-12-23
- **Follows:** [ADR 3](adr-003-durable-approval-queue.md), action items 6 and 7

## Context

After ADR 3 each draft could be decided only once, but two things were still
stand-ins. An approved reply was written to a copy of the ticket that vanished
with the request. And reviewers shared one password and typed their own names,
so an approval did not show who gave it.

## Decision

Keep tickets in the same Postgres database as the approvals, commit the approval
and the ticket change together, and let only a listed reviewer, signed in with a
one-time code sent to their email, work on those tickets.

People with only the shared password still get the full demo as **practice**, on
throwaway tickets with a typed name.

## Options considered

| Option | Why not |
| --- | --- |
| Ticket store: Harbourline's own helpdesk | The right end state, but we don't know which one it is. A write there can't share a transaction with the approval, so it needs the approval id as an idempotency key and a retry |
| Ticket store: a separate database | Two commits. A crash between them leaves an approved draft that was never written |
| **Ticket store: a table beside `approvals`** | **Chosen: one transaction covers the claim, the write and the event log** |
| Sign-in: one password per reviewer | We would store and reset passwords, and a shared password still looks like a person |
| Sign-in: Google through Neon Auth | Needs our own Google OAuth app for production, and assumes every reviewer has a Google account |
| **Sign-in: emailed code through Neon Auth** | **Chosen: no passwords, already provisioned with the database, and it proves control of the mailbox** |
| Require sign-in for everything | Course reviewers with the shared password could no longer try the approval step |

## How it works

- A ticket has a `version` that goes up on every change. A draft is bound to the
  version the agent read. If the ticket has moved on, the decision gets a 409,
  nothing is written, and the draft is no longer offered.
- `POST /api/w3/sync/decide` runs in one transaction: claim the approval, update
  the ticket, add a `ticket_events` row, mark the approval written. Any failure
  undoes all of it, and the draft keeps waiting.
- `reviewers` is the list of who may sign in. It is read on every request, so
  `active = false` removes someone at once. No email address is in the repo.
- Our cookie lasts 12 hours and is signed with `SESSION_SECRET`. If that is not
  set, sign-in is off. There is no fallback key made from the shared password,
  because anyone who knew the password could then forge a reviewer.
- The agent, its tools and its prompts did not change. Evals, scripts and
  practice runs still use the in-memory store.

## Consequences

**Good:** an approved reply is kept, can't be half-saved, and names someone who
controlled that mailbox.

**Bad:** we now hold ticket text with no expiry. The 30-day clearing in ADR 3
covers drafts only. Sign-in depends on Neon Auth and on email arriving. Its shared
sender is rate-limited and meant for development, so real use needs our own SMTP.
Asking for a code takes slightly longer for a listed address, which could hint at
who is a reviewer to someone who already has the shared password.

**Revisit when:** Harbourline names its helpdesk, or wants its own single sign-on.

## Still a stand-in

- The tickets are the seven fictional ones, plus any a reviewer writes. All belong
  to customer C-1003, because the records sandbox credential covers only them.
- Nothing is sent to a customer. "Written" means saved on the ticket.
- An escalation is shown on the page but not saved on the ticket.

## To go live

1. [ ] Run `db/002_tickets_and_reviewers.sql` on the production database, before deploying.
2. [ ] Add the site to Neon Auth's trusted domains and turn off "Allow Localhost".
3. [ ] Add reviewers: `INSERT INTO reviewers (email, name) VALUES ('<lower-case email>', '<name>');`
4. [ ] Deploy, then sign in, approve one ticket and check its row.
5. [ ] Confirm with Harbourline: helpdesk, how long to keep ticket text, single sign-on.
6. [ ] Set our own email sender before anyone outside the project relies on it.

## Sources

- Code: `src/ticketdb.py`, `src/approvals.py` (`transaction`), `demo/reviewer.py`,
  `demo/weeks.py`; tests in `tests/test_ticketdb.py`
- [Neon Auth email codes](https://neon.com/docs/auth/guides/plugins/email-otp),
  [production checklist](https://neon.com/docs/auth/production-checklist)
