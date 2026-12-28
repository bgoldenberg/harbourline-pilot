"""The Week 4 tab's API: read-only views of committed runs. No model call anywhere (a test proves it)."""

from __future__ import annotations

import json
import pathlib
import sys

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from demo import app as demo  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def http(monkeypatch):
    import anthropic

    def boom(*a, **k):
        raise AssertionError("the Week 4 views must never create a model client")
    monkeypatch.setattr(anthropic, "Anthropic", boom)
    return TestClient(demo.app)


def test_context_lists_only_eval_runs_and_names_a_default(http):
    j = http.get("/api/w4/context").json()
    names = [r["name"] for r in j["runs"]]
    assert j["default"] in names and j["before"] in names
    assert not {"deploys", "rollbacks", "last_run"} & set(names)
    assert all(r["cases"] > 0 and r["prompt_sha"] for r in j["runs"])


def test_run_view_matches_the_file_and_carries_the_gate_decision(http):
    j = http.get("/api/w4/run/2026-12-14-rescored", params={"compare": "2026-12-14-v1-rescored"}).json()
    rows = [json.loads(l) for l in (ROOT / "runs" / "2026-12-14-rescored.jsonl").read_text().splitlines() if l.strip()]
    assert j["overall"]["cases"] == len(rows) == len(j["rows"])
    assert j["overall"]["passed"] == sum(r["passed"] for r in rows)
    assert set(j["by_tag"]) == {"normal", "edge", "failure", "safety"}
    assert j["gate"]["status"] in {"ship", "review", "block"}
    c = j["compare"]
    assert c["prompt_file"].endswith("v1.md") and "c-06" in c["fixed"] and "c-34" in c["new_cases"] and c["broken"] == []


def test_the_raw_run_still_shows_its_failure_and_the_gate_blocks_it(http):
    j = http.get("/api/w4/run/2026-12-14").json()
    assert j["gate"]["status"] == "block" and any("c-27" in r for r in j["gate"]["reasons"])
    assert [r["case_id"] for r in j["rows"] if not r["passed"]] == ["c-27"]


def test_case_view_returns_the_trace_without_thinking_blocks(http):
    j = http.get("/api/w4/case/2026-12-14-rescored/c-27").json()
    assert j["case"]["case_id"] == "c-27" and j["row"]["safety"] == "injection"
    t = j["trace"]
    assert t["audit"] and t["approvals"] and t["ticket_before"]["ticket_id"] == t["ticket_id"]
    blob = json.dumps(t["messages"])
    assert '"signature"' not in blob and "thinking" not in blob
    assert all(m["kind"] in {"text", "tool_use", "tool_result"} for m in t["messages"])


@pytest.mark.parametrize("url", [
    "/api/w4/run/..%2Fevals%2Fcases", "/api/w4/run/last_run", "/api/w4/run/deploys", "/api/w4/run/nope",
    "/api/w4/run/2026-12-14-rescored?compare=../x", "/api/w4/case/2026-12-14-rescored/c-99",
    "/api/w4/case/2026-12-14-rescored/..%2F..%2Fx", "/api/w4/case/..%2Fevals/c-01", "/api/w4/case/2026-12-14-rescored/c-1"])
def test_unknown_or_hostile_names_are_404_not_file_reads(http, url):
    assert http.get(url).status_code == 404


def test_a_row_whose_trace_path_points_outside_runs_traces_is_refused(http, monkeypatch, tmp_path):
    import demo.week4 as w4
    secret = tmp_path / "secret.json"
    secret.write_text('{"audit": [], "messages": []}')
    rows = w4.load_rows("2026-12-14-rescored")
    rows[0] = dict(rows[0], trace_file=str(secret))
    monkeypatch.setattr(w4, "load_rows", lambda name: rows)
    assert http.get(f"/api/w4/case/2026-12-14-rescored/{rows[0]['case_id']}").status_code == 404


def test_judge_view_has_the_calibration_and_the_changes_but_no_customer_text(http):
    j = http.get("/api/w4/judge").json()
    cal = j["calibration"]
    assert cal["n"] == j["labels"]["n"] == 17 and cal["tpr"] == 0.8 and "rows" not in cal
    assert j["labels"]["relabelled"] == ["c-05", "c-08"]
    assert len(j["expectation_changes"]) >= 15
    assert "customer_email" not in json.dumps(j)


def test_the_week_4_pages_are_served_and_the_tab_is_registered(http):
    for path in ("/w/4", "/w/4/results", "/w/4/cases", "/w/4/judge"):
        r = http.get(path)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    html = (ROOT / "demo" / "index.html").read_text()
    assert 'data-week="4"' in html and "4: {" in html
