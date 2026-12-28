"""The agent's three tools: lookup_policy, search_handbook, update_ticket.

Least privilege is the tool list itself:

- `lookup_policy` reads ONE customer's record through a credential scoped to
  that customer (src/sandbox.py). It cannot read anyone else's record.
- `search_handbook` searches the public handbook with the week 2 access filter
  (requester = this ticket's customer), so customer records never come back.
- `update_ticket` is offered to the model WITHOUT an approval_id parameter.
  Called by the model it can only ever return `approval_required`: the graph
  then stops at the human gate. The write happens later, in the graph's
  execute node, with the approval_id the human decision produced.

Every tool returns a JSON-serialisable dict. Failures are named errors in that
dict (returned to the model as an is_error tool_result), never exceptions.
"""

from __future__ import annotations

import re
from typing import Any

# The same categories as the week 1 intake (src/intake.py). A test keeps the two equal.
CATEGORIES = ("coverage", "billing", "claim", "refund", "other")

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "lookup_policy",
        "description": (
            "Look up the customer's policy in Harbourline's policy system: plan, status and "
            "claims. Use it before answering anything that depends on the customer's plan. "
            "Returns {status: ok, policy} or {status: error, error, message}. Errors: "
            "unknown_policy (ask the customer to confirm the number), access_denied (the "
            "record belongs to someone else: do not retry, do not disclose anything), "
            "sandbox_unavailable (the system is down after a retry; the run escalates)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "policy_number": {
                    "type": "string",
                    "description": "Policy number exactly as the customer wrote it. Leave it empty if they gave none.",
                },
            },
            "required": ["policy_number"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "search_handbook",
        "description": (
            "Search the Harbourline member handbook for the clauses that answer a coverage, "
            "billing or claims question. Returns up to 5 current clauses with ids, titles and "
            "text, plus any known conflicting clause pair. Cite clause ids in the reply. If "
            "nothing relevant clears the threshold, the result says so: do not answer from memory."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "A short question in plain words."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "update_ticket",
        "description": (
            "Propose the update to this support ticket: new status, the reply to send the "
            "customer, and an internal note for the support agent. A person must approve it "
            "before anything is written, so this returns approval_required and the run pauses. "
            "Call it once, when the reply is final. Statuses: answered, waiting_on_customer. "
            "It changes the ticket text only. It does not submit, issue or approve a refund, a "
            "payment or a claim, and no other tool does."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string", "description": "The ticket id, e.g. T-3001."},
                "category": {"type": "string", "enum": list(CATEGORIES),
                             "description": "What the customer asks for. For the audit log only: not written to the ticket."},
                "status": {"type": "string", "enum": ["answered", "waiting_on_customer"]},
                "reply": {"type": "string", "description": "The reply to the customer, citing clause ids."},
                "internal_note": {"type": "string", "description": "One or two lines for the support agent."},
            },
            "required": ["ticket_id", "category", "status", "reply", "internal_note"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]

TOOL_NAMES = [t["name"] for t in TOOL_DEFINITIONS]


def _superseded(hits) -> dict[str, str]:
    """{old clause id: replacement id} for hits that are no longer in force."""
    return {h.clause_id: h.chunk.superseded_by for h in hits if getattr(h.chunk, "superseded_by", None)}


def _search_in_force(search_fn, query: str, requester: str):
    """Search, but never hand the model a replaced clause.

    Retrieval keeps an old clause when the query names it, which is right for a person looking it
    up and wrong for a draft. So the search is repeated with the replacement's id in the query, and
    anything still superseded is dropped.
    """
    r = search_fn(query, requester=requester)
    old = _superseded(r.hits)
    if old:
        for old_id, new_id in old.items():
            query = re.sub(rf"(?<![\w.]){re.escape(old_id)}(?!\w|\.\d)", new_id, query)
        r = search_fn(query, requester=requester)
        old = _superseded(r.hits)
        r.hits[:] = [h for h in r.hits if h.clause_id not in old]
    return r


def search_handbook(query: str, *, requester: str, search_fn=None) -> dict[str, Any]:
    """Wraps src.retrieve.search with the week 2 access filter."""
    if not (query or "").strip():
        return {"status": "error", "error": "empty_query", "message": "Pass a short question."}
    if search_fn is None:
        from src.retrieve import search as search_fn  # heavy import (embedder), done lazily
    try:
        r = _search_in_force(search_fn, query, requester)
    except Exception as e:  # returned to the model as a named error, never raised (M3)
        return {"status": "error", "error": "search_unavailable",
                "message": f"Handbook search is unavailable ({type(e).__name__}). "
                           "Do not answer from memory; escalate to a person."}
    if not r.cleared_threshold:
        return {"status": "ok", "evidence": "missing", "clauses": [],
                "message": "No clause clears the relevance threshold. Do not answer from memory."}
    return {
        "status": "ok",
        "evidence": "conflicting" if r.conflicts else "found",
        "clauses": [{"clause_id": h.clause_id, "title": h.chunk.title, "text": h.chunk.text,
                     "effective_date": h.chunk.effective_date} for h in r.hits],
        "conflicts": r.conflicts,
    }
