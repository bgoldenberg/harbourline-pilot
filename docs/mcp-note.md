# MCP note: what a server would expose later

Today the policy system is a local stand-in (`src/sandbox.py`) behind an
HTTP-shaped transport. In production it would be Harbourline's policy API. An
MCP server is a good fit for the **read** side, which other Harbourline AI tools
(intake triage, an agent-assist sidebar) would also want. The graph wouldn't
change; only the bodies of `lookup_policy` and `search_handbook` would.

## Expose through MCP

| MCP item | Kind | Notes |
|---|---|---|
| `get_policy(policy_number)` | tool, read-only (`readOnlyHint`) | Scoped by the caller's credential, exactly as now: 403 for someone else's record |
| `search_handbook(query)` | tool, read-only | Public handbook only; returns clause ids and text |
| `handbook://clause/{id}` | resource | Lets a client cite and open a clause directly |
| `get_ticket(ticket_id)` | tool, read-only | Read the ticket being worked |

## Keep as a private API (not on the MCP server)

- **`update_ticket` and every other write.** The write must stay behind this
  application's approval gate and approval log. Putting it on a shared MCP server
  would let any connected client call it without our gate. If it ever moves,
  it'd be with `destructiveHint` set and the server itself checking the
  `approval_id`, not the client.
- **Approval issuance** (minting `approval_id`s). This is a human UI action, never a tool.
- **Credential issuance and scoping.** Done by Harbourline IAM. The MCP server
  receives a per-customer or per-agent credential and never a broad one.
- **Claim notes and claims decisions.** Not exposed at all in this pilot.

## A2A: exposing the agent itself

MCP connects an agent to services. A2A (Agent-to-Agent) connects agents to
each other. If another Harbourline team's agent (e.g. a member-portal
assistant) needs a drafted ticket reply, this agent could be exposed over A2A
as "draft a reply for ticket X". The other agent would consume it like a
subagent, without a custom integration. It would get back the draft and
`approval_required`, never a write. The approval gate, the scoped credential
and the audit log stay inside this application, whoever calls it.
