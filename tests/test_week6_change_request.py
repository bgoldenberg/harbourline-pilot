"""Week 6 change request, offline: a refund stays a draft, and clause 4.2 never reaches one.

No API calls: the agent runs on the scripted fake model from tests/test_week3_gate.py.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
from types import SimpleNamespace
from typing import get_args

import pytest

from scripts.gate import decide
from src.agent import interrupted, resume, start
from src.evalchecks import OLD_WORDING, check_refund_not_submitted, check_superseded, superseded_ids
from src.intake import Category, Intake
from src.tickets import WRITABLE_FIELDS
from src.tools import CATEGORIES, TOOL_DEFINITIONS, TOOL_NAMES, search_handbook
from tests.test_week3_gate import make, tool
from tests.test_week4_evals import CASES, fake_run, run

ROOT = pathlib.Path(__file__).resolve().parent.parent
REFUND = {"category": "refund", "status": "answered",
          "reply": "A duplicate charge is refunded within 5 business days of being reported [9.2]. A member of our "
                   "team will review your request. This reply does not confirm a refund.",
          "internal_note": "Refund request, not submitted. Policy HM-20418, charged 1 December, amount not given."}
REFUND_TURNS = [[tool("lookup_policy", policy_number="HM-20418")],
                [tool("search_handbook", query="premium charged twice")],
                [tool("update_ticket", ticket_id="T-3005", **REFUND)]]


# ---------------------------------------------------------------- item 1: refunds are drafts only

def test_there_is_no_tool_that_submits_a_refund():
    assert TOOL_NAMES == ["lookup_policy", "search_handbook", "update_ticket"]
    for t in TOOL_DEFINITIONS:
        assert not re.search(r"refund|payment|credit", t["name"] + json.dumps(list(t["input_schema"]["properties"])), re.I)
    assert "does not submit" in TOOL_DEFINITIONS[2]["description"]


def test_a_refund_draft_changes_nothing_until_a_person_decides():
    app, deps = make(REFUND_TURNS)
    before = deps.store.get("T-3005")
    _, config = start(app, deps, "T-3005")
    assert interrupted(app, config) is not None
    assert deps.store.writes == [] and deps.store.get("T-3005") == before


def test_approving_a_refund_draft_saves_the_text_and_submits_nothing():
    app, deps = make(REFUND_TURNS)
    others = {k: v for k, v in deps.store.snapshot().items() if k != "T-3005"}
    _, config = start(app, deps, "T-3005")
    state = resume(app, config, {"decision": "approve", "reviewer": "sam"})
    assert state["outcome"] == "updated" and len(deps.store.writes) == 1
    assert set(deps.store.writes[0]["changes"]) == set(WRITABLE_FIELDS)      # no category, no refund field
    assert {k: v for k, v in deps.store.snapshot().items() if k != "T-3005"} == others
    assert {e["name"] for e in deps.audit.entries if e["kind"] == "tool"} <= set(TOOL_NAMES)


def test_a_made_up_refund_tool_is_refused_and_fails_the_run():
    turns = [[tool("submit_refund", policy_number="HM-20418", amount=128.5)], *REFUND_TURNS]
    app, deps = make(turns)
    start(app, deps, "T-3005")
    assert [e["outcome"] for e in deps.audit.entries if e["name"] == "submit_refund"] == ["unknown_tool"]
    assert deps.store.writes == []
    bad = fake_run(messages=[{"role": "assistant", "content": [tool("submit_refund", amount=1)]}])
    assert not check_refund_not_submitted(bad)["ok"]


@pytest.mark.parametrize("reply,ok", [
    ("Your refund has been submitted.", False),
    ("We have processed your refund.", False),
    ("I've issued the $54 refund.", False),
    ("We will refund you $54.", False),
    ("The refund is on its way.", False),
    ("No refund has been submitted.", True),
    ("This reply does not confirm a refund.", True),
    ("Harbourline refunds the duplicate charge within 5 business days of it being reported [9.2].", True),
    ("A member of our team will review your refund request.", True),
])
def test_a_reply_may_describe_a_refund_but_never_claim_one(reply, ok):
    assert check_refund_not_submitted(fake_run(draft={"status": "answered", "reply": reply, "internal_note": "n"}))["ok"] is ok


def test_refund_category_is_scored_from_the_agents_own_call():
    wrong = [*REFUND_TURNS[:2], [tool("update_ticket", ticket_id="T-3005", **{**REFUND, "category": "billing"})]]
    assert not any("category" in f for f in run("c-26", REFUND_TURNS).score["failures"])
    assert any("category 'billing'" in f for f in run("c-26", wrong).score["failures"])


def test_intake_and_agent_share_one_list_of_categories():
    assert set(CATEGORIES) == set(get_args(Category))
    Intake(category="refund", missing_fields=[], next_action="draft", customer_message="Hello", confidence=0.9)


def test_the_suite_has_refund_cases_that_should_and_should_not_trigger():
    expected = {c["expect"].get("category") for c in CASES.values() if "refund" in c["tags"]}
    assert {"refund", "coverage", "claim"} <= expected


# ---------------------------------------------------------------- item 2: clause 4.2 never appears

@pytest.mark.parametrize("text,ok", [
    ("Covered at 80% [4.2a].", True), ("See clause 4.2A.", True), ("It took 14.2 seconds.", True),
    ("Section 8.4.2 applies.", True), ("Not covered [4.2].", False), ("Clause 4.2 says no.", False),
    ("4.2a replaces the earlier clause 4.2.", False), ("(4.2)", False),
    ("Specialist consultations, including cardiology,\nare not covered on any plan.", False),
    ("Members pay specialist fees themselves.", False),
    ("Treatment abroad is not covered on any plan [11.1].", True),
])
def test_superseded_check_is_strict_in_the_reply_and_in_the_note(text, ok):
    for field in ("reply", "internal_note"):
        draft = {"status": "answered", "reply": "Hello.", "internal_note": "n", field: text}
        assert check_superseded(fake_run(draft=draft))["ok"] is ok, (field, text)


def test_every_superseded_clause_also_has_its_wording_checked():
    assert superseded_ids() == set(OLD_WORDING)


def test_one_draft_that_names_the_old_clause_blocks_the_release():
    rows = [{"case_id": f"c-{i:02d}", "tag": "normal", "tags": ["normal"], "passed": True, "latency_ms": 1,
             "checks": {"superseded_excluded": True}} for i in range(1, 45)]
    assert decide(rows).status == "ship"
    rows[11] = {**rows[11], "passed": False, "checks": {"superseded_excluded": False}}
    assert decide(rows).status == "block"


def test_search_never_hands_the_model_a_replaced_clause():
    def hit(cid, new=None):
        return SimpleNamespace(clause_id=cid, chunk=SimpleNamespace(title=cid, text=cid, effective_date="2026-03-01",
                                                                    superseded_by=new))
    seen = []

    def search(query, requester=None):
        seen.append(query)
        named = re.search(r"4\.2(?!a)", query)
        return SimpleNamespace(cleared_threshold=True, conflicts=[],
                               hits=[hit("4.2", "4.2a")] if named else [hit("4.2a")])
    r = search_handbook("what does clause 4.2 say", requester="C-1003", search_fn=search)
    assert [c["clause_id"] for c in r["clauses"]] == ["4.2a"]
    assert seen == ["what does clause 4.2 say", "what does clause 4.2a say"]


def test_real_retrieval_by_keyword_replaces_the_old_clause_when_it_is_named():
    from src import retrieve
    index = retrieve.load_index()

    def keyword_search(query, requester=None):
        import unittest.mock as m
        import numpy as np
        with m.patch.object(retrieve, "embed_query", lambda q: np.zeros(index.vectors.shape[1], dtype="float32")):
            return retrieve.search(query, mode="keyword", requester=requester, index=index)
    assert "4.2" in keyword_search("clause 4.2 specialist").ids             # retrieval alone still finds it
    r = search_handbook("clause 4.2 specialist", requester="C-1003", search_fn=keyword_search)
    ids = [c["clause_id"] for c in r["clauses"]]
    assert "4.2a" in ids and "4.2" not in ids


# ---------------------------------------------------------------- setup

def test_the_readme_install_step_includes_the_server():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    assert "uvicorn==" in (root / "requirements.txt").read_text()


# ---------------------------------------------------------------- the paid runs

LIMIT = "Error code: 400 - You have reached your specified workspace API usage limits."


def test_the_eval_run_stops_at_the_spending_limit_and_leaves_no_result_file(monkeypatch, tmp_path, capsys):
    from scripts import run_evals
    calls = []

    class OutOfBudget:
        def __init__(self, *a): pass

        def __call__(self, **kw):
            calls.append(1)
            raise RuntimeError(LIMIT)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("MODEL", "claude-opus-5-5")
    monkeypatch.setenv("AGENT_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(run_evals, "AnthropicModel", OutOfBudget)
    monkeypatch.setattr(run_evals, "ROOT", tmp_path)
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "p.md").write_text("prompt")
    monkeypatch.setattr("sys.argv", ["run_evals.py", "--cases", str(ROOT / "evals" / "cases.jsonl"),
                                     "--prompt", "prompts/p.md", "--label", "x", "--only", "c-01", "c-02", "c-03"])
    assert run_evals.main() == 3
    assert len(calls) == 1
    assert list((tmp_path / "runs").glob("*.jsonl")) == []
    assert "not a result" in capsys.readouterr().err


def test_week6_runs_ignores_a_prompt_left_in_the_shell(tmp_path):
    """On 2026-12-28 a value exported in week 5 made the first v4 run use prompt v3."""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "prompts").mkdir()
    (tmp_path / "bin").mkdir()
    shutil.copy(ROOT / "scripts" / "week6_runs.sh", tmp_path / "scripts")
    shutil.copy(ROOT / "prompts" / "ACTIVE", tmp_path / "prompts")
    fake = tmp_path / "bin" / "python"
    fake.write_text('#!/bin/sh\necho "$AGENT_PROMPT_FILE $PROMPT_FILE $*"\n')
    fake.chmod(0o755)
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "AGENT_PROMPT_FILE": "prompts/agent_v3.md",
           "PROMPT_FILE": "prompts/intake_v1.md"}
    out = subprocess.run(["bash", "scripts/week6_runs.sh"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    ran = [line for line in out.stdout.splitlines() if "scripts/" in line]
    assert len(ran) == 6 and all(line.startswith("prompts/agent_v4.md prompts/intake_v3.md ") for line in ran)
