"""ADR 3: a waiting draft can be decided exactly once.

Every test runs on the in-memory queue, and again on real Postgres when
TEST_DATABASE_URL points at a throwaway database. No model calls.
"""

from __future__ import annotations

import os
import pathlib
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from demo import app as demo  # noqa: E402
from demo import weeks  # noqa: E402
from src.approvals import MemoryQueue, NotPending, PostgresQueue, QueuedApprovalLog  # noqa: E402
from tests.test_week3_gate import CHANGES, HAPPY, ScriptedModel, stub_search  # noqa: E402

PG = os.getenv("TEST_DATABASE_URL", "")


def _sql(q, *args):
    with q._connect() as c:
        cur = c.execute(*args)
        return cur.fetchall() if cur.description else None


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.skipif(
    not PG, reason="TEST_DATABASE_URL not set"))])
def queue(request):
    if request.param == "memory":
        yield MemoryQueue()
        return
    q = PostgresQueue(PG)
    for f in ("001_approvals.sql", "002_tickets_and_reviewers.sql"):
        _sql(q, (ROOT / "db" / f).read_text())
    _sql(q, "TRUNCATE approvals CASCADE")
    yield q


@pytest.fixture
def http(queue):
    o = demo.app.dependency_overrides
    o[weeks.get_agent_model] = lambda: ScriptedModel(HAPPY)
    o[weeks.get_search_fn] = lambda: stub_search
    o[weeks.get_queue] = lambda: queue
    yield TestClient(demo.app)
    o.clear()


def row(queue, row_id):
    if isinstance(queue, MemoryQueue):
        return queue.rows[row_id]
    return _sql(queue, "SELECT * FROM approvals WHERE id = %s", (row_id,))[0]


def expire(queue, row_id):
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    if isinstance(queue, MemoryQueue):
        queue.rows[row_id]["expires_at"] = past
    else:
        _sql(queue, "UPDATE approvals SET expires_at = %s WHERE id = %s", (past, row_id))


def begin(http):
    return http.post("/api/w3/sync/start", json={"ticket_id": "T-3001"}).json()["draft_id"]


def decide(http, draft_id, decision="approve", **kw):
    return http.post("/api/w3/sync/decide", json={"draft_id": draft_id, "decision": decision, **kw})


@pytest.mark.parametrize("second", ["approve", "edit", "reject"])
def test_a_second_decision_is_refused(http, queue, second):
    d = begin(http)
    first = decide(http, d, reviewer="ana").json()
    assert first["outcome"] == "updated" and len(first["writes"]) == 1
    assert decide(http, d, second, reviewer="ben").status_code == 409
    r = row(queue, d)
    assert (r["status"], r["decision"], r["reviewer"]) == ("written", "approve", "ana")
    assert r["approval_id"] == first["approvals"][0]["approval_id"]


def test_a_rejected_draft_cannot_be_approved_later(http, queue):
    d = begin(http)
    assert decide(http, d, "reject").json()["outcome"] == "rejected"
    assert decide(http, d).status_code == 409
    assert row(queue, d)["status"] == "rejected" and row(queue, d)["approval_id"] is None


def test_simultaneous_claims_have_one_winner(queue):
    d = queue.add(ticket_id="T-3001", changes=CHANGES, state={})

    def claim(n):
        try:
            return QueuedApprovalLog(queue=queue, row_id=d).record(
                ticket_id="T-3001", changes=CHANGES, decision="approve", reviewer=f"r{n}").approval_id
        except NotPending:
            return None
    with ThreadPoolExecutor(12) as pool:
        won = [a for a in pool.map(claim, range(24)) if a]
    assert len(won) == 1 and row(queue, d)["approval_id"] == won[0]


