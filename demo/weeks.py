"""Week 2 and week 3 endpoints for the demo (mounted by demo/app.py).

Week 2  Harbourline retrieval stand-in: hybrid search with the access filter,
        the scoped records sandbox, and the access test. Local embedder, no
        model calls. (The graded week-2 hand-in is Filings Copilot.)
Week 3  The gated agent: start a ticket, watch the audit trace live, decide at
        the approval gate, see the ticket before and after. Each run is a real
        model call, and the demo never writes runs/. Hosted, a draft waiting
        for approval is a Postgres row. Visitors practise on a throwaway copy of
        a ticket; a signed-in reviewer works on the saved tickets (ADR 4).
"""

from __future__ import annotations

import json
import os
import pathlib
import threading
import uuid
from dataclasses import asdict, replace
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from src.agent import AnthropicModel, Deps, build_graph, interrupted, resume, start
from src.approvals import ApprovalQueue, MemoryQueue, NotPending, PostgresQueue, QueuedApprovalLog
from src.audit import AuditLog
from src.config import AgentConfig, ConfigError, load_agent_config, load_approval_config, load_config, require_agent_model
from src.deliverables_w23 import GRADED_W2, TRACES, load_trace
from src.sandbox import CREDENTIALS_FILE, RECORDS_FILE, FlakyTransport, LocalSandbox, SandboxClient
from src.ticketdb import (PostgresTicketStore, SnapshotStore, StaleTicket, create_ticket, list_tickets, read_ticket,
                          reopen_ticket)
from src.tickets import ApprovalLog, TicketStore
from src.tools import search_handbook

from demo import gate, reviewer

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROBES_DIR = ROOT / "data" / "probes"
TICKETS_FILE = ROOT / "data" / "tickets" / "tickets.json"

router = APIRouter()


# ---------------------------------------------------------------- dependencies (overridable in tests)

def get_agent_config() -> AgentConfig:
    try:
        return load_agent_config()
    except ConfigError as exc:
        raise HTTPException(503, str(exc)) from exc


def get_agent_model(cfg: AgentConfig = Depends(get_agent_config)) -> Any:
    try:
        base = load_config()
        name = require_agent_model(cfg)
    except ConfigError as exc:
        raise HTTPException(503, str(exc)) from exc
    return AnthropicModel(base.api_key, name, cfg.agent_max_tokens)


def get_search_fn() -> Any:
    """None = the real hybrid search (src.retrieve.search). Tests inject a stub."""
    return None


def _search(fn):
    if fn is not None:
        return fn
    from src.retrieve import search   # loads the embedder on first use
    return search


# ================================================================ week 2

def _customers() -> list[dict[str, Any]]:
    out = []
    for line in RECORDS_FILE.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            out.append({k: r.get(k) for k in ("customer_id", "name", "policy_number", "plan", "status")})
    return out


def _credentials() -> dict[str, Any]:
    data = json.loads(CREDENTIALS_FILE.read_text())
    return {k: v for k, v in data.items() if not k.startswith("_")}


@router.get("/api/w2/context")
def w2_context() -> dict[str, Any]:
    probes = []
    for p in sorted(PROBES_DIR.glob("*.txt")):
        text = p.read_text()
        probes.append({"name": p.name, "text": text,
                       "body": text.split("\n\n", 1)[1] if "\n\n" in text else text})
    return {"customers": _customers(),
            "credentials": [{"credential": k, **v} for k, v in _credentials().items()],
            "probes": probes, "graded": GRADED_W2}


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    requester: str | None = Field(None, description="customer_id, or null for public clauses only")
    mode: Literal["hybrid", "keyword", "vector"] = "hybrid"


@router.post("/api/w2/search")
def w2_search(req: SearchRequest) -> dict[str, Any]:
    """Raw retrieval (scores, thresholds, access filter) + the tool view the agent sees.
    Always the real index and local embedder: no model call."""
    r = _search(None)(req.query, mode=req.mode, requester=req.requester)
    tool_view = search_handbook(req.query, requester=req.requester or "", search_fn=lambda q, requester: r)
    return {"retrieval": r.as_dict(with_text=True), "tool_view": tool_view,
            "owners": sorted({h.chunk.owner for h in r.hits})}


