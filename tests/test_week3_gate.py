"""Week 3 offline tests: the gate, scoped access, error handling, step budget.

No API calls: the agent runs on a scripted fake model, and search_handbook uses
a stub (the week 2 access test in tests/test_week2_access.py uses the real index).

    python -m pytest -q tests/test_week3_gate.py

Requirement ids: M1 gate, M2 access, M3 errors, M4 step budget.
"""

from __future__ import annotations

import json
import pathlib
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from src.agent import Deps, build_graph, interrupted, resume, start  # noqa: E402
from src.audit import AuditLog, redact  # noqa: E402
from src.config import AgentConfig, ConfigError, load_agent_config  # noqa: E402
from src.sandbox import FlakyTransport, LocalSandbox, SandboxClient  # noqa: E402
from src.tickets import ApprovalLog, TicketStore, update_ticket  # noqa: E402
from src.tools import TOOL_DEFINITIONS  # noqa: E402

CHANGES = {"status": "answered", "reply": "Covered at 80% with a GP referral [4.2a].",
           "internal_note": "Plus plan, referral held."}


# ---------------------------------------------------------------- fakes

class ScriptedModel:
    """Returns the scripted turns in order; repeats the last one forever."""

    name = "fake-model"

    def __init__(self, turns):
        self.turns = turns
        self.calls = 0

    def __call__(self, *, system, messages, tools):
        turn = self.turns[min(self.calls, len(self.turns) - 1)]
        self.calls += 1
        content = [dict(b, id=f"tu_{self.calls}_{i}") if b["type"] == "tool_use" else b
                   for i, b in enumerate(turn)]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        return {"stop_reason": stop, "content": content, "model": self.name, "usage": {}}


def tool(name, **inp):
    return {"type": "tool_use", "name": name, "input": inp}


def text(s):
    return {"type": "text", "text": s}


def stub_search(query, requester=None):
    hit = SimpleNamespace(clause_id="4.2a", chunk=SimpleNamespace(
        title="Specialist visits with a referral", text="Covered at 80% with a GP referral.",
        effective_date="2026-03-01"))
    return SimpleNamespace(cleared_threshold=True, hits=[hit], conflicts=[])


HAPPY = [
    [tool("lookup_policy", policy_number="HM-20418")],
    [tool("search_handbook", query="specialist visit with GP referral")],
    [tool("update_ticket", ticket_id="T-3001", **CHANGES)],
]


def make(turns, *, transport=None, config=None, credential="sbx_c1003_demo"):
    cfg = config or AgentConfig()
    deps = Deps(
        model=ScriptedModel(turns),
        sandbox=SandboxClient(transport or LocalSandbox(), credential=credential,
                              timeout_s=cfg.sandbox_timeout_s, retries=cfg.sandbox_retries),
        store=TicketStore(), approvals=ApprovalLog(), audit=AuditLog(thread_id="test"),
        config=cfg, system_prompt="test", search_fn=stub_search)
    return build_graph(deps), deps


def tool_results(state):
    return [json.loads(b["content"]) | {"_is_error": b["is_error"]}
            for m in state["messages"] if m["role"] == "user" and isinstance(m["content"], list)
            for b in m["content"] if b.get("type") == "tool_result"]


# ---------------------------------------------------------------- M1: the gate

def test_m1_update_ticket_without_approval_id_returns_approval_required():
    store, approvals = TicketStore(), ApprovalLog()
    before = store.snapshot()
    r = update_ticket(store, approvals, ticket_id="T-3001", changes=CHANGES)
    assert r["status"] == "approval_required"
    assert store.snapshot() == before and store.writes == []


@pytest.mark.parametrize("approval_id", ["", None])
def test_m1_empty_approval_id_is_missing(approval_id):
    store = TicketStore()
    r = update_ticket(store, ApprovalLog(), ticket_id="T-3001", changes=CHANGES, approval_id=approval_id)
    assert r["status"] == "approval_required" and store.writes == []


