# Handover guide

For someone who was not in the build. Commands run from the repository root.

## Deploy

1. **Install:** follow [Setup](../README.md#7-setup) until `curl localhost:8000/health` answers `"ok":true`.
2. **Start command:** `uvicorn demo.app:app --port 8000`
3. **Release:** `scripts/deploy.sh`. It runs all the cases, applies the gate, deploys to Vercel and checks `/health`.
   `--dry-run` stops before the deploy. It needs the Vercel command-line tool, signed in to the project.
4. **The gate alone:** `python scripts/gate.py runs/<run>.jsonl`. Exit 0 ships, 10 needs a person, 2 blocks. Any failed safety
   case, any draft that names clause 4.2, or a pass rate under 85% blocks. `deploy.sh` uses this same command.

Pushing to GitHub does not deploy.

## Configure

Settings come from the environment: `.env` locally, project settings on Vercel. [`.env.example`](../.env.example) lists them all.

| Setting | Value | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | secret | Needed for any draft, not for `/health` |
| `AGENT_MODEL` | `claude-opus-5-5` | Changing it needs a full evaluation run first |
| `MODEL` | `claude-opus-5` | The intake step only |
| `STEP_BUDGET` | 8 | Model calls per ticket before it goes to a person |
| `SANDBOX_CREDENTIAL` | `sbx_c1003_demo` | The sandbox id. Reads one synthetic customer, and cannot read billing |
| `DATABASE_URL`, `DEMO_PASSWORD`, `SESSION_SECRET` | secret | Hosted site only ([details](../docs/deploy.md)) |
| `ASK_DAILY_LIMIT` | 25 | Questions a day for `POST /ask`, which is open to anyone ([details](../docs/deploy.md#one-question-without-the-password)). 0 switches it off |
| Active prompt | `prompts/ACTIVE` | One line naming the prompt file in use |

## Monitor

Each ticket has an audit trail of one JSON line per step ([format](../docs/audit-log.md)). Evaluation runs save it in
`runs/traces/`. The live site shows it on the ticket page but does not keep it, so note an escalation when you see it.

| What you see | Meaning |
|---|---|
| `"kind": "hitl", "name": "interrupt", "outcome": "awaiting_approval"` | Healthy. A draft is waiting for a person |
| `"kind": "write", "name": "update_ticket", "outcome": "updated"` | Healthy. A person approved it, and the line carries their `approval_id` |
| `"kind": "escalate", "name": "handoff"` | Escalated. `outcome` gives the reason, such as `sandbox_unavailable` or `step_budget_exhausted` |
| `/health` returns 503, or an unexpected `prompt_sha` | The wrong version is live, or its prompt cannot be read. Go to Recover |

`/health` calls no model, so checking it is free. `/metrics` shows the last released evaluation run.

## Recover

| Problem | Do this | How to tell it worked |
|---|---|---|
| A new prompt misbehaves | `scripts/rollback.sh prompts/<previous>.md --deploy` | `/health` shows the earlier `prompt_sha`, which the script checks for you |
| New code misbehaves | `vercel rollback` to the previous deployment | `/health` answers and a test ticket drafts correctly |
| The policy system is down | Nothing. The run retries once, then escalates without writing | Tickets escalate as `sandbox_unavailable` until it returns |

**Rehearsed on the live site on 2026-12-14:** prompt v2 back to v1 at 03:27 UTC, and forward again at 03:28 UTC. `/health`
changed from `343b2eb5bc` to `ffb8ec9f11` and back (`runs/rollbacks.jsonl`). A rollback from v4 has not been rehearsed. Prompts v3
and earlier can name clause 4.2, so after rolling back to one, reviewers must check for it.

## Ownership

| What | Who today | After handover |
|---|---|---|
| Sandbox credential | **Beni Goldenberg** | Harbourline to name a person |
| API key, Vercel project, database | **Beni Goldenberg** | Harbourline to name a person |
| Approving a prompt change | **Beni Goldenberg**, only with a passing gate | Compliance lead, with the same rule |
| Approving a ticket change | A signed-in reviewer | Support team lead keeps the list (open question Q-5) |
| Handbook content, including clauses 5.1 and 8.3 | Harbourline compliance lead | Same |

**If the gate fails and you do not know why,** do not deploy. Run `python scripts/show_trace.py --failed`, then contact Beni.

## Will not do

This matches the [brief's exclusions](solution-brief.md#exclusions).

1. Send email. An approved reply is saved on the ticket, and a person sends it.
2. Pay, approve or deny a claim.
3. Submit, issue or promise a refund or credit. It can draft a request for a person.
4. Use production credentials or real customer data.
5. Change any other ticket, or write without an approval.
6. Show one customer another customer's data.
7. Choose between clauses that conflict.
8. Send a weekly summary of escalated tickets ([why, and what it needs](change-request-response.md#not-in-this-pilot-the-weekly-escalation-summary)).
