"""Drafts waiting at the gate, and the one decision each may get (ADR 3).

A paused run is one row. `claim` moves it out of `pending` in a single
conditional update, so of two clicks, two reviewers or a replayed request only
one gets a decision recorded; the others raise `NotPending` and nothing is
written. `QueuedApprovalLog` puts that claim inside `ApprovalLog.record`, which
the graph's `hitl` node calls before `execute` can run, so the graph is unchanged.

Two stores with the same methods: `PostgresQueue` (hosted) and `MemoryQueue`
(tests, and a local server without DATABASE_URL). Schema: db/*.sql.

`transaction()` groups a claim with the ticket write it allows (src/ticketdb.py):
both are saved or neither is.
"""

from __future__ import annotations

import copy
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Protocol

from src.tickets import Approval, ApprovalLog, draft_hash


class NotPending(RuntimeError):
    """The draft was already decided, has expired, or never existed. Nothing was written."""


class ApprovalQueue(Protocol):
    def add(self, *, ticket_id: str, changes: dict[str, Any], state: dict[str, Any], practice: bool = True) -> str: ...
    def get_pending(self, row_id: str) -> dict[str, Any] | None: ...
    def list_pending(self) -> list[dict[str, Any]]: ...
    def claim(self, row_id: str, entry: Approval, changes: dict[str, Any]) -> bool: ...
    def mark_written(self, row_id: str, approval_id: str) -> None: ...
    def transaction(self) -> Any: ...


def _new_id() -> str:
    return f"DRF-{uuid.uuid4().hex}"


class MemoryQueue:
    def __init__(self, ttl_hours: float = 72, retention_days: float = 30):
        self.ttl = timedelta(hours=ttl_hours)
        self.rows: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def add(self, *, ticket_id, changes, state, practice=True):
        row_id, now = _new_id(), datetime.now(timezone.utc)
        with self._lock:
            self.rows[row_id] = copy.deepcopy({
                "id": row_id, "ticket_id": ticket_id, "status": "pending", "changes": changes,
                "draft_hash": draft_hash(ticket_id, changes), "state": state, "practice": practice,
                "created_at": now, "expires_at": now + self.ttl})
        return row_id

    def _pending(self, row_id):
        r = self.rows.get(row_id)
        return r if r and r["status"] == "pending" and r["expires_at"] > datetime.now(timezone.utc) else None

    def get_pending(self, row_id):
        with self._lock:
            return copy.deepcopy(self._pending(row_id))

    def list_pending(self):
        with self._lock:
            rows = [r for i, r in self.rows.items() if self._pending(i)]
            return [{k: r[k] for k in ("id", "ticket_id", "practice", "created_at", "expires_at")}
                    for r in sorted(rows, key=lambda r: r["created_at"])]

    def claim(self, row_id, entry, changes):
        with self._lock:
            r = self._pending(row_id)
            if r is None:
                return False
            r.update(status="rejected" if entry.decision == "reject" else "approved", changes=copy.deepcopy(changes),
                     draft_hash=entry.draft_hash, decision=entry.decision, reviewer=entry.reviewer,
                     approval_id=entry.approval_id)
            return True

    def mark_written(self, row_id, approval_id):
        with self._lock:
            r = self.rows[row_id]
            if r["status"] == "approved" and r["approval_id"] == approval_id:
                r["status"] = "written"

    @contextmanager
    def transaction(self) -> Iterator[MemoryQueue]:
        yield self                  # nothing to group: memory runs are always practice


def connect(url: str) -> Any:
    """A short-lived connection: serverless instances should not hold any open.
    As a context manager it commits on success and rolls back on an exception."""
    import psycopg
    from psycopg.rows import dict_row
    # prepare_threshold=None: safe behind a transaction-mode pooler.
    return psycopg.connect(url, connect_timeout=10, prepare_threshold=None, row_factory=dict_row)


class PostgresQueue:
    """One short connection per call, or the one given (inside `transaction`)."""

    def __init__(self, url: str, ttl_hours: float = 72, retention_days: float = 30, conn: Any = None):
        self.url, self.ttl, self.retention = url, timedelta(hours=ttl_hours), timedelta(days=retention_days)
        self.conn = conn

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        if self.conn is not None:
            yield self.conn         # the surrounding transaction commits or rolls back
            return
        with connect(self.url) as c:
            yield c

    @contextmanager
    def transaction(self) -> Iterator[PostgresQueue]:
        """Everything done through the yielded queue (and its `conn`) commits together, or not at all."""
        with connect(self.url) as c:
            q = PostgresQueue(self.url, conn=c)
            q.ttl, q.retention = self.ttl, self.retention
            yield q

    def add(self, *, ticket_id, changes, state, practice=True):
        from psycopg.types.json import Jsonb
        row_id = _new_id()
        with self._connect() as c:
            # Retention: customer text goes, the record of who decided what stays.
            c.execute("UPDATE approvals SET changes = NULL, state = NULL WHERE state IS NOT NULL "
                      "AND COALESCE(decided_at, expires_at) < now() - %s::interval", (self.retention,))
            c.execute("INSERT INTO approvals (id, ticket_id, changes, draft_hash, state, practice, expires_at) "
                      "VALUES (%s, %s, %s, %s, %s, %s, now() + %s::interval)",
                      (row_id, ticket_id, Jsonb(changes), draft_hash(ticket_id, changes), Jsonb(state),
                       practice, self.ttl))
        return row_id

    def get_pending(self, row_id):
        with self._connect() as c:
            return c.execute("SELECT * FROM approvals WHERE id = %s AND status = 'pending' "
                             "AND expires_at > now()", (row_id,)).fetchone()

    def list_pending(self):
        with self._connect() as c:
            return c.execute("SELECT id, ticket_id, practice, created_at, expires_at FROM approvals a "
                             "WHERE status = 'pending' AND expires_at > now() "
                             # a draft for an older version of its ticket can never be applied
                             "AND (practice OR EXISTS (SELECT 1 FROM tickets t WHERE t.ticket_id = a.ticket_id "
                             "AND t.version = (a.state->>'ticket_version')::int)) "
                             "ORDER BY created_at LIMIT 50").fetchall()

    def claim(self, row_id, entry, changes):
        from psycopg.types.json import Jsonb
        with self._connect() as c:
            row = c.execute(
                "UPDATE approvals SET status = %s, changes = %s, draft_hash = %s, decision = %s, reviewer = %s, "
                "approval_id = %s, decided_at = now() "
                "WHERE id = %s AND status = 'pending' AND expires_at > now() RETURNING id",
                ("rejected" if entry.decision == "reject" else "approved", Jsonb(changes), entry.draft_hash,
                 entry.decision, entry.reviewer, entry.approval_id, row_id)).fetchone()
        return row is not None

    def mark_written(self, row_id, approval_id):
        with self._connect() as c:
            c.execute("UPDATE approvals SET status = 'written', written_at = now() "
                      "WHERE id = %s AND approval_id = %s AND status = 'approved'", (row_id, approval_id))


@dataclass
class QueuedApprovalLog(ApprovalLog):
    """An ApprovalLog whose decision only counts if it claims the waiting row."""

    queue: ApprovalQueue | None = field(default=None, repr=False)
    row_id: str = ""

    def record(self, *, ticket_id: str, changes: dict[str, Any], decision: str, reviewer: str) -> Approval:
        entry = super().record(ticket_id=ticket_id, changes=changes, decision=decision, reviewer=reviewer)
        if not self.queue.claim(self.row_id, entry, changes):
            self.entries.remove(entry)
            raise NotPending(self.row_id)
        return entry
