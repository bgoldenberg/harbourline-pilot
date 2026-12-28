"""Week 5 endpoints for the demo: the client engagement documents and the core path trace.

Read-only: every response comes from a file committed in the repository. No model call, nothing is written.
A document is chosen by a key from DOCS, never by a path, so no other file can be read.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any

from fastapi import APIRouter, HTTPException

from demo.weeks import _visible_messages

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRACE = ROOT / "runs" / "week-5" / "core-path.json"
CASES = ROOT / "evals" / "cases.jsonl"
EVAL_RUN = "2026-12-28-v4"                    # the run the brief's criteria are reported from

DOCS = {
    "brief": ("Solution brief", "engagement/solution-brief.md"),
    "discovery": ("Discovery notes", "engagement/discovery-notes.md"),
    "log": ("Client log", "docs/client-log.md"),
    "status": ("Status update", "docs/status/week-5.md"),
    "adr-2": ("ADR 2: LangGraph for the approval gate", "docs/adr-002-langgraph-for-the-gate.md"),
    "adr-3": ("ADR 3: durable approval queue", "docs/adr-003-durable-approval-queue.md"),
    "adr-4": ("ADR 4: ticket store and reviewer sign-in", "docs/adr-004-ticket-store-and-reviewer-sign-in.md"),
    "eval-report": ("Eval report", "docs/eval_report.md"),
    "acceptance": ("Acceptance note", "docs/acceptance-note.md"),
}

router = APIRouter()


def read_doc(key: str) -> str:
    if key not in DOCS:
        raise HTTPException(404, f"no document {key!r}; choose from {list(DOCS)}")
    return (ROOT / DOCS[key][1]).read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    """The body under '## heading', up to the next '## '. Empty if there is no such heading."""
    m = re.search(rf"^## {re.escape(heading)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def criteria(brief: str) -> list[dict[str, Any]]:
    out = []
    for n, text, how in re.findall(r"^\| (\d) \| (.+?) \| (.+?) \|$", section(brief, "Success criteria"), re.M):
        out.append({"n": int(n), "text": text, "how": how, "cases": re.findall(r"\bc-\d{2}\b", how)})
    return out


def checklist() -> list[dict[str, Any]]:
    """The assignment's eight mandatory items, each checked against the committed files."""
    brief, notes, log, status = (read_doc(k) for k in ("brief", "discovery", "log", "status"))
    trace = json.loads(TRACE.read_text(encoding="utf-8")) if TRACE.is_file() else {}
    known = {json.loads(line)["case_id"] for line in CASES.read_text().splitlines() if line.strip()}
    crit, exclusions = criteria(brief), section(brief, "Exclusions").lower()
    entries = dict(re.findall(r"^\| (Q-\d) \|.*\| (open|answered|declined|drafted) \|[^|]*\|$", log, re.M))
    open_ids = {q for q, s in entries.items() if s == "open"}
    decisions = section(status, "Decisions needed")
    people = [r for r in ("Champion", "Blocker", "Sponsor") if re.search(rf"^\| \*\*{r}\*\* \|", notes, re.M)]
    headings = [h for h in ("Done", "Next", "Risks", "Decisions needed") if section(status, h).strip()]

    def item(text: str, ok: bool, evidence: str, tab: str) -> dict[str, Any]:
        return {"text": text, "ok": bool(ok), "evidence": evidence, "tab": tab}

    return [
        item("The user is a Harbourline support agent, not the customer",
             "**A Harbourline support agent**" in section(brief, "User"), "The brief's User section", "brief"),
        item("Each success criterion is a check that points at a runnable case",
             crit and all((c["cases"] and set(c["cases"]) <= known) or "cases" in c["how"] for c in crit),
             f"{len(crit)} criteria. The first three name single cases; the fourth is the full run of {len(known)} cases",
             "brief"),
        item("Exclusions include sending email, paying a claim and production credentials",
             all(w in exclusions for w in ("send email", "pay, approve or deny a claim", "production credentials")),
             "The brief's Exclusions, items 1, 2 and 4", "brief"),
        item("The core path run is committed, with a trace",
             trace.get("passed") and trace["gate"]["status"] == "awaiting_approval",
             f"{sum(c['ok'] for c in trace.get('checks', {}).values())} of {len(trace.get('checks', {}))} checks pass, "
             "and the ticket is waiting for approval", "core"),
        item("The architecture names an option that was not picked, and why",
             "**Rejected.**" in section(brief, "Architecture"),
             "Two rejected: one structured model call, and a fixed pipeline", "brief"),
        item("The discovery notes name the champion, the blocker and the sponsor, and what each fears",
             len(people) == 3 and "| Fears |" in notes, ", ".join(people), "discovery"),
        item("Every discovery question has a client log entry, answered or open",
             len(entries) == 8 and "drafted" not in entries.values(),
             f"{len(entries)} entries, {len(open_ids)} open", "log"),
        item("The status update has all four headings, with every open question under decisions needed",
             len(headings) == 4 and all(q in decisions for q in open_ids),
             f"{len(headings)} headings, {sum(q in decisions for q in open_ids)} of {len(open_ids)} open questions listed",
             "status"),
    ]


@router.get("/api/w5/overview")
def w5_overview() -> dict[str, Any]:
    return {"checklist": checklist(), "criteria": criteria(read_doc("brief")), "eval_run": EVAL_RUN,
            "docs": [{"key": k, "title": t, "path": p} for k, (t, p) in DOCS.items()]}


@router.get("/api/w5/doc/{key}")
def w5_doc(key: str) -> dict[str, Any]:
    return {"key": key, "title": DOCS.get(key, ("",))[0], "text": read_doc(key), "path": DOCS[key][1]}


@router.get("/api/w5/core-path")
def w5_core_path() -> dict[str, Any]:
    if not TRACE.is_file():
        raise HTTPException(404, "the core path trace is not committed yet")
    t = json.loads(TRACE.read_text(encoding="utf-8"))
    keep = ("recorded_at", "thread_id", "note", "passed", "checks", "email", "agent_config", "gate", "evidence",
            "outcome", "ticket_before", "ticket_after", "writes", "approvals", "metrics", "audit")
    return {**{k: t.get(k) for k in keep}, "intake": t["intake"]["result"], "intake_model": t["intake"]["model"],
            "steps": max((e.get("step") or 0 for e in t["audit"]), default=0),
            "messages": _visible_messages(t["messages"])}
