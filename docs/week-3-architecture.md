# Week 3 architecture: the gated ticket agent

Three diagrams, each answering one question:

1. [Architecture map](#1-architecture-map): what are the parts, and where are the boundaries?
2. [State machine](#2-state-machine): how does the graph route a ticket?
3. [Sequence: happy path through the gate](#3-sequence-happy-path-through-the-gate): what happens, in call order, for T-3001 (HM-20418)?

Every box maps to a real file or function; the legends give `file:line`.

---

## 1. Architecture map

```mermaid
flowchart LR
    subgraph entry["Entry points"]
        CLI["scripts/run_week3.py<br/>(graded traces)"]
        DEMO["demo/weeks.py<br/>FastAPI · local or Vercel"]
    end

    subgraph graph["src/agent.py · LangGraph"]
        G["build_graph()<br/>agent · tools · hitl · execute"]
        CK[("InMemorySaver<br/>checkpointer")]
    end

    MODEL{{"Anthropic Messages API<br/>AGENT_MODEL"}}

    subgraph tools["src/tools.py · 3 tools"]
        LP["lookup_policy"]
        SH["search_handbook"]
        UT["update_ticket<br/>(no approval_id in schema)"]
    end

    SBX["src/sandbox.py<br/>SandboxClient · scoped credential<br/>timeout + retry once"]
    RET["src/retrieve.py<br/>hybrid search + access filter"]
    TK["src/tickets.py<br/>TicketStore · ApprovalLog<br/>update_ticket()"]
    AUD["src/audit.py<br/>AuditLog (redacted)"]

    REC[("data/customers/<br/>records.jsonl · credentials.json")]
    IDX[("index/ · data/handbook/")]
    RUNS[("runs/week-3/*.json<br/>audit.jsonl")]
    CFG["src/config.py<br/>AgentConfig (env)"]

    CLI -->|1| G
    DEMO -->|1| G
    CFG -.->|step_budget, timeout, model| G
    G <-->|2| MODEL
    G --> LP & SH & UT
    LP -->|3| SBX --> REC
    SH -->|4| RET --> IDX
    UT -->|5 draft only| TK
    G -->|6 execute: write with approval_id| TK
    G -->|every step| AUD
    AUD -->|CLI only| RUNS
    G --- CK

    classDef ext fill:#fde2e1,stroke:#b3261e,color:#1b2330
    classDef store fill:#e5f4ec,stroke:#1d7a46,color:#1b2330
    classDef gate fill:#fff6dc,stroke:#8a6100,color:#1b2330
    class MODEL ext
    class REC,IDX,RUNS,CK store
    class UT,TK gate
```

| # | What happens | Where |
|---|---|---|
| 1 | **Entry point.** The CLI records the graded traces; the demo serves the same graph to a browser (live thread locally, one request per step on Vercel). | `scripts/run_week3.py:49`, `demo/weeks.py:241`, `:281` |
| 2 | **External boundary (network).** One model call per `agent` step; tool_choice auto, server-side refusal fallback. | `src/agent.py:100`, `AnthropicModel` `:295` |
| 3 | Policy lookup through a credential scoped to ONE customer. Another customer's record returns 403 `access_denied`; 503/504/timeout is retried once, then `sandbox_unavailable`. | `src/sandbox.py:129`, `:136`, `:71` |
| 4 | Handbook search with the week 2 access filter: only `owner == "policy"` or the requester's own chunks are scored. | `src/tools.py:90`, `src/retrieve.py:212` |
| 5 | Called by the model, `update_ticket` has no `approval_id`, so it can only return `approval_required`. Nothing is written. | `src/tickets.py:140` |
| 6 | **The only write.** The `execute` node calls `update_ticket` with the approval id a human decision minted; it must match the ticket and the draft hash, and is single-use. | `src/agent.py:215`, `src/tickets.py:153` |

**Marked:** red = external boundary, green = state on disk or in memory, yellow = the gate.
**Shared state:** the graph state (messages, steps, `pending_action`) lives in the checkpointer for one thread. Tickets and approvals are in-memory per run; the seed file `data/tickets/tickets.json` is never modified.

---

## 2. State machine

```mermaid
stateDiagram-v2
    direction LR
    [*] --> agent: 1 start()
    agent --> tools: 2 tool_use in reply
    agent --> finish: no tool call
    agent --> escalate: 3 step_budget hit,<br/>refusal or max_tokens
    tools --> agent: 4 results returned<br/>(errors as is_error)
    tools --> hitl: 5 update_ticket →<br/>approval_required
    tools --> escalate: 6 sandbox_unavailable
    hitl --> execute: 7 approve / edit
    hitl --> rejected: 7 reject (or anything else)
    execute --> [*]: 8 outcome updated
    rejected --> [*]: outcome rejected
    escalate --> [*]: outcome escalated<br/>(hand-off, no write)
    finish --> [*]: outcome no_update

    note right of hitl
        interrupt() pauses the run here.
        Code above it re-runs on resume,
        so it stays read-only.
    end note
```

| # | Transition | Where |
|---|---|---|
| 1 | `start()` logs `route/start` and invokes the graph at `agent`. | `src/agent.py:266`, edge `:255` |
| 2 | `after_agent`: any `tool_use` block routes to `tools`. | `src/agent.py:115` |
| 3 | **Limits.** `steps >= step_budget` (default 8, env `STEP_BUDGET`) escalates *before* calling the model; a refusal or `max_tokens` stop also escalates. | `src/agent.py:96`, `:108`; `src/config.py:87` |
| 4 | `after_tools`: no escalation and no pending draft → back to `agent`. Tool errors are returned to the model, never swallowed. | `src/agent.py:179` |
| 5 | A draft from `update_ticket` sets `pending_action` → `hitl`. | `src/agent.py:156`, `:183` |
| 6 | `sandbox_unavailable` (after the retry) → `escalate`. | `src/agent.py:136` |
| 7 | `after_hitl`: approve/edit → `execute`; reject, or any unknown decision (fails closed), → `rejected`. | `src/agent.py:187`, `:211` |
| 8 | `execute` writes once and ends; `escalate` appends a hand-off record, not a ticket write. | `src/agent.py:215`, `:234` |

---

## 3. Sequence: happy path through the gate

T-3001, Dana Okafor, policy HM-20418, as recorded in `runs/week-3/happy-path.json` (2 model steps, 1 write).

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant E as run_week3.py / demo
    participant G as Graph (agent · tools)
    participant M as Claude (AGENT_MODEL)
    participant S as SandboxClient
    participant H as search_handbook
    participant T as tickets.update_ticket
    participant A as ApprovalLog

    E->>G: start(T-3001)
    G->>M: messages + 3 tool schemas (step 1)
    M-->>G: tool_use lookup_policy + search_handbook
    G->>S: get_policy("HM-20418"), credential sbx_c1003_demo
    S-->>G: 200 · Plus plan, active
    G->>H: query, requester = C-1003
    H-->>G: evidence found · 4.2a, 4.3, 4.4, 4.1, 8.3
    G->>M: tool_results (step 2)
    M-->>G: tool_use update_ticket(status, reply, internal_note)
    G->>T: update_ticket(no approval_id)
    T-->>G: approval_required + draft_hash
    Note over G: hitl → interrupt(): run paused, 0 writes
    G-->>E: interrupt payload (draft)
    E->>R: approval card
    R-->>E: approve
    E->>G: resume(Command(resume=decision))
    G->>A: record(approve, draft_hash) → APR-xxxxxxxx
    G->>T: update_ticket(changes, approval_id)
    T-->>G: updated (approval marked used)
    G-->>E: outcome updated · ticket before → after
```

| Steps | What happens | Where |
|---|---|---|
| 1–3 | First model step; the model asks for both read tools at once. | `src/agent.py:100` |
| 4–5 | Scoped read: the credential can only see C-1003. | `src/sandbox.py:129` |
| 6–7 | Access-filtered search; clause ids go back for citation. | `src/tools.py:90` |
| 8–9 | Second model step; the model proposes the update. | `src/agent.py:100` |
| 10–11 | **Gate, layer 1.** No approval id → `approval_required`, nothing written. | `src/tickets.py:140` |
| 12–15 | **Gate, layer 2.** `interrupt()` pauses the graph until a person decides. On Vercel the waiting draft is a Postgres row between two requests (`/api/w3/sync/start` → `/sync/decide`), and a decision must claim that row (ADR 3). | `src/agent.py:190`, `src/approvals.py` |
| 16–17 | The decision is recorded; only approve/edit mints an id, bound to the draft hash. | `src/tickets.py:94` |
| 18–20 | `execute` writes with that id; reuse, mismatch or forgery is refused. | `src/agent.py:215`, `src/tickets.py:125`–`153` |

The reject path (`runs/week-3/reject-path.json`) is the same through step 15, then `rejected` and no write. The failed-tool path (`failed-tool.json`) stops after step 4: two 503s, `sandbox_unavailable`, `escalate`, no write.

---

## Limits of these diagrams

- **Verified:** every node, edge, function and line number above was read in the code at the commit this file was added; the happy-path call order matches `runs/week-3/happy-path.json` and a live demo run (lookup and search in one model step, then `update_ticket`).
- **Inferred:** the model's choice of tools per step is the model's, not the code's; another run can order them differently (for example, search first). The graph handles any order.
- **Not shown:** week 1 intake and the week 2 index build (`scripts/ingest.py`); the demo's page and deliverables views; Vercel infrastructure (see `docs/deploy.md`).
