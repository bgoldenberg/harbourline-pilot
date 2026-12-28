# Memory decision: Harbourline support agent (week 3)

## Session state (dies with the thread)

Held in `TicketState` (`src/agent.py`) and checkpointed per `thread_id` by
LangGraph's `InMemorySaver`:

- `messages`: the model transcript for this ticket (ticket text, tool calls, tool results)
- `ticket_id`, `customer_id`, `thread_id`
- `steps`: model calls so far, counted against `STEP_BUDGET`
- `pending_action`: the draft update waiting at the gate (ticket id, changes, draft hash)
- `hitl_decision`: the reviewer's decision and, for an approval, its `approval_id`
- `escalation`, `outcome`, `final_text`

**The checkpointer is session state, not memory.** It exists so `interrupt()`
can pause and resume the same thread. `InMemorySaver` loses everything when the
process exits. That's acceptable for this pilot: a run either finishes in one
process or the ticket goes back to the queue.

On the hosted copy, the draft waiting at the gate is also a row in the Postgres
`approvals` table (ADR 3), without the model transcript. Its customer text is
cleared 30 days after the decision or expiry.

## Records that outlive the thread (not memory)

These are system-of-record writes and logs. The agent never reads them back as
context:

- the ticket itself, changed only by an approved `update_ticket` (hosted, a signed-in
  reviewer's tickets are kept in Postgres, ADR 4);
- the approval log (who decided what, on which draft hash);
- the audit log (`runs/week-3/audit.jsonl`, redacted; see `docs/audit-log.md`);
- the escalation hand-off record.

## Persistent memory

**Nothing persistent yet.** Every ticket starts from the ticket text, the
customer's policy record and the handbook. Those are the sources of truth, and
anything remembered from an earlier ticket could go stale or belong to someone
else.

Candidates, not stored until Harbourline confirms there's a use and an owner:

- customer's preferred reply language (would come from the CRM, not from the agent);
- "prefers short replies" style preferences.

If one is added, it goes in a LangGraph `Store` keyed by `customer_id` with a
written reason and a delete path, never in the checkpointer.

## Refused to remember

- **Other customers' records, claim notes and identifiers.** The credential can't
  read them, and nothing about them is kept even when a customer asks (e.g.
  Priya asking for Tom's CLM-20877 notes).
- **Full policy numbers, emails and names in logs.** The audit log stores
  `HM-***18` and `d***@example.com`.
- **Reply and note text in logs.** Stored as length and hash only; the text
  lives on the ticket.
- **Raw drafts after the thread ends.** A rejected draft isn't saved anywhere but
  the run's own trace file.
- **Approval ids for reuse.** They're single-use and bound to one draft hash.
- **Payment or bank details**, if a customer sends them. The agent has no field
  for them.
- **The model's reasoning** across tickets.

## Skill (reusable procedure)

The reply rules in `prompts/agent_v1.md` (cite clause ids, no promised amounts,
customer's language) are the one reusable procedure. They're versioned as a
prompt file, not remembered.

## Specialists vs subagents

One agent with three tools covers this workflow: look up a policy, search the
handbook, propose an update. A **subagent is not justified**. No branch floods
the context: a handbook search returns at most 5 clauses, and a policy lookup
returns one record. A routed specialist would only be worth adding for a second
domain with its own tools (e.g. a billing agent with payment tools behind its
own gate). A subagent would be worth it only if a branch had to read many
documents (e.g. a claims history across years) and return a short summary to the parent.
