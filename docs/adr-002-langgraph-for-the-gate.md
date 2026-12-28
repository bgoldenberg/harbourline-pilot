# ADR 2: LangGraph for the week 3 agent and its approval gate

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

Week 3 adds an agent that works a support ticket and may change it, but only
after a person approves. The thing under test is the boundary around the write:
the run must pause before `update_ticket`, survive the wait, and resume with
the reviewer's decision. It must also escalate on a sandbox outage or an
exhausted step budget without writing anything.

Harbourline's constraints, which the choice should follow rather than our
preference:

- **Model choice stays open.** The week 1 intake is tied to `claude-opus-5` by
  forced tool choice. The client shouldn't be locked further into one vendor's
  agent runtime.
- **The policy system will change.** Today it's a local stand-in, later an HTTP
  API or an MCP server. The gate must not depend on how tools are implemented.
- **Small team, Python stack.** The pilot already runs on Python and FastAPI
  (`demo/`), so no new language or hosted platform.
- **Auditable.** A reviewer or auditor must be able to redraw any run.

## Decision

Build the agent as a LangGraph `StateGraph` (`src/agent.py`):
agent → tools → hitl → execute / rejected, with conditional edges to escalate.
The `hitl` node pauses with `interrupt()` and resumes with
`Command(resume=decision)`. `execute` is the only node that writes. Model calls
go through a small `Model` protocol, so the Anthropic SDK is used directly
inside the agent node and swapping vendors touches one adapter.

## Options considered

| Option | Why not |
| --- | --- |
| Extend week 1's hand-rolled loop | Works, but pause/resume, checkpointing and edges would all be ours to build and test. The gate would be custom code rather than a known pattern a reviewer recognises |
| Claude Agent SDK / vendor agent SDK (model-dependent) | Its built-in permission prompts are a natural gate, but it ties the runtime to one vendor, which the client constraint rules out for now |
| Google ADK / LangChain Deep Agents (model-agnostic, simpler) | Faster to start. The approval pause and the explicit "only this node writes" structure are less visible in the code, and those are what's being graded |
| Hosted platform agents (Azure, OpenAI) or n8n | New platform and billing for the client; the write gate would live in someone else's UI |
| **LangGraph** | **Chosen: model-agnostic, Python, `interrupt()` + checkpointer give the pause/resume natively, and the graph makes the write boundary visible as an edge** |

## Consequences

**Good:** the gate is a node and an edge, so you can point at it. Every
route is a named node that shows up in the audit log. Tests drive the same graph
with a fake model. Tool bodies can move to HTTP or MCP without touching the graph.

**Bad:** one more dependency (`langgraph`) and its concepts (state, reducers,
checkpointers, interrupt re-execution: code before `interrupt()` re-runs on
resume and must stay side-effect free). `InMemorySaver` loses paused runs on
restart.

**Revisit when:** paused runs must survive a restart or wait for hours (move to
`SqliteSaver` / `PostgresSaver`); a second domain with its own tools arrives
(add a routed specialist node, not a new framework); or the client
standardises on one vendor's agent platform.
