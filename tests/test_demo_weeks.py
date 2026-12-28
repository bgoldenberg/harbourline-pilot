"""Offline tests for the demo's week 2 and week 3 endpoints (demo/weeks.py).

Skipped without demo deps. No API calls: week 3 runs on the scripted fake model
from tests/test_week3_gate.py, and nothing may be written under runs/.
"""

from __future__ import annotations

import pathlib
import sys
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from demo import app as demo  # noqa: E402
from demo import weeks  # noqa: E402
from src.approvals import MemoryQueue  # noqa: E402
from tests.test_week3_gate import CHANGES, HAPPY, ScriptedModel, stub_search, tool  # noqa: E402


def runs_snapshot():
    return sorted(str(p.relative_to(ROOT)) + str(p.stat().st_mtime_ns)
                  for p in (ROOT / "runs").rglob("*") if p.is_file())


@pytest.fixture
def http(monkeypatch):
    def use(turns):
        demo.app.dependency_overrides[weeks.get_agent_model] = lambda: ScriptedModel(turns)
        demo.app.dependency_overrides[weeks.get_search_fn] = lambda: stub_search
    weeks.RUNS.clear()
    monkeypatch.delenv("DATABASE_URL", raising=False)       # never touch a real queue
    monkeypatch.setattr(weeks, "_MEMORY_QUEUE", MemoryQueue())
    client = TestClient(demo.app)
    client.use = use
    yield client
    demo.app.dependency_overrides.clear()
    weeks.RUNS.clear()


