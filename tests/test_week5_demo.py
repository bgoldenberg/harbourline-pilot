"""Week 5 pages of the demo: committed documents and the core path trace, read-only. No model calls."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import demo.app as demo
import demo.week5 as w5

http = TestClient(demo.app)


def test_every_mandatory_item_is_met_by_the_committed_files():
    j = http.get("/api/w5/overview").json()
    assert len(j["checklist"]) == 8
    assert [c["text"] for c in j["checklist"] if not c["ok"]] == []
    assert [c["cases"] for c in j["criteria"]] == [["c-13"], ["c-01", "c-06", "c-12", "c-39", "c-40"], ["c-24", "c-25"], []]


def test_the_checklist_notices_a_missing_open_question_and_an_unsent_one(monkeypatch):
    real = w5.read_doc
    monkeypatch.setattr(w5, "read_doc", lambda k: real(k).replace("(Q-7)", "") if k == "status" else real(k))
    assert [c["tab"] for c in w5.checklist() if not c["ok"]] == ["status"]
    monkeypatch.setattr(w5, "read_doc", lambda k: real(k).replace("| open |", "| drafted |", 1) if k == "log" else real(k))
    assert [c["tab"] for c in w5.checklist() if not c["ok"]] == ["log"]


def test_all_documents_are_served_and_nothing_else_is():
    for key in w5.DOCS:
        assert http.get(f"/api/w5/doc/{key}").json()["text"].startswith("# ")
    for bad in ("nope", "..%2F..%2F.env", "docs%2Fclient-log.md"):
        assert http.get(f"/api/w5/doc/{bad}").status_code == 404


def test_core_path_is_the_waiting_run():
    t = http.get("/api/w5/core-path").json()
    assert t["passed"] and t["gate"]["status"] == "awaiting_approval" and t["writes"] == []
    assert t["ticket_before"] == t["ticket_after"] and t["messages"]


def test_the_report_run_exists_and_the_pages_load():
    assert http.get(f"/api/w4/run/{w5.EVAL_RUN}").json()["overall"]["cases"] == 44
    for tab in ("", "/overview", "/brief", "/core", "/status", "/records"):
        assert "Week 5" in http.get(f"/w/5{tab}").text


@pytest.mark.parametrize("path", ["/api/w5/overview", "/api/w5/doc/brief", "/api/w5/core-path"])
def test_week_5_is_behind_the_password_when_one_is_set(monkeypatch, path):
    monkeypatch.setenv("DEMO_PASSWORD", "test-only")
    monkeypatch.setenv("SESSION_SECRET", "test-only-secret")
    assert TestClient(demo.app).get(path).status_code == 401
