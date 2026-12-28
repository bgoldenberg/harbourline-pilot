# Audit log format (week 3)

Every route, model call, tool call, human decision, write and escalation is
logged as one JSON object. `src/audit.py` writes them. They appear in each
trace's `audit` list and are appended to `runs/week-3/audit.jsonl`.

## Fields

| Field | Type | Meaning |
|---|---|---|
| `ts` | ISO-8601 UTC, ms | When the event happened |
| `thread_id` | string | The run (LangGraph thread). One ticket, one thread |
| `step` | int | Model calls made so far (the step budget counter) |
| `kind` | enum | `route` · `model` · `tool` · `hitl` · `write` · `escalate` · `limit` |
| `name` | string | Tool or node name: `lookup_policy`, `search_handbook`, `update_ticket`, `interrupt`, `decision`, `reject`, `handoff`, `step_budget`, `start`, `finish`, or the model id |
| `args` | object | Arguments, **redacted** (below) |
| `outcome` | string | `ok`, a named error (`unknown_policy`, `access_denied`, `sandbox_unavailable`, `approval_not_found`, …), `approval_required`, `awaiting_approval`, `approve` / `edit` / `reject`, `updated`, `not_written`, `exceeded` |
| `detail` | object, optional | Extra context, also redacted: sandbox `attempts`, retrieved `clause_ids`, `approval_id`, `draft_hash`, model `usage` |

## Redaction rules

Applied to every value in `args` and `detail` before it's stored:

| Data | Stored as | Example |
|---|---|---|
| Policy number | `HM-***` + last 2 digits | `HM-20418` → `HM-***18` |
| Email | first character + domain | `dana.okafor@example.com` → `d***@example.com` |
| Names (`name`) | length only | `<name:11 chars>` |
| Free text (`reply`, `internal_note`, `body`, `query`, `notes`, `text`) | length + 10-char SHA-256 | `<text:888 chars sha:1770a09bdd>` |
| Ticket ids, approval ids, clause ids, draft hashes, statuses | as is | needed to redraw the run |

The hash lets a person confirm that the approved text and the written text are
the same without the log holding the text. The text itself lives on the ticket.

## Example (happy path, abridged)

```json
{"ts": "…", "thread_id": "happy-path-…", "step": 1, "kind": "tool", "name": "lookup_policy",
 "args": {"policy_number": "HM-***18"}, "outcome": "ok",
 "detail": {"attempts": [{"attempt": 1, "status": 200}]}}
{"step": 2, "kind": "tool", "name": "update_ticket",
 "args": {"ticket_id": "T-3001", "status": "answered", "reply": "<text:888 chars sha:…>", "internal_note": "<text:… >"},
 "outcome": "approval_required"}
{"step": 2, "kind": "hitl", "name": "interrupt", "args": {"ticket_id": "T-3001"}, "outcome": "awaiting_approval"}
{"step": 2, "kind": "hitl", "name": "decision", "args": {"ticket_id": "T-3001", "decision": "approve"},
 "outcome": "approve", "detail": {"approval_id": "APR-…", "reviewer": "operator (…)"}}
{"step": 2, "kind": "write", "name": "update_ticket",
 "args": {"ticket_id": "T-3001", "changes": {…}, "approval_id": "APR-…"}, "outcome": "updated"}
```

## Reading a run back

- **Was anything written?** Look for `kind: write`. A write always comes after a
  `hitl` / `decision` line with `outcome: approve` or `edit`, carrying the same
  `approval_id`.
- **Reject path:** `decision → reject → not_written`, and no `write` line.
- **Failed tool:** `lookup_policy` with `outcome: sandbox_unavailable` and two
  `attempts`, then `escalate / handoff`, and no `write` line.
- **Step budget:** `limit / step_budget / exceeded`, then `escalate`.
