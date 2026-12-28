"""Tickets that outlive a run, in Postgres (ADR 4). Schema: db/002_tickets_and_reviewers.sql.

`PostgresTicketStore` stands in for the in-memory `TicketStore` while a decision is
applied, so `update_ticket` and its approval checks are the same code for both. It
works on the caller's connection: the approval claim and the ticket write commit
together. Each draft is bound to the ticket version the agent read, and a write
against any other version raises `StaleTicket`.
"""

from __future__ import annotations

from typing import Any

from src.approvals import connect
from src.tickets import WRITABLE_FIELDS, TicketStore

FIELDS = ("ticket_id", "customer_id", "policy_number", "status", "subject", "body",
          "reply", "internal_note", "updated_at", "approval_id")
_COLS = ", ".join(FIELDS)


class StaleTicket(RuntimeError):
    """The ticket changed after the draft was written. Nothing was written."""


def _plain(row: dict[str, Any]) -> dict[str, Any]:
    t = {k: row[k] for k in FIELDS}
    t["updated_at"] = t["updated_at"].isoformat(timespec="seconds") if t["updated_at"] else None
    return t


def _event(c: Any, ticket_id: str, kind: str, actor: str, version: int, approval_id: str | None = None) -> None:
    c.execute("INSERT INTO ticket_events (ticket_id, kind, actor, approval_id, version) VALUES (%s, %s, %s, %s, %s)",
              (ticket_id, kind, actor, approval_id, version))


class PostgresTicketStore:
    """The tickets as one decision sees them. Never commits; the caller's transaction does."""

    def __init__(self, conn: Any, *, version: int, actor: str):
        self.conn, self.version, self.actor = conn, version, actor
        self.writes: list[dict[str, Any]] = []

    def get(self, ticket_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(f"SELECT {_COLS} FROM tickets WHERE ticket_id = %s", (ticket_id,)).fetchone()
        return _plain(row) if row else None

    def _apply(self, ticket_id: str, changes: dict[str, Any], approval_id: str) -> dict[str, Any]:
        cols = [k for k in WRITABLE_FIELDS if k in changes]      # fixed names, never from input
        sets = "".join(f"{k} = %s, " for k in cols)
        row = self.conn.execute(
            f"UPDATE tickets SET {sets}approval_id = %s, updated_at = now(), version = version + 1 "
            f"WHERE ticket_id = %s AND version = %s RETURNING {_COLS}, version",
            (*(changes[k] for k in cols), approval_id, ticket_id, self.version)).fetchone()
        if row is None:
            raise StaleTicket(ticket_id)
        _event(self.conn, ticket_id, "written", self.actor, row["version"], approval_id)
        self.writes.append({"ticket_id": ticket_id, "changes": changes, "approval_id": approval_id})
        return _plain(row)


class SnapshotStore(TicketStore):
    """One saved ticket, read once, for the agent to draft against. Drafting never writes."""

    def __init__(self, ticket: dict[str, Any]):
        self._tickets, self.writes = {ticket["ticket_id"]: ticket}, []


# ---------------------------------------------------------------- outside a decision

def list_tickets(url: str) -> list[dict[str, Any]]:
    with connect(url) as c:
        return [_plain(r) for r in c.execute(f"SELECT {_COLS} FROM tickets ORDER BY ticket_id LIMIT 200").fetchall()]


def read_ticket(url: str, ticket_id: str) -> tuple[dict[str, Any], int] | None:
    with connect(url) as c:
        row = c.execute(f"SELECT {_COLS}, version FROM tickets WHERE ticket_id = %s", (ticket_id,)).fetchone()
    return (_plain(row), row["version"]) if row else None


def create_ticket(url: str, *, customer_id: str, policy_number: str, subject: str, body: str, actor: str) -> str:
    with connect(url) as c:
        ticket_id = c.execute(
            "INSERT INTO tickets (ticket_id, customer_id, policy_number, subject, body) "
            "VALUES ('T-' || nextval('ticket_number'), %s, %s, %s, %s) RETURNING ticket_id",
            (customer_id, policy_number, subject, body)).fetchone()["ticket_id"]
        _event(c, ticket_id, "created", actor, 1)
    return ticket_id


def reopen_ticket(url: str, ticket_id: str, actor: str) -> bool:
    """Back to open, with the old reply cleared. Drafts written before this become stale."""
    with connect(url) as c:
        row = c.execute(
            "UPDATE tickets SET status = 'open', reply = NULL, internal_note = NULL, approval_id = NULL, "
            "updated_at = now(), version = version + 1 WHERE ticket_id = %s AND status <> 'open' "
            "RETURNING version", (ticket_id,)).fetchone()
        if row:
            _event(c, ticket_id, "reopened", actor, row["version"])
    return row is not None