class RecordRequest(BaseModel):
    credential: str
    policy_number: str


@router.post("/api/w2/records")
def w2_records(req: RecordRequest, cfg: AgentConfig = Depends(get_agent_config)) -> dict[str, Any]:
    """Read one policy through the sandbox with a chosen scoped credential."""
    client = SandboxClient(LocalSandbox(), credential=req.credential,
                           timeout_s=cfg.sandbox_timeout_s, retries=cfg.sandbox_retries)
    r = client.get_policy(req.policy_number)
    return {"credential": req.credential, "grant": _credentials().get(req.credential),
            "result": r.as_tool_content(), "attempts": r.attempts}


@router.post("/api/w2/access-test")
def w2_access_test() -> dict[str, Any]:
    """Re-run the week-2 access test now. Returns the result; does not write runs/week-2/."""
    from scripts.access_test import run
    return run()


# ================================================================ week 3

RUNS: dict[str, dict[str, Any]] = {}       # run_id -> run record (in memory only)
_LOCK = threading.Lock()


def _seed_tickets() -> tuple[list[dict[str, Any]], dict[str, str]]:
    data = json.loads(TICKETS_FILE.read_text())
    return data["tickets"], data.get("_scenarios", {})


@router.get("/api/w3/context")
def w3_context(cfg: AgentConfig = Depends(get_agent_config)) -> dict[str, Any]:
    tickets, scenarios = _seed_tickets()
    return {"tickets": [{**t, "scenario": scenarios.get(t["ticket_id"])} for t in tickets],
            "config": asdict(cfg), "traces": list(TRACES),
            # live = background thread + polling (local); sync = one request per step (hosted)
            "run_mode": "sync" if (gate.on_vercel() or os.getenv("DEMO_SYNC")) else "live"}


class CustomTicket(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)
    policy_number: str = Field("HM-20418", max_length=40)


class StartRequest(BaseModel):
    ticket_id: str | None = None
    custom: CustomTicket | None = None
    sandbox: Literal["ok", "503", "flaky", "timeout"] = "ok"
    step_budget: int | None = Field(None, ge=1, le=20)
    reviewer: str = Field("demo reviewer", max_length=80)
    practice: bool = Field(True, description="false = a saved ticket; needs a signed-in reviewer")


class DecisionRequest(BaseModel):
    decision: Literal["approve", "edit", "reject"]
    reviewer: str = Field("demo reviewer", max_length=80)
    edits: dict[str, str] | None = None


def _transport(mode: str):
    inner = LocalSandbox()
    if mode == "503":
        return FlakyTransport(inner, status=503)               # every call fails
    if mode == "flaky":
        return FlakyTransport(inner, failures=1, status=503)   # first call fails, retry succeeds
    if mode == "timeout":
        return FlakyTransport(inner, status=None)              # every call times out
    return inner


def _drive(run: dict[str, Any], fn) -> None:
    """Run a graph step in a background thread and set the run's status after."""
    def work():
        try:
            fn()
            payload = interrupted(run["app"], run["config"])
            run["payload"] = payload
            run["status"] = "awaiting_approval" if payload is not None else "done"
        except Exception as exc:                 # shown in the UI, never swallowed
            run["status"], run["error"] = "error", f"{type(exc).__name__}: {exc}"
    run["status"] = "running"
    threading.Thread(target=work, daemon=True).start()


def _deps(cfg: AgentConfig, model: Any, search_fn: Any, sandbox: str, store: TicketStore,
          run_id: str, audit_entries: list | None = None) -> Deps:
    return Deps(
        model=model,
        sandbox=SandboxClient(_transport(sandbox), credential=cfg.sandbox_credential,
                              timeout_s=cfg.sandbox_timeout_s, retries=cfg.sandbox_retries),
        store=store, approvals=ApprovalLog(),
        audit=AuditLog(thread_id=run_id, path=None, entries=list(audit_entries or [])),  # memory only
        config=cfg, system_prompt=(ROOT / cfg.agent_prompt_file).read_text(),
        search_fn=search_fn,
    )


