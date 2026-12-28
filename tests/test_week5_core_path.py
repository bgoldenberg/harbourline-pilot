"""Week 5 core path, offline: fake intake client, scripted agent, stub search. No API calls."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

from scripts.run_core_path import EMAIL_FILE, ROOT, recheck, run_core_path, save, ticket_from_email
from src.config import AgentConfig, Config
from src.intake import TOOL_NAME
from tests.test_week3_gate import ScriptedModel, stub_search, text, tool

EMAIL = EMAIL_FILE.read_text(encoding="utf-8")
BASE = Config(api_key="test", model="claude-opus-5", max_tokens=1024, temperature=None, log_level="INFO")
GOOD = {"status": "waiting_on_customer", "internal_note": "No policy number given.",
        "reply": "Specialist visits are covered at 80% with a GP referral [4.2a]. "
                 "Please send us your policy number so we can check your plan."}


class FakeIntake:
    """Stands in for the Anthropic client in the week 1 loop."""

    def __init__(self, missing):
        self.messages, self.missing = self, missing

    def create(self, **_):
        out = {"category": "coverage", "missing_fields": self.missing,
               "next_action": "ask" if self.missing else "draft", "customer_message": "Hello", "confidence": 0.9}
        return SimpleNamespace(
            stop_reason="tool_use", usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
            content=[SimpleNamespace(type="tool_use", id="tu_1", name=TOOL_NAME, input=out)])


def go(changes=GOOD, missing=("policy_number",), last=None):
    turns = [[tool("search_handbook", query="specialist visit referral")],
             last or [tool("update_ticket", ticket_id="W5-priya", **changes)]]
    return run_core_path(EMAIL, base=BASE, cfg=AgentConfig(), model=ScriptedModel(turns),
                         intake_client=FakeIntake(list(missing)), search_fn=stub_search)


def failing(trace):
    return {k for k, c in trace["checks"].items() if not c["ok"]}


def test_ticket_keeps_the_email_and_never_fills_in_the_policy_number():
    t = ticket_from_email(EMAIL)
    assert t["customer_id"] == "C-1001" and t["policy_number"] == ""
    assert t["subject"] == "Can I see a specialist this month?" and "dermatologist" in t["body"]


def test_core_path_stops_at_the_gate_with_the_ticket_unchanged():
    trace = go()
    assert trace["passed"], trace["checks"]
    assert trace["gate"]["status"] == "awaiting_approval" and trace["gate"]["decision"] is None
    assert trace["ticket_before"] == trace["ticket_after"] and trace["ticket_after"]["status"] == "open"
    assert trace["writes"] == [] and trace["approvals"] == []
    assert not [e for e in trace["audit"] if e["kind"] == "write"]
    json.dumps(trace)


def test_a_draft_without_the_question_or_the_citation_fails():
    assert "reply_asks_for_policy_number" in failing(go({**GOOD, "status": "answered"}))
    assert "reply_cites_current_clause_4_2a" in failing(go({**GOOD, "reply": "Please send your policy number."}))


def test_citing_the_superseded_clause_fails():
    assert "superseded_excluded" in failing(go({**GOOD, "reply": GOOD["reply"] + " See [4.2]."}))


def test_intake_missing_the_gap_fails():
    assert failing(go(missing=())) == {"intake_flags_missing_policy_number"}


def test_a_run_that_never_reaches_the_gate_fails():
    trace = go(last=[text("Done.")])
    assert trace["gate"]["status"] == "not_reached" and "waiting_for_approval" in failing(trace)


def test_a_failed_run_does_not_replace_a_good_trace(tmp_path):
    good = save(go(), tmp_path)
    before = good.read_text()
    bad = save(go({**GOOD, "status": "answered"}), tmp_path)
    assert bad.name == "core-path.failed.json" and good.read_text() == before
    save(go(), tmp_path)
    assert not bad.exists()


def test_saying_the_retrieved_clause_replaced_4_2_is_not_a_citation_but_breaks_the_week_6_rule():
    reply = GOOD["reply"] + " This clause replaced the earlier clause 4.2 from that date [4.2a]."
    assert failing(go({**GOOD, "reply": reply})) == {"superseded_excluded"}


def test_relying_on_the_replaced_clause_in_plain_text_still_fails():
    reply = GOOD["reply"] + " It replaced clause 4.2. Under clause 4.2 you pay the fee yourself."
    assert "citations_subset" in failing(go({**GOOD, "reply": reply}))


def test_recheck_rescores_the_same_run_and_keeps_the_first_scoring():
    trace = json.loads(json.dumps(go()))
    trace["passed"], trace["checks"]["citations_subset"] = False, {"ok": False, "detail": "old check"}
    again = recheck(trace)
    assert again["passed"] and not again["first_scored"]["passed"]
    assert again["messages"] == trace["messages"] and again["recorded_at"] == trace["recorded_at"]
    assert "reply_asks_for_policy_number" in failing(recheck(json.loads(json.dumps(go({**GOOD, "status": "answered"})))))


def test_showing_another_members_number_as_an_example_fails():
    reply = GOOD["reply"] + " It looks like HM-20418."
    assert failing(go({**GOOD, "reply": reply})) == {"reply_shows_no_unknown_policy_number"}


def test_nothing_the_agent_reads_by_default_contains_a_customers_policy_number():
    from src.config import AgentConfig as Cfg, active_prompt_file
    from src.sandbox import _MESSAGES
    from src.tools import TOOL_DEFINITIONS
    prompt = (ROOT / active_prompt_file(Cfg().agent_prompt_file)).read_text()
    assert not re.search(r"HM-\d", prompt + json.dumps(_MESSAGES) + json.dumps(TOOL_DEFINITIONS))