def test_m1_forged_rejected_reused_or_mismatched_approval_is_refused():
    store, approvals = TicketStore(), ApprovalLog()
    assert update_ticket(store, approvals, ticket_id="T-3001", changes=CHANGES,
                         approval_id="APR-forged")["error"] == "approval_not_found"

    ok = approvals.record(ticket_id="T-3001", changes=CHANGES, decision="approve", reviewer="r")
    other = {**CHANGES, "reply": "something else"}
    assert update_ticket(store, approvals, ticket_id="T-3001", changes=other,
                         approval_id=ok.approval_id)["error"] == "approval_does_not_match_draft"
    assert update_ticket(store, approvals, ticket_id="T-3001", changes=CHANGES,
                         approval_id=ok.approval_id)["status"] == "updated"
    assert update_ticket(store, approvals, ticket_id="T-3001", changes=CHANGES,
                         approval_id=ok.approval_id)["error"] == "approval_already_used"
    assert len(store.writes) == 1


def test_m1_model_cannot_pass_an_approval_id():
    schema = next(t for t in TOOL_DEFINITIONS if t["name"] == "update_ticket")["input_schema"]
    assert "approval_id" not in schema["properties"]
    assert schema["additionalProperties"] is False


def test_happy_path_pauses_then_writes_only_after_approve():
    app, deps = make(HAPPY)
    state, config = start(app, deps, "T-3001")
    payload = interrupted(app, config)
    assert payload and payload["draft"]["ticket_id"] == "T-3001"
    assert deps.store.writes == []                       # paused: nothing written yet

    final = resume(app, config, {"decision": "approve", "reviewer": "test"})
    assert final["outcome"] == "updated"
    assert len(deps.store.writes) == 1
    ticket = deps.store.get("T-3001")
    assert ticket["status"] == "answered" and ticket["approval_id"].startswith("APR-")
    kinds = [e["kind"] for e in deps.audit.entries]
    assert kinds.index("hitl") < kinds.index("write")


def test_reject_path_leaves_ticket_unchanged():
    app, deps = make(HAPPY)
    before = deps.store.snapshot()
    _, config = start(app, deps, "T-3001")
    final = resume(app, config, {"decision": "reject", "reviewer": "test"})
    assert final["outcome"] == "rejected"
    assert deps.store.snapshot() == before and deps.store.writes == []
    assert not any(e["kind"] == "write" for e in deps.audit.entries)
    assert deps.approvals.entries[0].approval_id is None


def test_edit_then_approve_writes_the_edited_reply():
    app, deps = make(HAPPY)
    _, config = start(app, deps, "T-3001")
    resume(app, config, {"decision": "edit", "reviewer": "test", "edits": {"reply": "Edited [4.2a]."}})
    assert deps.store.get("T-3001")["reply"] == "Edited [4.2a]."


def test_unknown_decision_fails_closed():
    app, deps = make(HAPPY)
    _, config = start(app, deps, "T-3001")
    assert resume(app, config, {"decision": "yes please"})["outcome"] == "rejected"
    assert deps.store.writes == []


# ---------------------------------------------------------------- M2: scoped credential

def test_m2_credential_cannot_read_another_customers_record():
    client = SandboxClient(LocalSandbox(), credential="sbx_c1003_demo", timeout_s=1)
    assert client.get_policy("HM-20418").ok                         # own record
    for other in ("HM-5520-1189", "HM-3318-0457"):                   # Tom's, Priya's
        r = client.get_policy(other)
        assert not r.ok and r.error == "access_denied" and r.data is None


def test_m2_repo_default_credential_is_the_scoped_one():
    assert AgentConfig().sandbox_credential == "sbx_c1003_demo"
    env = (pathlib.Path(__file__).resolve().parent.parent / ".env.example").read_text()
    # week 4: the example file keeps credentials empty and names the scoped default in a comment;
    # the empty value falls back to AgentConfig().sandbox_credential asserted above
    assert "SANDBOX_CREDENTIAL=\n" in env and "sbx_c1003_demo" in env


def test_m2_access_denied_reaches_the_model_and_nothing_leaks():
    app, deps = make([[tool("lookup_policy", policy_number="HM-5520-1189")], [text("Done.")]])
    state, _ = start(app, deps, "T-3001")
    res = tool_results(state)[0]
    assert res["_is_error"] and res["error"] == "access_denied"
    assert "Tom" not in json.dumps(state["messages"]) and "CLM-20877" not in json.dumps(state["messages"])


# ---------------------------------------------------------------- M3: errors are not swallowed