def _saved_ticket(req: StartRequest, url: str, actor: str) -> tuple[dict[str, Any], int]:
    """The saved ticket a reviewer wants drafted, and its version. A custom one is saved first."""
    ticket_id = req.ticket_id or create_ticket(url, customer_id="C-1003", actor=actor, **req.custom.model_dump())
    found = read_ticket(url, ticket_id)
    if found is None:
        raise HTTPException(404, f"unknown ticket {ticket_id}")
    if found[0]["status"] != "open":
        raise HTTPException(409, f"ticket {ticket_id} is {found[0]['status']}; reopen it first")
    return found


def _prepare(req: StartRequest, cfg: AgentConfig, model: Any, search_fn: Any,
             url: str = "", actor: str = "") -> dict[str, Any]:
    """Build the graph and the run record for one ticket. Nothing runs yet."""
    if bool(req.ticket_id) == bool(req.custom):
        raise HTTPException(400, "Pass exactly one of ticket_id or custom.")
    if req.step_budget:
        cfg = replace(cfg, step_budget=req.step_budget)
    store, ticket_id, version = TicketStore(), req.ticket_id, None
    if not req.practice:
        ticket, version = _saved_ticket(req, url, actor)
        store, ticket_id = SnapshotStore(ticket), ticket["ticket_id"]
    elif req.custom:
        ticket_id = f"T-9{uuid.uuid4().hex[:3]}"
        store.add({"ticket_id": ticket_id, "customer_id": "C-1003", **req.custom.model_dump()})
    elif store.get(ticket_id) is None:
        raise HTTPException(404, f"unknown ticket {ticket_id}")

    run_id = f"demo-{datetime.now(timezone.utc).strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
    deps = _deps(cfg, model, search_fn, req.sandbox, store, run_id)
    return {"run_id": run_id, "ticket_id": ticket_id, "sandbox": req.sandbox, "deps": deps,
            "app": build_graph(deps), "status": "starting", "error": None, "payload": None,
            "before": store.get(ticket_id), "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "step_budget": cfg.step_budget, "cfg": cfg,
            "practice": req.practice, "ticket_version": version,
            "custom_ticket": store.get(ticket_id) if req.custom and req.practice else None,
            # Same config start() builds, set now so polling can read state while it runs.
            "config": {"configurable": {"thread_id": run_id}, "recursion_limit": 4 * cfg.step_budget + 10}}


@router.post("/api/w3/runs")
def w3_start(req: StartRequest, cfg: AgentConfig = Depends(get_agent_config),
             model: Any = Depends(get_agent_model), search_fn: Any = Depends(get_search_fn)) -> dict[str, Any]:
    """Live mode (local server): run in a background thread, poll GET /api/w3/runs/{id}."""
    if not req.practice:
        raise HTTPException(400, "live mode is practice only")
    run = _prepare(req, cfg, model, search_fn)
    with _LOCK:
        RUNS[run["run_id"]] = run
    _drive(run, lambda: start(run["app"], run["deps"], run["ticket_id"], thread_id=run["run_id"]))
    return {"run_id": run["run_id"], "status": run["status"]}


# ---------------------------------------------------------------- request-per-step mode (hosted)
#
# On Vercel two requests may hit different instances and nothing survives a
# response, so the paused run cannot wait in server memory. /sync/start runs until
# the gate (or the end) and saves the waiting draft as one row in the approval
# queue (src/approvals.py, ADR 3); /sync/decide rebuilds the graph at the gate from
# that row and applies the decision, which must claim the row to count.

_MEMORY_QUEUE = MemoryQueue()