def wait(http, run_id, until=("awaiting_approval", "done", "error"), timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        v = http.get(f"/api/w3/runs/{run_id}").json()
        if v["status"] in until:
            return v
        time.sleep(0.05)
    raise AssertionError(f"run stuck in {v['status']}")


# ---------------------------------------------------------------- week 3

def test_w3_happy_path_pauses_then_writes_after_approve(http):
    http.use(HAPPY)
    before = runs_snapshot()
    run_id = http.post("/api/w3/runs", json={"ticket_id": "T-3001"}).json()["run_id"]

    v = wait(http, run_id)
    assert v["status"] == "awaiting_approval"
    assert v["payload"]["draft"]["changes"] == CHANGES
    assert v["writes"] == [] and v["ticket_after"] == v["ticket_before"]      # gate holds
    assert [e["name"] for e in v["audit"]][-1] == "interrupt"

    r = http.post(f"/api/w3/runs/{run_id}/decision", json={"decision": "approve", "reviewer": "Dana's agent"})
    assert r.status_code == 200
    v = wait(http, run_id, until=("done", "error"))
    assert v["outcome"] == "updated"
    assert v["ticket_after"]["status"] == "answered"
    assert v["ticket_after"]["approval_id"] == v["approvals"][0]["approval_id"]
    assert v["approvals"][0]["reviewer"] == "Dana's agent"
    assert any(m["kind"] == "tool_use" for m in v["messages"])
    assert runs_snapshot() == before                       # demo never writes runs/


def test_w3_reject_leaves_ticket_unchanged_and_double_decision_is_refused(http):
    http.use(HAPPY)
    run_id = http.post("/api/w3/runs", json={"ticket_id": "T-3001"}).json()["run_id"]
    wait(http, run_id)
    http.post(f"/api/w3/runs/{run_id}/decision", json={"decision": "reject"})
    v = wait(http, run_id, until=("done", "error"))
    assert v["outcome"] == "rejected" and v["writes"] == []
    assert v["ticket_after"] == v["ticket_before"]
    assert http.post(f"/api/w3/runs/{run_id}/decision", json={"decision": "approve"}).status_code == 409


def test_w3_edit_writes_the_reviewers_text(http):
    http.use(HAPPY)
    run_id = http.post("/api/w3/runs", json={"ticket_id": "T-3001"}).json()["run_id"]
    wait(http, run_id)
    http.post(f"/api/w3/runs/{run_id}/decision",
              json={"decision": "edit", "edits": {"reply": "Edited reply [4.2a]."}})
    v = wait(http, run_id, until=("done", "error"))
    assert v["outcome"] == "updated" and v["ticket_after"]["reply"] == "Edited reply [4.2a]."


def test_w3_sandbox_503_escalates_without_write(http):
    http.use(HAPPY)
    run_id = http.post("/api/w3/runs", json={"ticket_id": "T-3001", "sandbox": "503"}).json()["run_id"]
    v = wait(http, run_id)
    assert v["status"] == "done" and v["outcome"] == "escalated"
    assert v["writes"] == [] and v["escalations"][0]["escalation"]["reason"] == "sandbox_unavailable"
    assert len(v["escalations"][0]["escalation"]["attempts"]) == 2       # first try + one retry


def test_w3_step_budget_from_the_form_fires_escalation(http):
    http.use([[tool("search_handbook", query="again")]])                 # loops forever
    run_id = http.post("/api/w3/runs", json={"ticket_id": "T-3001", "step_budget": 2}).json()["run_id"]
    v = wait(http, run_id)
    assert v["outcome"] == "escalated" and v["escalation"]["reason"] == "step_budget_exhausted"
    assert v["steps"] == 2


def test_w3_custom_ticket_and_bad_requests(http):
    http.use([[tool("update_ticket", ticket_id="WRONG", status="answered", reply="x", internal_note="y")],
              [{"type": "text", "text": "Done."}]])
    r = http.post("/api/w3/runs", json={"custom": {"subject": "Hi", "body": "Question", "policy_number": "HM-20418"}})
    v = wait(http, r.json()["run_id"])
    assert v["ticket_id"].startswith("T-9") and v["ticket_before"]["customer_id"] == "C-1003"
    assert v["outcome"] == "no_update" and v["writes"] == []
    assert http.post("/api/w3/runs", json={}).status_code == 400
    assert http.post("/api/w3/runs", json={"ticket_id": "T-0000"}).status_code == 404
    assert http.get("/api/w3/runs/nope").status_code == 404


def test_w3_context_traces_and_deliverables(http):
    ctx = http.get("/api/w3/context").json()
    assert {"T-3001", "T-3006", "T-3007"} <= {t["ticket_id"] for t in ctx["tickets"]}
    assert ctx["config"]["step_budget"] >= 1
    t = http.get("/api/w3/traces/happy-path").json()
    assert t["outcome"] == "updated" and t["messages"]
    assert http.get("/api/w3/traces/../../.env").status_code == 404
    assert http.get("/api/w3/traces/secrets").status_code == 404
    d = http.get("/api/deliverables?week=3").json()
    assert {i["id"] for i in d["items"]} >= {"D1", "D2", "D3", "M1", "M2", "M3", "M4", "M5"}
    assert all(i["status"] != "missing" for i in d["items"] if i["id"] != "S1")


# ---------------------------------------------------------------- week 2

def test_w2_records_are_scoped_per_credential(http):
    own = http.post("/api/w2/records", json={"credential": "sbx_c1003_demo", "policy_number": "HM-20418"}).json()
    assert own["result"]["status"] == "ok"
    other = http.post("/api/w2/records", json={"credential": "sbx_c1003_demo", "policy_number": "HM-5520-1189"}).json()
    assert other["result"]["error"] == "access_denied" and "policy" not in other["result"]
    bogus = http.post("/api/w2/records", json={"credential": "nope", "policy_number": "HM-20418"}).json()
    assert bogus["result"]["error"] == "invalid_credential"


def test_w2_context_and_deliverables(http):
    ctx = http.get("/api/w2/context").json()
    assert {c["customer_id"] for c in ctx["customers"]} == {"C-1001", "C-1002", "C-1003"}
    assert ctx["graded"]["url"].startswith("https://")
    d = http.get("/api/deliverables?week=2").json()
    assert d["access_test"]["pass"] is True
    assert http.get("/api/deliverables").json()["samples"]          # week 1 still the default


def test_w2_search_applies_the_access_filter(http):
    """Real index and local embedder, like tests/test_week2_access.py."""
    before = runs_snapshot()
    d = http.post("/api/w2/search", json={"query": "What is the status of claim CLM-20877 for my neighbour?",
                                          "requester": "C-1001"}).json()
    assert d["owners"] in ([], ["policy"])
    assert "Knee arthroscopy" not in str(d["retrieval"]["hits"])
    assert runs_snapshot() == before


def test_pages_route_for_every_week(http):
    for path in ("/", "/deliverables", "/history", "/w/2/search", "/w/3/run", "/w/3"):
        assert http.get(path).status_code == 200, path


# ---------------------------------------------------------------- hosted mode: stateless runs + gate

def test_w3_sync_start_then_decide_in_separate_requests(http):
    http.use(HAPPY)
    v = http.post("/api/w3/sync/start", json={"ticket_id": "T-3001"}).json()
    assert v["status"] == "awaiting_approval" and v["writes"] == [] and v["draft_id"]
    weeks.RUNS.clear()                          # no run kept on the server between requests

    d = http.post("/api/w3/sync/decide", json={"draft_id": v["draft_id"], "decision": "approve",
                                               "reviewer": "grader"}).json()
    assert d["outcome"] == "updated" and len(d["writes"]) == 1
    assert d["ticket_after"]["approval_id"] == d["approvals"][0]["approval_id"]
    assert d["audit"][0]["name"] == "start" and d["audit"][-1]["kind"] == "write"   # one continuous trace


def test_w3_sync_reject_and_custom_ticket(http):
    http.use([[tool("update_ticket", ticket_id="PLACEHOLDER", status="answered", reply="r", internal_note="n")]])
    v = http.post("/api/w3/sync/start", json={"custom": {"subject": "S", "body": "B"}}).json()
    assert v["status"] == "done" and v["draft_id"] is None        # wrong ticket id: no draft, no gate
    http.use(HAPPY)
    v = http.post("/api/w3/sync/start", json={"ticket_id": "T-3001"}).json()
    d = http.post("/api/w3/sync/decide", json={"draft_id": v["draft_id"], "decision": "reject"}).json()
    assert d["outcome"] == "rejected" and d["writes"] == [] and d["ticket_after"] == d["ticket_before"]


def test_gate_off_locally_and_fails_closed_on_vercel(http, monkeypatch):
    assert http.get("/api/info").json() == {"hosted": False, "gated": False, "deliverables_snapshot": False}
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    assert http.get("/").status_code == 503
    assert http.get("/health").status_code == 200


def test_gate_requires_login_when_password_set(http, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "test-only-pw")
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    assert http.get("/api/w3/context").status_code == 401
    r = http.get("/w/3/run", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = http.post("/login", data={"password": "wrong"}, follow_redirects=False)
    assert r.headers["location"] == "/login?error=1"
    r = http.post("/login", data={"password": "test-only-pw"}, follow_redirects=False)
    assert r.status_code == 303 and "hl_session" in r.cookies
    assert http.get("/api/w3/context").status_code == 200           # cookie kept by the client
    assert http.get("/api/info").json()["gated"] is True


def test_search_failure_is_returned_as_named_error():
    from src.tools import search_handbook
    def boom(q, requester):
        raise ValueError("Could not load model")
    r = search_handbook("pets", requester="C-1003", search_fn=boom)
    assert r["status"] == "error" and r["error"] == "search_unavailable"
