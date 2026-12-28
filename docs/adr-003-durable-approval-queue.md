# ADR 3: A Postgres approval queue for drafts waiting at the gate

- **Status:** Accepted
- **Date:** 2026-12-23 (proposed, accepted and implemented)
- **Decider:** Beni Goldenberg

## Context

*This section describes the code before this decision was implemented.*

ADR 2 said to revisit when "paused runs must survive a restart or wait for
hours". Any pilot with a real ticket store and real reviewers meets that
condition. Today a paused run waits in one of two places:

- **Local server:** in memory (`InMemorySaver`, `RUNS`). A restart loses it.
- **Vercel:** in the reviewer's browser, as a signed token that expires after
  1 hour (`demo/gate.py`, `sign`).

The signature stops edits, but not reuse. `ApprovalLog` is rebuilt empty on
every request, so "single-use" holds only within one request. We tested this on
2026-12-23 with the fake model: one token sent to `/api/w3/sync/decide` three
times returned `updated`, `updated` (with a second approval id) and `rejected`.
It does no harm in the demo, because each request writes to its own throwaway
copy of the tickets. Against a real store it would be two writes and a
contradictory record.

Two related gaps: only the browser holding the token can decide, so there is no
shared queue, and `reviewer` is whatever name the request sends.

The design must keep ADR 2's rule (only `execute` writes, with an approval id a
person's decision minted) and `docs/memory.md`'s rule to store little.

## Decision

Keep each waiting draft as one row in a Postgres `approvals` table, and let a
decision claim that row exactly once. The signed token is removed. (The proposal
kept the token for the demo until a real ticket store existed; on acceptance we
shipped the table to the hosted demo right away.)

- **Pause:** insert the ticket id, ticket version, changes, draft hash, status
  `pending` and an expiry time. The browser gets only the row id.
- **Decide:** `UPDATE ... SET status = 'approved' WHERE id = ? AND status =
  'pending' AND expires_at > now() RETURNING *`. No row back means someone
  already decided or it expired, so return 409 and write nothing. An edit saves
  the edited changes and their new hash in the same statement.
- **Write:** rebuild the graph at the gate, as `/sync/decide` does now, and let
  `execute` write. If tickets are in the same database, claim and write in one
  transaction. If they are in an outside helpdesk, send the approval id as the
  idempotency key and mark the row `written` afterwards. A crash in between
  leaves `approved`, which is safe to retry only if the helpdesk honours the key.
- **Stale drafts:** refuse the write if the ticket's version changed while the
  draft waited.
- **Reviewer:** take the name from the signed-in user, never the request body.

## Options considered

| Option | Complexity | Survives restart | One decision per draft | Why / why not |
| --- | --- | --- | --- | --- |
| Keep the signed token | None | Yes, for 1 hour | No | Right for the demo: no database. Cannot prevent reuse without server-side state |
| LangGraph `PostgresSaver` | Medium | Yes | Not by itself | The path ADR 2 named, and the least code for the pause. But it saves run state, not our approval log, so we would still need the table above. By default it also stores the full state at each step, including customer messages |
| Durable workflow engine (e.g. Temporal) | High | Yes | Yes, with work | A new platform for one pause and one write |
| **Postgres approvals table** | **Medium** | **Yes** | **Yes, by the conditional update** | **Chosen: fixes reuse and gives a shared queue, with one small row per draft** |

The deciding fact is that **the model is never called after the gate**. What
must survive the wait is the draft, not the conversation, so a row is enough.
If the agent ever needs to continue reasoning after a decision (for example, to
redraft from a reviewer's comment), `PostgresSaver` becomes the better fit for
the pause, alongside this table.

## Consequences

**Good:** a draft can wait days and any reviewer can pick it up. Two clicks, or
two reviewers, produce one write. The approval history becomes a real record.

**Bad:** the pilot gains a database to run, back up and secure, and it holds
customer reply text, so it needs a retention period. We own the pause and
restore code instead of using LangGraph's. The reviewer screen can no longer
show the full transcript after a restart unless we choose to store it.

**Revisit when:** the agent must continue after a decision; one ticket needs
several approvals; or Harbourline's helpdesk has its own approval queue.

## Implementation

`src/approvals.py` (queue and claim), `db/001_approvals.sql` (table),
`demo/weeks.py` (`_enqueue`, `_restore`, `/api/w3/drafts`), tests in
`tests/test_approvals.py`. The graph, tools and prompts did not change: the claim
happens inside `ApprovalLog.record`, which `hitl` calls before `execute` can run.

Defaults we chose, for Harbourline to confirm: a draft expires after 72 hours,
and the customer text of a decided or expired draft is cleared after 30 days.
Clearing runs when the next draft is saved, not on a timer.

**Still true after this change (until ADR 4):** tickets are a throwaway copy per run, so
"written" means written to that copy. Reviewers share one password and type
their own name, so the recorded name is not proof of identity.

## Action items

1. [ ] Confirm with Harbourline: where tickets live, how long a draft may wait,
       how long to keep reply text, and how reviewers sign in.
2. [x] Add the `approvals` table behind the existing `ApprovalLog` interface,
       with the in-memory version kept for tests and the demo.
3. [x] Add tests: a second decision gets 409; two simultaneous decisions make
       one write; an expired draft and a changed ticket are both refused.
4. [x] Return a row id from `/sync/start` in place of the token.
5. [x] Set retention.
6. [x] ([ADR 4](adr-004-ticket-store-and-reviewer-sign-in.md)) Take the reviewer from a real sign-in.
7. [x] (ADR 4, with one transaction in place of a retry) When a real ticket store arrives: write with the approval id as the
       idempotency key, and retry rows left in `approved`.

## Sources

- Code: `demo/weeks.py` (`w3_sync_decide`, `_deps`), `demo/gate.py`,
  `src/tickets.py` (`ApprovalLog`), `src/agent.py` (`hitl`, `execute`)
- [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers):
  what is saved at each step, and `PostgresSaver` for production
