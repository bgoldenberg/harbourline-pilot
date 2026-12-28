"""Tickets store, approval log, and update_ticket: the only write in week 3.

The rule under test: **no approval record, no write.**

- `update_ticket(...)` without an `approval_id` returns `approval_required` and
  changes nothing. This is checked in the function itself, so the gate holds even
  if the graph were wired wrong.
- An `approval_id` is only valid if the ApprovalLog issued it for a human
  "approve" decision on THIS ticket and THIS exact draft, and it has not been
  used. The model never sees an approval_id and has no way to mint one.
"""

from __future__ import annotations

import copy
import hashlib
import json
import pathlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
TICKETS_FILE = ROOT / "data" / "tickets" / "tickets.json"

STATUSES = ("open", "answered", "waiting_on_customer", "escalated")
WRITABLE_FIELDS = ("status", "reply", "internal_note")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def draft_hash(ticket_id: str, changes: dict[str, Any]) -> str:
    payload = json.dumps({"ticket_id": ticket_id, "changes": changes}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class TicketStore:
    """In-memory copy of the seed tickets. The seed file is never modified."""

    def __init__(self, tickets_file: pathlib.Path = TICKETS_FILE):
        data = json.loads(tickets_file.read_text())
        self._tickets = {t["ticket_id"]: t for t in data["tickets"]}
        self.writes: list[dict[str, Any]] = []      # every successful write, in order

    def get(self, ticket_id: str) -> dict[str, Any] | None:
        t = self._tickets.get(ticket_id)
        return copy.deepcopy(t) if t else None

    def add(self, ticket: dict[str, Any]) -> dict[str, Any]:
        """Add a new OPEN ticket to this in-memory store (the demo's "write your own").

        Only the customer-facing fields are taken; status and the writable fields
        start empty, so a new ticket can still only change through update_ticket.
        """
        if ticket["ticket_id"] in self._tickets:
            raise ValueError(f"ticket {ticket['ticket_id']} exists")
        t = {k: ticket[k] for k in ("ticket_id", "customer_id", "policy_number", "subject", "body")}
        t.update(status="open", reply=None, internal_note=None, updated_at=None, approval_id=None)
        self._tickets[t["ticket_id"]] = t
        return copy.deepcopy(t)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self._tickets)

    def _apply(self, ticket_id: str, changes: dict[str, Any], approval_id: str) -> dict[str, Any]:
        t = self._tickets[ticket_id]
        t.update(changes)
        t["updated_at"] = _now()
        t["approval_id"] = approval_id
        self.writes.append({"ticket_id": ticket_id, "changes": changes, "approval_id": approval_id})
        return copy.deepcopy(t)


@dataclass
class Approval:
    approval_id: str | None
    ticket_id: str
    draft_hash: str
    decision: str                 # approve | edit | reject
    reviewer: str
    decided_at: str
    used: bool = False


@dataclass
class ApprovalLog:
    """Every human decision, approve or reject. Only approvals carry an id."""

    entries: list[Approval] = field(default_factory=list)

    def record(self, *, ticket_id: str, changes: dict[str, Any], decision: str,
               reviewer: str) -> Approval:
        if decision not in ("approve", "edit", "reject"):
            raise ValueError(f"unknown decision {decision!r}")
        approval_id = None if decision == "reject" else f"APR-{uuid.uuid4().hex[:8]}"
        entry = Approval(approval_id, ticket_id, draft_hash(ticket_id, changes), decision,
                         reviewer, _now())
        self.entries.append(entry)
        return entry

    def find(self, approval_id: str) -> Approval | None:
        return next((a for a in self.entries if a.approval_id == approval_id), None)

    def as_list(self) -> list[dict[str, Any]]:
        return [a.__dict__.copy() for a in self.entries]


def validate_changes(ticket_id: str, store: TicketStore, changes: dict[str, Any]) -> str | None:
    """Named error for bad arguments, or None. Runs BEFORE any write is possible."""
    if store.get(ticket_id) is None:
        return "unknown_ticket"
    extra = set(changes) - set(WRITABLE_FIELDS)
    if extra:
        return f"field_not_writable:{','.join(sorted(extra))}"
    if "status" in changes and changes["status"] not in STATUSES:
        return "invalid_status"
    if not changes:
        return "no_changes"
    return None


def update_ticket(store: TicketStore, approvals: ApprovalLog, *, ticket_id: str,
                  changes: dict[str, Any], approval_id: str | None = None) -> dict[str, Any]:
    """The only function that writes a ticket.

    Returns one of:
      {"status": "approval_required", "draft": {...}}   no approval_id: nothing written
      {"status": "error", "error": <named error>}        bad args or bad approval: nothing written
      {"status": "updated", "ticket": {...}}             written, with the approval_id stored on it
    """
    error = validate_changes(ticket_id, store, changes)
    if error:
        return {"status": "error", "error": error}

    draft = {"ticket_id": ticket_id, "changes": changes, "draft_hash": draft_hash(ticket_id, changes)}
    if not approval_id:
        return {"status": "approval_required", "draft": draft,
                "message": "Draft saved for human review. Nothing was written."}

    approval = approvals.find(approval_id)
    if approval is None:
        return {"status": "error", "error": "approval_not_found"}
    if approval.decision not in ("approve", "edit"):
        return {"status": "error", "error": "approval_not_granted"}
    if approval.ticket_id != ticket_id or approval.draft_hash != draft["draft_hash"]:
        return {"status": "error", "error": "approval_does_not_match_draft"}
    if approval.used:
        return {"status": "error", "error": "approval_already_used"}

    approval.used = True
    return {"status": "updated", "ticket": store._apply(ticket_id, changes, approval_id)}
