"""POST /ask: no password, one question in, one draft out, a daily limit. No model calls.

The Postgres limit runs only with a throwaway database in TEST_DATABASE_URL.
"""

from __future__ import annotations

import os
import pathlib
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient

from demo import app as demo
from demo import ask, weeks
from src.approvals import MemoryQueue, connect
from src.ask_limit import MemoryLimit, PostgresLimit
from tests.test_week3_gate import CHANGES, ScriptedModel, stub_search, text, tool

ROOT = pathlib.Path(__file__).resolve().parent.parent
PG = os.getenv("TEST_DATABASE_URL", "")
Q = {"question": "My policy is HM-20418. My GP referred me to a dermatologist. Is the visit covered?"}


class DraftingModel(ScriptedModel):
    """Looks up the ticket's policy, searches, then proposes an update to whatever ticket it was given."""

    def __init__(self):
        super().__init__([])
        self.first = ""

    def __call__(self, *, system, messages, tools):
        self.first = messages[0]["content"]
        ticket_id = self.first.split('"ticket_id": "')[1].split('"')[0]
        policy = self.first.split('"policy_number": "')[1].split('"')[0]
        self.turns = [[tool("lookup_policy", policy_number=policy)], [tool("search_handbook", query="referral")],
                      [tool("update_ticket", ticket_id=ticket_id, **CHANGES)]]
        return super().__call__(system=system, messages=messages, tools=tools)


@pytest.fixture
def http(monkeypatch):
    """Hosted settings: demo password on, limit of 3."""
    for k, v in {"DEMO_PASSWORD": "pw", "SESSION_SECRET": "s", "ASK_DAILY_LIMIT": "3"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(ask, "_MEMORY_LIMIT", MemoryLimit())
    monkeypatch.setattr(weeks, "_MEMORY_QUEUE", MemoryQueue())
    client = TestClient(demo.app)
    client.model = DraftingModel()
    demo.app.dependency_overrides[weeks.get_agent_model] = lambda: client.model
    demo.app.dependency_overrides[weeks.get_search_fn] = lambda: stub_search
    yield client
    demo.app.dependency_overrides.clear()


def test_a_question_returns_a_draft_and_saves_nothing(http):
    r = http.post("/ask", json=Q)
    assert r.status_code == 200, r.text
    assert r.json() == {"answer": CHANGES["reply"], "status": "draft_for_review", "clauses": ["4.2a"],
                        "internal_note": CHANGES["internal_note"], "steps": 3, "remaining_today": 2}
    assert '"policy_number": "HM-20418"' in http.model.first and Q["question"] in http.model.first
    assert weeks._MEMORY_QUEUE.list_pending() == []


def test_extra_fields_are_ignored(http):
    assert http.post("/ask", json={**Q, "ticket_id": "T-3001"}).status_code == 200


def test_without_a_policy_number_none_is_made_up(http):
    http.post("/ask", json={"question": "Is physio covered?"})
    assert '"policy_number": ""' in http.model.first


def test_only_ask_is_open(http):
    for path in ("/metrics", "/api/info", "/api/w3/drafts", "/ask/", "/docs"):
        assert http.get(path, follow_redirects=False).status_code in (303, 401), path
    assert http.post("/api/w3/sync/start", json={"ticket_id": "T-3001"}).status_code == 401
    assert http.get("/ask").status_code == 405


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": "   "}, {"question": 5}, {"question": "x" * 4001}])
def test_a_bad_question_is_refused_and_does_not_use_a_slot(http, body):
    assert http.post("/ask", json=body).status_code == 422
    assert http.model.calls == 0 and ask._MEMORY_LIMIT.used == {}


def test_the_daily_limit_stops_the_next_question_before_the_model(http):
    assert [http.post("/ask", json=Q).json()["remaining_today"] for _ in range(3)] == [2, 1, 0]
    calls = http.model.calls
    r = http.post("/ask", json=Q)
    assert r.status_code == 429 and 0 < int(r.headers["Retry-After"]) <= 86400 and http.model.calls == calls


def test_escalated_no_draft_and_failed_runs(http, monkeypatch):
    http.model = ScriptedModel([[text("Nothing to update.")]])
    r = http.post("/ask", json=Q).json()
    assert (r["status"], r["answer"], r["internal_note"]) == ("no_draft", "Nothing to update.", None)
    http.model = ScriptedModel([[tool("search_handbook", query="again")]])
    assert http.post("/ask", json=Q).json()["status"] == "escalated"

    def boom(**_):
        raise RuntimeError("secret detail")
    boom.name = "boom"
    http.model = boom
    r = http.post("/ask", json=Q)
    assert r.status_code == 502 and "secret" not in r.text


@pytest.mark.parametrize("limit", ["0", "-1", "lots"])
def test_a_limit_of_zero_or_a_bad_one_switches_it_off(http, monkeypatch, limit):
    monkeypatch.setenv("ASK_DAILY_LIMIT", limit)
    assert http.post("/ask", json=Q).status_code == 503 and http.model.calls == 0


def test_hosted_it_needs_a_database_for_the_limit(http, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert http.post("/ask", json=Q).status_code == 503 and http.model.calls == 0


def test_if_the_count_cannot_be_read_nothing_runs(http):
    class Down:
        def take(self, limit):
            raise psycopg.OperationalError("host secret-host")
    demo.app.dependency_overrides[ask.get_limit] = Down
    r = http.post("/ask", json=Q)
    assert r.status_code == 503 and "secret-host" not in r.text and http.model.calls == 0


@pytest.mark.skipif(not PG, reason="TEST_DATABASE_URL not set")
def test_postgres_limit_holds_under_simultaneous_requests():
    with connect(PG) as c:
        for _ in range(2):                                   # safe to run twice
            c.execute((ROOT / "db" / "003_ask_usage.sql").read_text())
        c.execute("TRUNCATE ask_usage")
    with ThreadPoolExecutor(10) as ex:
        got = list(ex.map(lambda _: PostgresLimit(PG).take(4), range(10)))
    assert sorted(g for g in got if g is not None) == [0, 1, 2, 3] and got.count(None) == 6
    with connect(PG) as c:
        c.execute("UPDATE ask_usage SET day = day - 1")      # a new day starts again
    assert PostgresLimit(PG).take(4) == 3