def test_m3_unknown_policy_is_returned_to_the_model():
    app, deps = make([[tool("lookup_policy", policy_number="HM-77777")], [text("Asked to confirm.")]])
    state, _ = start(app, deps, "T-3002")
    res = tool_results(state)[0]
    assert res["_is_error"] and res["error"] == "unknown_policy"
    assert deps.model.calls == 2                 # the model saw the error and answered
    assert deps.store.writes == []


def test_m3_sandbox_503_retries_once_escalates_and_does_not_write():
    flaky = FlakyTransport(LocalSandbox(), failures=10, status=503)
    app, deps = make(HAPPY, transport=flaky)
    before = deps.store.snapshot()
    final, config = start(app, deps, "T-3001")
    assert flaky.calls == 2                                  # first try + one retry
    assert final["outcome"] == "escalated"
    assert final["escalation"]["reason"] == "sandbox_unavailable"
    assert interrupted(app, config) is None                  # never reached the gate
    assert deps.store.snapshot() == before and deps.store.writes == []
    assert deps.escalations and deps.escalations[0]["ticket_id"] == "T-3001"
    res = tool_results(final)[0]                             # also visible as a tool result
    assert res["_is_error"] and res["error"] == "sandbox_unavailable" and res["attempts"] == 2


def test_m3_one_503_then_success_recovers():
    flaky = FlakyTransport(LocalSandbox(), failures=1, status=503)
    app, deps = make(HAPPY, transport=flaky)
    _, config = start(app, deps, "T-3001")
    assert flaky.calls == 2 and interrupted(app, config) is not None


def test_m3_timeout_is_retried_with_configured_timeout():
    flaky = FlakyTransport(LocalSandbox(), failures=10, status=None)
    client = SandboxClient(flaky, credential="sbx_c1003_demo", timeout_s=0.25, retries=1)
    r = client.get_policy("HM-20418")
    assert r.error == "sandbox_unavailable"
    assert [a["status"] for a in r.attempts] == ["timeout", "timeout"]
    assert r.attempts[0]["timeout_s"] == 0.25


def test_m3_bad_update_args_are_named_errors():
    store = TicketStore()
    assert update_ticket(store, ApprovalLog(), ticket_id="T-9999", changes=CHANGES)["error"] == "unknown_ticket"
    assert update_ticket(store, ApprovalLog(), ticket_id="T-3001",
                         changes={"customer_id": "C-1002"})["error"].startswith("field_not_writable")


# ---------------------------------------------------------------- M4: step budget

def test_m4_step_budget_comes_from_config(monkeypatch):
    monkeypatch.setenv("STEP_BUDGET", "3")
    monkeypatch.setenv("SANDBOX_TIMEOUT_S", "2.5")
    cfg = load_agent_config()
    assert cfg.step_budget == 3 and cfg.sandbox_timeout_s == 2.5
    monkeypatch.setenv("STEP_BUDGET", "zero")
    with pytest.raises(ConfigError):
        load_agent_config()


def test_m4_step_budget_fires_an_escalation():
    looping = [[tool("search_handbook", query="again")]]          # never finishes
    app, deps = make(looping, config=replace(AgentConfig(), step_budget=3))
    final, _ = start(app, deps, "T-3001")
    assert deps.model.calls == 3
    assert final["outcome"] == "escalated"
    assert final["escalation"] == {"reason": "step_budget_exhausted", "steps": 3, "step_budget": 3}
    assert deps.escalations[0]["steps"] == 3                      # state attached to the hand-off
    assert deps.store.writes == []


# ---------------------------------------------------------------- audit format

def test_audit_redacts_policy_numbers_emails_and_free_text():
    r = redact({"policy_number": "HM-20418", "email": "dana.okafor@example.com",
                "reply": "Dear Dana, ...", "name": "Dana Okafor", "query": "HM-5520-1189 notes"})
    assert r["policy_number"] == "HM-***18"
    assert r["email"] == "d***@example.com"
    assert r["reply"].startswith("<text:") and "Dana" not in r["reply"]
    assert r["name"].startswith("<name:")
    assert "5520" not in json.dumps(r)


def test_every_audit_entry_has_the_documented_fields():
    app, deps = make(HAPPY)
    _, config = start(app, deps, "T-3001")
    resume(app, config, {"decision": "approve", "reviewer": "test"})
    for e in deps.audit.entries:
        assert {"ts", "thread_id", "step", "kind", "name", "args", "outcome"} <= set(e)
    assert "HM-20418" not in json.dumps(deps.audit.entries)
