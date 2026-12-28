"""Offline tests for the FastAPI demo. Skipped if demo deps are not installed
(pip install -r demo/requirements.txt). No API calls: the model is faked."""

from __future__ import annotations

import pathlib
import sys

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from demo import app as demo  # noqa: E402
from src.deliverables import RUNS  # noqa: E402
from tests.test_intake_validation import BAD, CONFIG, GOOD_ASK, FakeClient  # noqa: E402

PRIYA = (pathlib.Path(__file__).resolve().parent.parent / "data/emails/1_priya.txt").read_text()


@pytest.fixture
def client_with(request):
    def make(payloads):
        fake = FakeClient(payloads)
        demo.app.dependency_overrides[demo.get_config] = lambda: CONFIG
        demo.app.dependency_overrides[demo.get_client] = lambda: fake
        demo.HISTORY.clear()
        return TestClient(demo.app), fake
    yield make
    demo.app.dependency_overrides.clear()
    demo.HISTORY.clear()


def test_run_returns_intake_trace_and_check(client_with):
    http, fake = client_with([BAD, GOOD_ASK])
    before = sorted(p.name for p in RUNS.iterdir())

    r = http.post("/api/intake", json={"email": PRIYA, "sample": "1_priya.txt",
                                       "prompt_file": "prompts/intake_v1.md"})
    assert r.status_code == 200
    body = r.json()
    assert body["intake"]["next_action"] == "ask"
    assert body["log"]["model_calls"] == 2
    assert body["log"]["attempts"][0]["error_returned_to_model"] is True
    assert body["log"]["prompt_file"] == "prompts/intake_v1.md"
    assert body["check"] == "PASS"
    assert fake.requests[0]["system"].startswith("# Harbourline intake, v1")

    assert sorted(p.name for p in RUNS.iterdir()) == before  # demo never writes runs/
    assert http.get("/api/history").json()[0]["sample"] == "1_priya.txt"


def test_unknown_prompt_file_is_rejected(client_with):
    http, fake = client_with([GOOD_ASK])
    r = http.post("/api/intake", json={"email": "hi", "prompt_file": "../.env"})
    assert r.status_code == 400
    assert fake.requests == []


def test_empty_email_is_rejected(client_with):
    http, _ = client_with([GOOD_ASK])
    assert http.post("/api/intake", json={"email": ""}).status_code == 422


def test_samples_prompts_and_pages(client_with):
    http, _ = client_with([])
    assert len(http.get("/api/samples").json()) == 5
    assert "prompts/intake_v2.md" in http.get("/api/prompts").json()["choices"]
    for path in ("/", "/deliverables", "/history"):
        r = http.get(path)
        assert r.status_code == 200 and "Harbourline pilot" in r.text


def test_deliverables_endpoint_reports_every_item(client_with):
    http, _ = client_with([])
    d = http.get("/api/deliverables").json()
    ids = [i["id"] for i in d["items"]]
    assert ids[:7] == [f"M{n}" for n in range(1, 8)]
    assert len(d["samples"]) == 5
