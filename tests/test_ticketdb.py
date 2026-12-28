"""ADR 4: saved tickets, and a reviewer who signed in with a code sent to their email.

Needs a throwaway Postgres in TEST_DATABASE_URL, because the point is that the claim and
the ticket write commit together. Neon Auth is a stub. No model calls.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from demo import app as demo  # noqa: E402
from demo import reviewer, weeks  # noqa: E402
from src.approvals import PostgresQueue, connect  # noqa: E402
from tests.test_week3_gate import HAPPY, ScriptedModel, stub_search  # noqa: E402

PG = os.getenv("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not PG, reason="TEST_DATABASE_URL not set")
ANA, BO = "ana@example.com", "bo@example.com"


def sql(q, *args):
    with connect(PG) as c:
        cur = c.execute(q, args or None)
        return cur.fetchall() if cur.description else None


@pytest.fixture(autouse=True)
def app(monkeypatch):
    for f in ("001_approvals.sql", "002_tickets_and_reviewers.sql"):
        sql((ROOT / "db" / f).read_text())
    sql("TRUNCATE approvals, tickets, ticket_events, reviewers")
    sql((ROOT / "db" / "002_tickets_and_reviewers.sql").read_text())         # seeds again; also proves it is re-runnable
    sql("INSERT INTO reviewers (email, name) VALUES (%s, 'Ana'), (%s, 'Bo')", ANA, BO)
    monkeypatch.setenv("DATABASE_URL", PG)
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    monkeypatch.setenv("NEON_AUTH_BASE_URL", "https://auth.test/neondb/auth")
    o = demo.app.dependency_overrides
    o[weeks.get_agent_model] = lambda: ScriptedModel(HAPPY)
    o[weeks.get_search_fn] = lambda: stub_search
    o[weeks.get_queue] = lambda: PostgresQueue(PG)
    yield
    o.clear()


@pytest.fixture
def auth(monkeypatch):
    """Neon Auth stand-in: the code 123456 is right for whoever asked for one."""
    calls = []

    def post(url, json, headers, timeout):
        calls.append((url.rsplit("/auth", 1)[1], json, headers["Origin"]))
        req = httpx.Request("POST", url)
        if url.endswith("/sign-in/email-otp"):
            if json["otp"] != "123456":
                return httpx.Response(400, json={"code": "INVALID_OTP"}, request=req)
            return httpx.Response(200, json={"token": "t", "user": {"email": json["email"]}}, request=req)
        return httpx.Response(200, json={"success": True}, request=req)
    monkeypatch.setattr(reviewer.httpx, "post", post)
    return calls


def client(email=None):
    c = TestClient(demo.app)
    if email:
        c.cookies.set(reviewer.COOKIE, reviewer.issue(email))
    return c


def begin(c, ticket_id="T-3001"):
    r = c.post("/api/w3/sync/start", json={"ticket_id": ticket_id, "practice": False})
    assert r.status_code == 200, r.text
    return r.json()["draft_id"]


def decide(c, draft_id, decision="approve", **kw):
    return c.post("/api/w3/sync/decide", json={"draft_id": draft_id, "decision": decision, **kw})


def ticket(ticket_id="T-3001"):
    return sql("SELECT * FROM tickets WHERE ticket_id = %s", ticket_id)[0]


def approval(draft_id):
    return sql("SELECT * FROM approvals WHERE id = %s", draft_id)[0]


# ---------------------------------------------------------------- saved tickets

def test_seed_matches_the_ticket_file():
    want = {t["ticket_id"]: t for t in json.loads((ROOT / "data/tickets/tickets.json").read_text())["tickets"]}
    got = {t["ticket_id"]: t for t in client(ANA).get("/api/w3/tickets").json()}
    assert got == {k: {f: t.get(f) for f in got[k]} for k, t in want.items()}


def test_approval_changes_the_saved_ticket_and_names_the_signed_in_reviewer():
    ana = client(ANA)
    draft = begin(ana)
    assert ticket()["status"] == "open"                                       # drafting wrote nothing
    v = decide(ana, draft, reviewer="Somebody Else").json()                   # the typed name is ignored
    t, a = ticket(), approval(draft)
    assert v["outcome"] == "updated" and t["status"] == "answered" and t["reply"] and t["version"] == 2
    assert t["approval_id"] == a["approval_id"] and a["reviewer"] == ANA
    assert a["status"] == "written" and a["practice"] is False
    e = sql("SELECT * FROM ticket_events")
    assert [(x["kind"], x["actor"], x["approval_id"], x["version"]) for x in e] == [
        ("written", ANA, a["approval_id"], 2)]


def test_reject_leaves_the_ticket_alone():
    ana = client(ANA)
    draft = begin(ana)
    assert decide(ana, draft, "reject").json()["outcome"] == "rejected"
    assert ticket()["version"] == 1 and approval(draft)["status"] == "rejected"


def test_simultaneous_decisions_on_one_draft_write_once():
    draft = begin(client(ANA))
    with ThreadPoolExecutor(6) as ex:
        codes = list(ex.map(lambda i: decide(client([ANA, BO][i % 2]), draft).status_code, range(6)))
    assert sorted(codes) == [200] + [409] * 5
    assert ticket()["version"] == 2 and len(sql("SELECT 1 FROM ticket_events")) == 1


def test_two_drafts_for_one_ticket_only_one_can_be_applied():
    drafts = [begin(client(ANA)), begin(client(BO))]
    with ThreadPoolExecutor(2) as ex:
        codes = list(ex.map(lambda d: decide(client(ANA), d).status_code, drafts))
    assert sorted(codes) == [200, 409] and ticket()["version"] == 2
    # The loser's claim was undone with its write, and it is no longer offered.
    assert sorted(approval(d)["status"] for d in drafts) == ["pending", "written"]
    assert client(ANA).get("/api/w3/drafts").json() == []


def test_a_failed_write_undoes_the_claim(monkeypatch):
    ana = client(ANA)
    draft = begin(ana)
    real = weeks.PostgresTicketStore._apply

    def boom(self, *a):
        real(self, *a)
        raise RuntimeError("connection lost")
    monkeypatch.setattr(weeks.PostgresTicketStore, "_apply", boom)
    assert decide(ana, draft).status_code == 422
    assert ticket()["version"] == 1 and approval(draft)["status"] == "pending"
    monkeypatch.undo()


def test_an_invalid_edit_writes_nothing_and_keeps_the_draft():
    ana = client(ANA)
    draft = begin(ana)
    assert decide(ana, draft, "edit", edits={"status": "nonsense"}).status_code == 422
    assert ticket()["version"] == 1 and approval(draft)["status"] == "pending"
    assert decide(ana, draft).status_code == 200


def test_reopen_and_own_ticket():
    ana = client(ANA)
    decide(ana, begin(ana))
    r = ana.post("/api/w3/sync/start", json={"ticket_id": "T-3001", "practice": False})
    assert r.status_code == 409 and "reopen" in r.json()["detail"]
    assert ana.post("/api/w3/tickets/T-3001/reopen").status_code == 200
    assert ana.post("/api/w3/tickets/T-3001/reopen").status_code == 409
    t = ticket()
    assert (t["status"], t["reply"], t["version"]) == ("open", None, 3)
    custom = {"subject": "Leak", "body": "Water under the sink", "policy_number": "HM-20418"}
    v = ana.post("/api/w3/sync/start", json={"custom": custom, "practice": False}).json()
    assert ticket(v["ticket_id"])["subject"] == "Leak"


# ---------------------------------------------------------------- who may do what

def test_visitors_practise_but_cannot_touch_saved_tickets():
    draft, visitor = begin(client(ANA)), client()
    for r in (visitor.post("/api/w3/sync/start", json={"ticket_id": "T-3001", "practice": False}),
              visitor.get("/api/w3/tickets"), visitor.post("/api/w3/tickets/T-3001/reopen"),
              visitor.get(f"/api/w3/drafts/{draft}"), decide(visitor, draft, reviewer=ANA)):
        assert r.status_code == 403, r.url
    assert visitor.get("/api/w3/drafts").json() == []
    own = visitor.post("/api/w3/sync/start", json={"ticket_id": "T-3001"}).json()["draft_id"]
    assert decide(visitor, own, reviewer="visitor").json()["outcome"] == "updated"
    assert approval(own)["practice"] is True and ticket()["version"] == 1
    assert approval(draft)["status"] == "pending"


def test_sign_in_with_a_code(auth):
    c = client()
    assert c.get("/api/reviewer").json() == {"available": True, "me": None}
    c.post("/api/reviewer/code", json={"email": " Ana@Example.com "}, headers={"Origin": "https://demo.test"})
    assert auth == [("/email-otp/send-verification-otp", {"email": ANA, "type": "sign-in"}, "https://demo.test")]
    assert c.post("/api/reviewer/sign-in", json={"email": ANA, "code": "000000"}).status_code == 400
    r = c.post("/api/reviewer/sign-in", json={"email": ANA, "code": "123456"})
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
    assert c.get("/api/reviewer").json()["me"] == {"email": ANA, "name": "Ana"}
    c.post("/api/reviewer/sign-out")
    assert c.get("/api/reviewer").json()["me"] is None


def test_someone_not_on_the_list_gets_no_code_and_no_session(auth):
    c, eve = client(), "eve@example.com"
    known = c.post("/api/reviewer/code", json={"email": ANA}).json()
    assert c.post("/api/reviewer/code", json={"email": eve}).json() == known
    assert c.post("/api/reviewer/sign-in", json={"email": eve, "code": "123456"}).status_code == 400
    assert all(body["email"] == ANA for _, body, _ in auth)


def test_removing_a_reviewer_ends_their_session_at_once():
    ana = client(ANA)
    draft = begin(ana)
    sql("UPDATE reviewers SET active = false WHERE email = %s", ANA)
    assert decide(ana, draft).status_code == 403 and ticket()["version"] == 1


def test_forged_expired_and_unkeyed_cookies_are_refused(monkeypatch):
    good = reviewer.issue(ANA)
    assert reviewer._email_from(good) == ANA
    for bad in (None, "", "x", good[:-1] + ("0" if good[-1] != "0" else "1"),
                reviewer.issue(BO).split(".")[0] + "." + good.split(".", 1)[1],
                reviewer.issue(ANA, now=1)):
        assert reviewer._email_from(bad) is None
    # With no SESSION_SECRET there is no key made from the shared password: sign-in is simply off.
    monkeypatch.delenv("SESSION_SECRET")
    monkeypatch.setenv("DEMO_PASSWORD", "shared")
    assert reviewer._email_from(good) is None and not reviewer.available()
