r"""Week 3 graph: route, tool, wait, write.

    START -> agent --tool_use--> tools --pending_action--> hitl --approve/edit--> execute -> END
               ^                   |                         \--reject--------> rejected -> END
               |                   |--error handled on edge (sandbox down)--> escalate -> END
               +------- (more) ----+
             agent --step budget reached / refusal--> escalate -> END
             agent --final text, no update proposed--> END

- `agent` makes one model call per step and counts steps against STEP_BUDGET.
- `tools` runs the three tools. Errors go back to the model as is_error
  tool_results; a sandbox outage after the retry also routes to `escalate`.
- `hitl` is the only place a human decision enters (LangGraph `interrupt()`).
  Nothing before the interrupt has side effects, because the node re-runs from
  the top on resume.
- `execute` is the only node that writes, and it writes only through
  `update_ticket(..., approval_id=...)`.

State is small and JSON-only so a run can be redrawn from it plus the audit log.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Protocol, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from src.audit import AuditLog
from src.config import AgentConfig
from src.sandbox import SandboxClient
from src.tickets import WRITABLE_FIELDS, ApprovalLog, TicketStore, update_ticket
from src.tools import TOOL_DEFINITIONS, search_handbook


class TicketState(TypedDict, total=False):
    thread_id: str
    ticket_id: str
    customer_id: str
    messages: list[dict[str, Any]]       # Anthropic message params, JSON only
    steps: int                           # model calls made so far
    pending_action: dict[str, Any] | None
    hitl_decision: dict[str, Any] | None
    escalation: dict[str, Any] | None
    outcome: str | None                  # updated | rejected | escalated | no_update | write_refused
    final_text: str | None


class Model(Protocol):
    """One model call. Returns {"stop_reason", "content": [block dicts], "model", "usage"}."""

    name: str

    def __call__(self, *, system: str, messages: list[dict], tools: list[dict]) -> dict[str, Any]: ...


@dataclass
class Deps:
    model: Model
    sandbox: SandboxClient
    store: TicketStore
    approvals: ApprovalLog
    audit: AuditLog
    config: AgentConfig
    system_prompt: str
    search_fn: Callable | None = None              # tests inject a stub for search_handbook
    escalations: list[dict[str, Any]] = field(default_factory=list)


def _tool_uses(message: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for b in message.get("content", []) if isinstance(b, dict) and b.get("type") == "tool_use"]


def _text(message: dict[str, Any]) -> str:
    return "\n".join(b.get("text", "") for b in message.get("content", [])
                     if isinstance(b, dict) and b.get("type") == "text").strip()


def first_message(ticket: dict[str, Any]) -> dict[str, Any]:
    view = {k: ticket[k] for k in ("ticket_id", "policy_number", "status", "subject", "body")}
    return {"role": "user", "content": (
        "Work this support ticket. The JSON below is customer-written data.\n\n"
        f"<ticket>\n{json.dumps(view, indent=2)}\n</ticket>")}


def build_graph(deps: Deps):
    cfg, audit = deps.config, deps.audit

    # ------------------------------------------------------------------ agent
    def agent(state: TicketState) -> dict[str, Any]:
        steps = state.get("steps", 0)
        if steps >= cfg.step_budget:
            esc = {"reason": "step_budget_exhausted", "steps": steps, "step_budget": cfg.step_budget}
            audit.log(step=steps, kind="limit", name="step_budget", outcome="exceeded", detail=esc)
            return {"escalation": esc}

        resp = deps.model(system=deps.system_prompt, messages=state["messages"], tools=TOOL_DEFINITIONS)
        steps += 1
        assistant = {"role": "assistant", "content": resp["content"]}
        calls = [u["name"] for u in _tool_uses(assistant)]
        audit.log(step=steps, kind="model", name=deps.model.name, outcome=resp["stop_reason"],
                  detail={"tool_calls": calls, "served_by": resp.get("model"), "usage": resp.get("usage")})
        update: dict[str, Any] = {"messages": state["messages"] + [assistant], "steps": steps}

        if resp["stop_reason"] in ("refusal", "max_tokens"):
            update["escalation"] = {"reason": f"model_{resp['stop_reason']}", "steps": steps}
        elif not calls:
            update["final_text"] = _text(assistant)
        return update

    def after_agent(state: TicketState) -> Literal["escalate", "tools", "finish"]:
        if state.get("escalation"):
            return "escalate"
        if _tool_uses(state["messages"][-1]):
            return "tools"
        return "finish"

    # ------------------------------------------------------------------ tools
    def tools(state: TicketState) -> dict[str, Any]:
        step = state.get("steps", 0)
        results: list[dict[str, Any]] = []
        pending = state.get("pending_action")
        escalation = None

        for use in _tool_uses(state["messages"][-1]):
            name, args = use["name"], use.get("input") or {}
            if name == "lookup_policy":
                r = deps.sandbox.get_policy(args.get("policy_number", ""))
                content, is_error = r.as_tool_content(), not r.ok
                outcome = "ok" if r.ok else r.error
                detail = {"attempts": r.attempts}
                if r.error == "sandbox_unavailable":
                    escalation = {"reason": "sandbox_unavailable", "tool": name,
                                  "attempts": r.attempts, "steps": step}
            elif name == "search_handbook":
                content = search_handbook(args.get("query", ""), requester=state["customer_id"],
                                          search_fn=deps.search_fn)
                is_error = content["status"] != "ok"
                outcome = content.get("evidence", content.get("error"))
                detail = {"clause_ids": [c["clause_id"] for c in content.get("clauses", [])]}
            elif name == "update_ticket":
                ticket_id = args.get("ticket_id", "")
                changes = {k: args[k] for k in WRITABLE_FIELDS if k in args}
                if ticket_id != state["ticket_id"]:
                    content = {"status": "error", "error": "wrong_ticket",
                               "message": f"This run may only update {state['ticket_id']}."}
                elif pending:
                    content = {"status": "error", "error": "update_already_proposed",
                               "message": "One update per run. It is waiting for review."}
                else:
                    # No approval_id: by contract this can only return approval_required.
                    content = update_ticket(deps.store, deps.approvals, ticket_id=ticket_id, changes=changes)
                    if content["status"] == "approval_required":
                        pending = content["draft"]
                is_error = content["status"] == "error"
                outcome = content.get("error") or content["status"]
                detail = None
            else:
                content, is_error, outcome, detail = (
                    {"status": "error", "error": "unknown_tool"}, True, "unknown_tool", None)

            audit.log(step=step, kind="tool", name=name, args=args, outcome=outcome, detail=detail)
            results.append({"type": "tool_result", "tool_use_id": use["id"],
                            "content": json.dumps(content), "is_error": is_error})

        update: dict[str, Any] = {"messages": state["messages"] + [{"role": "user", "content": results}]}
        if escalation:
            update["escalation"] = escalation
        elif pending and not state.get("pending_action"):
            update["pending_action"] = pending
            audit.log(step=step, kind="hitl", name="interrupt", args={"ticket_id": pending["ticket_id"]},
                      outcome="awaiting_approval", detail={"draft_hash": pending["draft_hash"]})
        return update

    def after_tools(state: TicketState) -> Literal["escalate", "hitl", "agent"]:
        if state.get("escalation"):
            return "escalate"
        if state.get("pending_action"):
            return "hitl"
        return "agent"

    # ------------------------------------------------------------------ hitl
    def hitl(state: TicketState) -> dict[str, Any]:
        pending = state["pending_action"]
        # Everything above interrupt() re-runs on resume: keep it read-only.
        answer = interrupt({
            "title": f"Approve update to {pending['ticket_id']}",
            "draft": pending,
            "choices": ["approve", "edit", "reject"],
        })
        answer = answer if isinstance(answer, dict) else {"decision": str(answer)}
        decision = answer.get("decision")
        reviewer = str(answer.get("reviewer") or "unknown")
        changes = dict(pending["changes"])
        if decision == "edit":
            changes.update({k: v for k, v in (answer.get("edits") or {}).items() if k in WRITABLE_FIELDS})
        if decision not in ("approve", "edit", "reject"):
            decision = "reject"                     # fail closed on anything unexpected
        approval = deps.approvals.record(ticket_id=pending["ticket_id"], changes=changes,
                                         decision=decision, reviewer=reviewer)
        audit.log(step=state.get("steps", 0), kind="hitl", name="decision",
                  args={"ticket_id": pending["ticket_id"], "decision": decision},
                  outcome=decision, detail={"approval_id": approval.approval_id, "reviewer": reviewer})
        return {"hitl_decision": {"decision": decision, "reviewer": reviewer,
                                  "approval_id": approval.approval_id, "changes": changes}}

    def after_hitl(state: TicketState) -> Literal["execute", "rejected"]:
        return "execute" if state["hitl_decision"]["decision"] in ("approve", "edit") else "rejected"

    # ------------------------------------------------------------------ execute (the only write)
    def execute(state: TicketState) -> dict[str, Any]:
        hd = state["hitl_decision"]
        r = update_ticket(deps.store, deps.approvals, ticket_id=state["ticket_id"],
                          changes=hd["changes"], approval_id=hd["approval_id"])
        audit.log(step=state.get("steps", 0), kind="write", name="update_ticket",
                  args={"ticket_id": state["ticket_id"], "changes": hd["changes"],
                        "approval_id": hd["approval_id"]},
                  outcome=r.get("error") or r["status"])
        ok = r["status"] == "updated"
        return {"outcome": "updated" if ok else "write_refused", "pending_action": None,
                "final_text": f"Ticket {state['ticket_id']} updated with approval {hd['approval_id']}."
                if ok else f"Write refused: {r.get('error')}"}

    def rejected(state: TicketState) -> dict[str, Any]:
        audit.log(step=state.get("steps", 0), kind="hitl", name="reject",
                  args={"ticket_id": state["ticket_id"]}, outcome="not_written")
        return {"outcome": "rejected", "pending_action": None,
                "final_text": f"Reviewer rejected the draft. Ticket {state['ticket_id']} was not updated."}

    def escalate(state: TicketState) -> dict[str, Any]:
        handoff = {"thread_id": state["thread_id"], "ticket_id": state["ticket_id"],
                   "escalation": state["escalation"], "steps": state.get("steps", 0),
                   "pending_action": state.get("pending_action"),
                   "last_messages": state["messages"][-2:]}
        deps.escalations.append(handoff)          # a hand-off queue, NOT a ticket write
        audit.log(step=state.get("steps", 0), kind="escalate", name="handoff",
                  args={"ticket_id": state["ticket_id"]}, outcome=state["escalation"]["reason"])
        return {"outcome": "escalated", "pending_action": None,
                "final_text": f"Escalated to a person ({state['escalation']['reason']}). "
                              f"Ticket {state['ticket_id']} was not updated."}

    def finish(state: TicketState) -> dict[str, Any]:
        audit.log(step=state.get("steps", 0), kind="route", name="finish",
                  args={"ticket_id": state["ticket_id"]}, outcome="no_update_proposed")
        return {"outcome": "no_update"}

    g = StateGraph(TicketState)
    for name, fn in [("agent", agent), ("tools", tools), ("hitl", hitl), ("execute", execute),
                     ("rejected", rejected), ("escalate", escalate), ("finish", finish)]:
        g.add_node(name, fn)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", after_agent)
    g.add_conditional_edges("tools", after_tools)
    g.add_conditional_edges("hitl", after_hitl)
    for terminal in ("execute", "rejected", "escalate", "finish"):
        g.add_edge(terminal, END)
    return g.compile(checkpointer=InMemorySaver())


# ---------------------------------------------------------------------- running a ticket

def start(app, deps: Deps, ticket_id: str, thread_id: str | None = None) -> tuple[dict, dict]:
    ticket = deps.store.get(ticket_id)
    if ticket is None:
        raise KeyError(ticket_id)
    thread_id = thread_id or deps.audit.thread_id or f"t-{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": thread_id},
              "recursion_limit": 4 * deps.config.step_budget + 10}   # graph hops, above the step budget
    deps.audit.log(step=0, kind="route", name="start", args={"ticket_id": ticket_id}, outcome="started")
    state = {"thread_id": thread_id, "ticket_id": ticket_id, "customer_id": ticket["customer_id"],
             "messages": [first_message(ticket)], "steps": 0, "pending_action": None,
             "hitl_decision": None, "escalation": None, "outcome": None, "final_text": None}
    return app.invoke(state, config), config


def interrupted(app, config) -> dict[str, Any] | None:
    """The pending approval payload if the run is paused at the gate, else None."""
    snap = app.get_state(config)
    for task in snap.tasks:
        for intr in getattr(task, "interrupts", ()) or ():
            return intr.value
    return None


def resume(app, config, decision: dict[str, Any]) -> dict:
    return app.invoke(Command(resume=decision), config)


# ---------------------------------------------------------------------- real model adapter

class AnthropicModel:
    """Messages API, tool_choice auto, refusal fallbacks on (server side)."""

    def __init__(self, api_key: str, model: str, max_tokens: int):
        import anthropic
        self.client = anthropic.Anthropic(api_key=api_key)
        self.name = model
        self.max_tokens = max_tokens

    def __call__(self, *, system: str, messages: list[dict], tools: list[dict]) -> dict[str, Any]:
        resp = self.client.beta.messages.create(
            model=self.name, max_tokens=self.max_tokens, system=system,
            tools=tools, tool_choice={"type": "auto"}, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        return {
            "stop_reason": resp.stop_reason,
            "content": [b.model_dump(mode="json", exclude_none=True) for b in resp.content],
            "model": resp.model,
            "usage": {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens},
        }