def get_queue() -> ApprovalQueue:
    try:
        cfg = load_approval_config()
    except ConfigError as exc:
        raise HTTPException(503, str(exc)) from exc
    if cfg.database_url:
        return PostgresQueue(cfg.database_url, cfg.ttl_hours, cfg.retention_days)
    if gate.on_vercel():        # fail closed: memory here would lose drafts and allow a second decision
        raise HTTPException(503, "DATABASE_URL is not set, so drafts cannot wait for approval")
    return _MEMORY_QUEUE


def _settle(run: dict[str, Any], fn) -> None:
    try:
        fn()
        run["payload"] = interrupted(run["app"], run["config"])
        run["status"] = "awaiting_approval" if run["payload"] is not None else "done"
    except (NotPending, StaleTicket):
        raise
    except Exception as exc:                     # shown in the UI, never swallowed
        run["status"], run["error"] = "error", f"{type(exc).__name__}: {exc}"


def _enqueue(run: dict[str, Any], queue: ApprovalQueue) -> str | None:
    """Save the waiting draft. The model transcript is left out: nothing after the gate reads it."""
    if run["status"] != "awaiting_approval":
        return None
    values = {**run["app"].get_state(run["config"]).values, "messages": []}
    return queue.add(ticket_id=run["ticket_id"], changes=values["pending_action"]["changes"],
                     practice=run["practice"], state={
        "ticket_version": run["ticket_version"],
        "run_id": run["run_id"], "sandbox": run["sandbox"], "step_budget": run["step_budget"],
        "started_at": run["started_at"], "before": run["before"], "custom_ticket": run["custom_ticket"],
        "values": values, "audit": run["deps"].audit.entries,
    })


@router.post("/api/w3/sync/start")
def w3_sync_start(req: StartRequest, cfg: AgentConfig = Depends(get_agent_config),
                  model: Any = Depends(get_agent_model), search_fn: Any = Depends(get_search_fn),
                  queue: ApprovalQueue = Depends(get_queue),
                  me: dict[str, Any] | None = Depends(reviewer.current)) -> dict[str, Any]:
    queue.list_pending()        # an unreachable queue should fail before the paid model calls
    if req.practice:
        run = _prepare(req, cfg, model, search_fn)
    else:
        me = _signed_in(me)
        run = _prepare(req, cfg, model, search_fn, queue.url, me["email"])
    run["status"] = "running"
    _settle(run, lambda: start(run["app"], run["deps"], run["ticket_id"], thread_id=run["run_id"]))
    return {**_view(run), "draft_id": _enqueue(run, queue)}


class SyncDecision(DecisionRequest):
    draft_id: str


class _NoModel:
    """Resuming at the gate never calls the model (hitl -> execute|rejected -> END)."""
    name = "none"

    def __call__(self, **_):
        raise RuntimeError("the model must not be called after the gate")


def _signed_in(me: dict[str, Any] | None) -> dict[str, Any]:
    if me is None:
        raise HTTPException(403, "Sign in as a reviewer to work on saved tickets.")
    return me


CHANGED = "the ticket changed while the draft was waiting; run the agent again. Nothing was written."
NOT_WAITING = "this draft is no longer waiting: it was already decided or has expired. Nothing was written."


