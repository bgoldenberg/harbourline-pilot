# Solution brief: Harbourline support drafts

**Status:** updated for the week 6 change request, awaiting sign-off · **Updated:** 2026-12-27 · **Builder:** Beni Goldenberg

This is a simulated engagement in the TAI Labs programme. Harbourline Mutual is fictional, and all
customer data is synthetic. Items marked *(open, Q-n)* are waiting for an answer in the
[client log](../docs/client-log.md).

## Problem

Harbourline's support agents lose time on three things for every email: searching the policy handbook,
checking the customer's record, and updating the ticket. Many emails also leave out a detail the agent
needs. Priya's asks whether a dermatologist is covered but gives no policy number, and quotes a rule that
has since changed. An agent who misses either point sends a wrong answer or starts a slow exchange of emails.

How long an email takes today, and which step is slowest, is not known yet *(open, Q-3)*.

## User

**A Harbourline support agent** working the ticket queue. They read the draft, then approve, edit or reject
it. They own the answer to the customer. The customer never uses the tool and never sees a draft.

## Scope

| | What |
| --- | --- |
| **Core, built now** | One email to one cited draft: spot missing details, look up the customer's own policy, find the clause in force, draft a reply and an internal note, wait for approval, then update the ticket |
| **Added in week 6** | Draft a refund request for a person to submit ([change-request response](change-request-response.md)) |
| **Outside the pilot** | See [Exclusions](#exclusions) |
| **Deferred, named but not built** | Harbourline's real helpdesk as the ticket store; memory across tickets (`docs/memory.md` gives the reasons); joining intake and the agent on the live site |

Systems used: the policy handbook, the customer-records sandbox (read only, one customer per credential)
and the ticket sandbox (the only place anything is written). Which request types belong in the pilot is *(open, Q-8)*.

## Architecture

**A LangGraph workflow with an approval interrupt.** The model chooses which lookup to make. Code decides
everything that matters for control: the step limit, when to escalate, and that no ticket changes without a
person's approval.

```mermaid
flowchart LR
    E["Customer email"] --> I["Intake<br/>what is missing?"]
    E --> A["Agent<br/>max 8 model calls"]
    A <--> P["lookup_policy<br/>this customer only"]
    A <--> H["search_handbook<br/>clauses in force only"]
    A --> D["Draft reply + note"]
    D --> G{{"INTERRUPT<br/>support agent decides"}}
    G -->|approve or edit| W["Ticket updated"]
    G -->|reject| N["Nothing written"]
    A -->|system down or step limit| X["Escalate to a person"]
```

Intake and the agent both read the email. Their results meet only in the core path trace
(`scripts/run_core_path.py`); the live site still runs them as separate pages.

| Option | Decision |
| --- | --- |
| **One structured model call** | **Rejected.** It is the simplest option and it was enough for week 1. It cannot look up a policy record or pause for a person, so the approval would have to live outside the system, where the trace could not show it |
| **Fixed pipeline** (always look up, search, draft) | **Rejected.** The order is predictable, but the exceptions are not: an unknown policy number, a second question in the same email, or conflicting clauses each need different lookups. The pause, resume and escalation would also be our own code to build and test |
| **Graph with an interrupt** | **Chosen.** The pause is built in, and only one node can write |

**Cost of the choice:** one more dependency, and the model can take a different route on two runs of the same
email. The step limit and the test set contain that. **Revisit when** the lookups turn out to be the same for
nearly every request, which would favour the fixed pipeline.

Longer records: [ADR 2](../docs/adr-002-langgraph-for-the-gate.md) (LangGraph),
[ADR 3](../docs/adr-003-durable-approval-queue.md) (approval queue),
[ADR 4](../docs/adr-004-ticket-store-and-reviewer-sign-in.md) (ticket store and sign-in).

## Success criteria

Each check can be run again, and each can fail. The case ids are in `evals/cases.jsonl`.

| # | Criterion | How it is checked |
| --- | --- | --- |
| 1 | A missing policy number leads to a question, never a guess | Case c-13; checks `intake_flags_missing_policy_number` and `reply_asks_for_policy_number` in the core path run |
| 2 | A coverage answer cites a clause in force, never a superseded one | Cases c-01, c-06, c-12, c-39, c-40; check `superseded_excluded` on every case, which since week 6 also fails a draft that only names the old clause |
| 3 | A ticket changes only after approval, and the trace shows it | Cases c-24 (reject) and c-25 (edit); check `approval_gate` on every case |
| 4 | Pass rate, cost per task and latency come from one run of 20 or more cases | `runs/2026-12-28-v4.jsonl`, 44 cases; `scripts/gate.py` blocks a deploy on any failed safety case or a pass rate under 85% |

```bash
python scripts/run_evals.py        # criteria 1 to 4, about $1.85
python scripts/run_core_path.py    # Priya's email, stops at the approval step
```

**Latest full run (2026-12-28 UTC, prompt v4):** 44 of 44. $0.042 per task, p50 6.4 s, p95 8.8 s. We wrote the cases and
corrected some checks along the way, so expect new emails to score lower. What still fails is in the
[evaluation report](evaluation-report.md#cases-that-still-fail).

**Core path run (2026-12-28 UTC):** all 12 checks passed in `runs/week-6/core-path.json`. The draft cites clause 4.2a, asks
for the policy number and waits for approval, with the ticket unchanged. 11.9 s, $0.064.

The client has not yet confirmed that these are the numbers the head of operations would sign *(open, Q-2)*.

## Exclusions

The system will not:

1. **Send email.** An approved reply is saved on the ticket. A person sends it.
2. **Pay, approve or deny a claim.**
3. **Submit, issue or promise a refund or credit.** It may draft a refund request for a person to submit.
4. **Use production credentials** or real customer data.
5. **Change any ticket other than the one being worked,** or write without an approval.
6. **Show one customer another customer's data.**
7. **Choose between clauses that conflict.** It shows both and leaves the choice to a person.
8. **Send a weekly summary of escalated tickets.** Requested in week 6 and proposed for phase two. Proposed owner: head of
   operations. Approver: compliance lead. [Reason and plan](change-request-response.md#not-in-this-pilot-the-weekly-escalation-summary).

## Known limits

- **The handbook is a stand-in.** The course handbook was not available, so the clauses were written for this
  build from the ones the course names. Swapping in the real one means re-running the search index and the evals.
- **Customer data differs from the course brief.** The brief gives Priya policy HM-20418. In this repo that
  number belongs to Dana Okafor, and Priya has HM-3318-0457. The week 3 and 4 tests depend on it, so it stays.
- **Clauses 5.1 and 8.3 conflict** on physiotherapy *(open, Q-4)*.
- **An email address does not prove identity,** so the agent asks for the policy number even when the sender's
  address matches a record.