def test_losing_the_race_after_the_restore_writes_nothing(http, queue, monkeypatch):
    """Both requests saw a pending row; the other one claimed it first."""
    d = begin(http)
    restore = weeks._restore

    def restore_then_lose(*a):
        run = restore(*a)
        QueuedApprovalLog(queue=queue, row_id=d).record(
            ticket_id="T-3001", changes=CHANGES, decision="reject", reviewer="faster")
        return run
    monkeypatch.setattr(weeks, "_restore", restore_then_lose)
    assert decide(http, d).status_code == 409
    assert row(queue, d)["status"] == "rejected" and row(queue, d)["reviewer"] == "faster"


def test_an_expired_or_unknown_draft_is_refused(http, queue):
    d = begin(http)
    expire(queue, d)
    assert decide(http, d).status_code == 409 and row(queue, d)["status"] == "pending"
    assert http.get("/api/w3/drafts").json() == []
    assert decide(http, f"DRF-{uuid.uuid4().hex}").status_code == 409


def test_a_ticket_that_changed_while_waiting_is_refused(http, queue, monkeypatch):
    d = begin(http)
    real = weeks.TicketStore

    class Changed(real):
        def __init__(self):
            super().__init__()
            self._tickets["T-3001"]["status"] = "answered"
    monkeypatch.setattr(weeks, "TicketStore", Changed)
    r = decide(http, d)
    assert r.status_code == 409 and "changed" in r.json()["detail"]
    assert row(queue, d)["status"] == "pending"


def test_an_edit_stores_the_edited_reply_and_its_hash(http, queue):
    d = begin(http)
    before = row(queue, d)["draft_hash"]
    v = decide(http, d, "edit", edits={"reply": "Edited."}).json()
    r = row(queue, d)
    assert v["ticket_after"]["reply"] == "Edited." and r["changes"]["reply"] == "Edited."
    assert r["draft_hash"] == v["approvals"][0]["draft_hash"] != before


def test_another_reviewer_can_open_a_waiting_draft_and_no_transcript_is_stored(http, queue):
    d = begin(http)
    assert [x["id"] for x in http.get("/api/w3/drafts").json()] == [d]
    v = http.get(f"/api/w3/drafts/{d}").json()
    assert v["status"] == "awaiting_approval" and v["payload"]["draft"]["changes"] == CHANGES
    assert row(queue, d)["state"]["values"]["messages"] == [] and v["messages"] == []
    assert row(queue, d)["status"] == "pending"                # looking is not deciding
    decide(http, d)
    assert http.get("/api/w3/drafts").json() == []


@pytest.mark.skipif(not PG, reason="TEST_DATABASE_URL not set")
def test_retention_clears_customer_text_but_keeps_the_decision():
    q = PostgresQueue(PG)
    for f in ("001_approvals.sql", "002_tickets_and_reviewers.sql"):
        _sql(q, (ROOT / "db" / f).read_text())
    _sql(q, "TRUNCATE approvals CASCADE")
    old, new = (q.add(ticket_id="T-3001", changes=CHANGES, state={"x": 1}) for _ in range(2))
    for d in (old, new):
        QueuedApprovalLog(queue=q, row_id=d).record(
            ticket_id="T-3001", changes=CHANGES, decision="approve", reviewer="ana")
    _sql(q, "UPDATE approvals SET decided_at = now() - interval '31 days' WHERE id = %s", (old,))
    q.add(ticket_id="T-3002", changes=CHANGES, state={})
    assert row(q, old)["changes"] is None and row(q, old)["state"] is None and row(q, old)["reviewer"] == "ana"
    assert row(q, new)["changes"] == CHANGES


def test_hosted_without_a_database_fails_closed(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(HTTPException) as e:
        weeks.get_queue()
    assert e.value.status_code == 503


def test_the_database_url_is_never_sent_to_the_browser_or_a_trace(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:secret@h/db")
    r = TestClient(demo.app).get("/api/w3/context")
    assert r.status_code == 200 and "secret" not in r.text and "database_url" not in r.text
    from src.config import load_agent_config
    assert "secret" not in str(vars(load_agent_config()))