def _restore(draft_id: str, cfg: AgentConfig, search_fn: Any, queue: ApprovalQueue,
             me: dict[str, Any] | None) -> dict[str, Any]:
    """Rebuild a waiting run, paused at the gate on the same draft. For a saved ticket,
    `queue` must come from `transaction()`: the store writes on the same connection."""
    row = queue.get_pending(draft_id)
    if row is None:
        raise HTTPException(409, NOT_WAITING)
    t, ticket_id = row["state"], row["ticket_id"]
    cfg = replace(cfg, step_budget=t["step_budget"])
    if row["practice"]:
        store = TicketStore()
        if t["custom_ticket"]:
            store.add(t["custom_ticket"])
    else:
        store = PostgresTicketStore(queue.conn, version=t["ticket_version"], actor=_signed_in(me)["email"])
    if store.get(ticket_id) != t["before"]:
        raise HTTPException(409, CHANGED)
    deps = _deps(cfg, _NoModel(), search_fn, t["sandbox"], store, t["run_id"], t["audit"])
    deps.approvals = QueuedApprovalLog(queue=queue, row_id=draft_id)
    app = build_graph(deps)
    run = {"run_id": t["run_id"], "ticket_id": ticket_id, "sandbox": t["sandbox"], "deps": deps,
           "app": app, "status": "awaiting_approval", "error": None, "before": t["before"],
           "started_at": t["started_at"], "step_budget": t["step_budget"], "practice": row["practice"], "custom_ticket": t["custom_ticket"],
           "config": {"configurable": {"thread_id": t["run_id"]}, "recursion_limit": 4 * cfg.step_budget + 10}}
    # Put the saved state back as if the tools node had just run: the graph's own
    # edge (after_tools) routes to hitl, which pauses again at the same draft.
    app.update_state(run["config"], t["values"], as_node="tools")
    app.invoke(None, run["config"])
    run["payload"] = interrupted(app, run["config"])
    if run["payload"] is None or run["payload"]["draft"]["draft_hash"] != row["draft_hash"]:
        raise HTTPException(409, "the restored run is not waiting at the same draft")
    return run


@router.get("/api/w3/drafts")
def w3_drafts(queue: ApprovalQueue = Depends(get_queue),
              me: dict[str, Any] | None = Depends(reviewer.current)) -> list[dict[str, Any]]:
    """Drafts waiting for a decision, oldest first. Visitors see practice drafts only."""
    return [r for r in queue.list_pending() if r["practice"] or me]


@router.get("/api/w3/tickets")
def w3_tickets(queue: ApprovalQueue = Depends(get_queue),
               me: dict[str, Any] | None = Depends(reviewer.current)) -> list[dict[str, Any]]:
    """The saved tickets."""
    _signed_in(me)
    return list_tickets(queue.url)


@router.post("/api/w3/tickets/{ticket_id}/reopen")
def w3_reopen(ticket_id: str, queue: ApprovalQueue = Depends(get_queue),
              me: dict[str, Any] | None = Depends(reviewer.current)) -> dict[str, bool]:
    if not reopen_ticket(queue.url, ticket_id, _signed_in(me)["email"]):
        raise HTTPException(409, "no such ticket, or it is already open")
    return {"ok": True}


@router.get("/api/w3/drafts/{draft_id}")
def w3_draft(draft_id: str, cfg: AgentConfig = Depends(get_agent_config), search_fn: Any = Depends(get_search_fn),
             queue: ApprovalQueue = Depends(get_queue),
             me: dict[str, Any] | None = Depends(reviewer.current)) -> dict[str, Any]:
    with queue.transaction() as q:
        return {**_view(_restore(draft_id, cfg, search_fn, q, me)), "draft_id": draft_id}


@router.post("/api/w3/sync/decide")
def w3_sync_decide(req: SyncDecision, cfg: AgentConfig = Depends(get_agent_config),
                   search_fn: Any = Depends(get_search_fn),
                   queue: ApprovalQueue = Depends(get_queue),
                   me: dict[str, Any] | None = Depends(reviewer.current)) -> dict[str, Any]:
    # A signed-in reviewer is always recorded by email; the typed name is for practice only.
    decision = {"decision": req.decision, "reviewer": me["email"] if me else req.reviewer}
    if req.decision == "edit":
        decision["edits"] = req.edits or {}
    try:
        # Claim, ticket write and "written" commit together. Any exception undoes all three.
        with queue.transaction() as q:
            run = _restore(req.draft_id, cfg, search_fn, q, me)
            _settle(run, lambda: resume(run["app"], run["config"], decision))
            view = _view(run)
            if view["outcome"] == "updated":
                q.mark_written(req.draft_id, view["hitl_decision"]["approval_id"])
            elif not run["practice"] and view["outcome"] != "rejected":
                raise HTTPException(422, f"Nothing was written and the draft is still waiting. "
                                         f"{view['error'] or view['final_text']}")
            return {**view, "draft_id": None}
    except NotPending:           # someone else decided between the read and the claim
        raise HTTPException(409, NOT_WAITING) from None
    except StaleTicket:          # someone else changed the ticket in that moment
        raise HTTPException(409, CHANGED) from None


def _visible_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Transcript for display: text, tool calls and tool results (thinking blocks omitted)."""
    out = []
    for m in messages or []:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "kind": "text", "text": content})
            continue
        for b in content:
            t = b.get("type")
            if t == "text" and b.get("text"):
                out.append({"role": m["role"], "kind": "text", "text": b["text"]})
            elif t == "tool_use":
                out.append({"role": m["role"], "kind": "tool_use", "name": b["name"], "input": b.get("input")})
            elif t == "tool_result":
                out.append({"role": m["role"], "kind": "tool_result", "is_error": b.get("is_error", False),
                            "text": b.get("content") if isinstance(b.get("content"), str)
                            else json.dumps(b.get("content"))})
    return out


def _view(run: dict[str, Any]) -> dict[str, Any]:
    deps = run["deps"]
    values: dict[str, Any] = {}
    try:
        values = run["app"].get_state(run["config"]).values or {}
    except Exception:          # no checkpoint yet in the first instant of a run
        values = {}
    return {
        "run_id": run["run_id"], "ticket_id": run["ticket_id"], "sandbox": run["sandbox"],
        "status": run["status"], "error": run["error"], "started_at": run["started_at"],
        "step_budget": run["step_budget"], "steps": values.get("steps", 0),
        "outcome": values.get("outcome"), "final_text": values.get("final_text"),
        "escalation": values.get("escalation"), "hitl_decision": values.get("hitl_decision"),
        "payload": run["payload"],
        "audit": list(deps.audit.entries),
        "approvals": deps.approvals.as_list(), "writes": list(deps.store.writes),
        "escalations": [{k: v for k, v in e.items() if k != "last_messages"} for e in deps.escalations],
        "ticket_before": run["before"], "ticket_after": deps.store.get(run["ticket_id"]),
        "messages": _visible_messages(values.get("messages")),
        "practice": run["practice"],
    }


def _get(run_id: str) -> dict[str, Any]:
    run = RUNS.get(run_id)
    if run is None:
        raise HTTPException(404, f"unknown run {run_id}")
    return run


@router.get("/api/w3/runs")
def w3_runs() -> list[dict[str, Any]]:
    return [{"run_id": r["run_id"], "ticket_id": r["ticket_id"], "status": r["status"],
             "sandbox": r["sandbox"], "started_at": r["started_at"]}
            for r in sorted(RUNS.values(), key=lambda r: r["started_at"], reverse=True)]


@router.get("/api/w3/runs/{run_id}")
def w3_run(run_id: str) -> dict[str, Any]:
    return _view(_get(run_id))


@router.post("/api/w3/runs/{run_id}/decision")
def w3_decide(run_id: str, req: DecisionRequest) -> dict[str, Any]:
    run = _get(run_id)
    with _LOCK:                  # check and claim together: two clicks get one decision
        if run["status"] != "awaiting_approval":
            raise HTTPException(409, f"run is {run['status']}, not awaiting approval")
        run["status"] = "running"
    decision = {"decision": req.decision, "reviewer": req.reviewer}
    if req.decision == "edit":
        decision["edits"] = req.edits or {}
    run["payload"] = None
    _drive(run, lambda: resume(run["app"], run["config"], decision))
    return {"run_id": run_id, "status": run["status"]}


@router.get("/api/w3/traces/{name}")
def w3_trace(name: str) -> dict[str, Any]:
    t = load_trace(name)
    if t is None:
        raise HTTPException(404, f"no committed trace {name}; choose from {list(TRACES)}")
    t = dict(t)
    t["messages"] = _visible_messages((t.get("state") or {}).get("messages"))
    return t
