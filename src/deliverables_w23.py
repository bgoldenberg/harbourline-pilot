"""Week 2 and week 3 deliverables, checked against the files on disk.

Same idea as src/deliverables.py (week 1): read-only, no model calls, every
status computed from committed evidence (runs/, docs/, config, tests, git), so
the demo's Deliverables view cannot drift from the repo. Used by demo/app.py.

Week 2 here is the Harbourline retrieval stand-in in THIS repo. The graded
week-2 hand-in is Filings Copilot (separate repo, hosted demo): see GRADED_W2.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from typing import Any

from src.config import AgentConfig
from src.deliverables import _git
from src.intake import ROOT

RUNS2 = ROOT / "runs" / "week-2"
RUNS3 = ROOT / "runs" / "week-3"
DOCS = ROOT / "docs"
TRACES = ("happy-path", "reject-path", "failed-tool")
GRADED_W2 = {
    "name": "Filings Copilot",
    "url": "https://filings-copilot-delta.vercel.app",
    "repo": "~/AI-Internship/filings-copilot (tags week-2, week-2-v2)",
}


@dataclass
class Item:
    id: str
    section: str
    requirement: str
    status: str          # done | missing | n/a
    evidence: str


def _json(path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _run_tests(paths: list[str]) -> tuple[bool, str]:
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", *paths], cwd=ROOT,
                          capture_output=True, text=True, timeout=600)
    lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
    return proc.returncode == 0, (lines[-1] if lines else "no output")


def _test_names(path) -> list[str]:
    try:
        return re.findall(r"^def (test_\w+)", path.read_text(), flags=re.M)
    except OSError:
        return []


def _base(items: list[Item]) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": (_git("rev-parse", "--short", "HEAD") or "").strip() or None,
        "items": [asdict(i) for i in items],
    }


# ---------------------------------------------------------------------- week 2

def build_week2(run_tests: bool = False) -> dict[str, Any]:
    items: list[Item] = []
    add = lambda *a: items.append(Item(*a))  # noqa: E731

    handbook = ROOT / "data" / "handbook" / "harbourline-handbook.md"
    clauses = re.findall(r"^### Clause (\S+)", handbook.read_text(), flags=re.M) if handbook.exists() else []
    add("W2-1", "Stand-in", "Handbook ingested into clauses with ids",
        "done" if clauses else "missing",
        f"`data/handbook/harbourline-handbook.md`: {len(clauses)} clauses "
        f"({', '.join(clauses[:6])}{'…' if len(clauses) > 6 else ''})")

    conflicts = (_json(ROOT / "data" / "handbook" / "conflicts.json") or {}).get("conflicts", [])
    add("W2-2", "Stand-in", "Known conflicting clauses recorded, not silently resolved",
        "done" if conflicts else "missing",
        "; ".join(f"{'/'.join(c['clause_ids'])}: {c['topic']} ({c['status']})" for c in conflicts)
        or "`data/handbook/conflicts.json` missing")

    probes = sorted(p.name for p in (ROOT / "data" / "probes").glob("*.txt"))
    add("W2-3", "Stand-in", "Probe questions (not covered, conflicting, neighbour)",
        "done" if len(probes) >= 3 else "missing", ", ".join(f"`{p}`" for p in probes))

    acc = _json(RUNS2 / "access-test.json")
    add("W2-4", "Access", "Access test: a customer cannot retrieve another customer's data",
        "done" if acc and acc.get("pass") else "missing",
        (f"`runs/week-2/access-test.json`: retrieval pass={acc['retrieval']['pass']} "
         f"(owners {acc['retrieval']['owners']}), records pass={acc['records']['pass']} "
         f"(`{acc['records']['result'].get('error')}`)") if acc else "run `python scripts/access_test.py`")

    if run_tests:
        ok, line = _run_tests(["tests/test_week2_access.py"])
        add("W2-5", "Access", "Access test passes now (real index, local embedder)",
            "done" if ok else "missing", f"`pytest tests/test_week2_access.py`: {line}")
    else:
        add("W2-5", "Access", "Access test passes now (real index, local embedder)", "n/a",
            "Press **Recheck with tests** to run `tests/test_week2_access.py`.")

    out = _base(items)
    out["graded"] = GRADED_W2
    out["access_test"] = acc
    return out


# ---------------------------------------------------------------------- week 3

def build_week3(run_tests: bool = False) -> dict[str, Any]:
    items: list[Item] = []
    add = lambda *a: items.append(Item(*a))  # noqa: E731
    traces = {name: _json(RUNS3 / f"{name}.json") for name in TRACES}
    tests = _test_names(ROOT / "tests" / "test_week3_gate.py")

    # deliverables
    h = traces["happy-path"]
    add("D1", "Deliverable", "Happy path for HM-20418: pauses at the gate, writes after approve",
        "done" if h and h.get("outcome") == "updated" and h["gate"]["paused_for_approval"]
        and h.get("policy_number") == "HM-20418" and len(h.get("writes", [])) == 1 else "missing",
        (f"`runs/week-3/happy-path.json`: outcome `{h.get('outcome')}`, {len(h.get('writes', []))} write "
         f"with `{(h.get('writes') or [{}])[0].get('approval_id')}`, {h['state'].get('steps')} model steps")
        if h else "missing")
    r = traces["reject-path"]
    add("D2", "Deliverable", "Reject path: reviewer rejects, ticket unchanged",
        "done" if r and r.get("outcome") == "rejected" and not r.get("ticket_changed") else "missing",
        (f"`runs/week-3/reject-path.json`: outcome `{r.get('outcome')}`, "
         f"ticket_changed={r.get('ticket_changed')}, writes={len(r.get('writes', []))}") if r else "missing")
    f = traces["failed-tool"]
    esc = (f or {}).get("escalations") or [{}]
    attempts = esc[0].get("escalation", {}).get("attempts", [])
    add("D3", "Deliverable", "Failed tool: sandbox 503, retry once, escalate, no write",
        "done" if f and f.get("outcome") == "escalated" and not f.get("writes") and len(attempts) == 2
        else "missing",
        (f"`runs/week-3/failed-tool.json`: outcome `{f.get('outcome')}`, attempts "
         f"{[a.get('status') for a in attempts]}, writes={len(f.get('writes', []))}") if f else "missing")
    mem = (DOCS / "memory.md").read_text() if (DOCS / "memory.md").exists() else ""
    add("D4", "Deliverable", "docs/memory.md", "done" if mem else "missing",
        f"{len(mem.splitlines())} lines; sections: "
        + ", ".join(re.findall(r"^## (.+)$", mem, flags=re.M)[:6]))
    aud = (DOCS / "audit-log.md").read_text() if (DOCS / "audit-log.md").exists() else ""
    jsonl = RUNS3 / "audit.jsonl"
    n_lines = len(jsonl.read_text().splitlines()) if jsonl.exists() else 0
    add("D5", "Deliverable", "docs/audit-log.md (+ runs/week-3/audit.jsonl)",
        "done" if aud and n_lines else "missing",
        f"`docs/audit-log.md` {len(aud.splitlines())} lines; `runs/week-3/audit.jsonl` {n_lines} entries")

    # mandatory
    m1 = [t for t in tests if t.startswith("test_m1_")]
    gated = h and h.get("approvals") and h["approvals"][0].get("decision") == "approve"
    add("M1", "Mandatory", "update_ticket returns approval_required without approval_id",
        "done" if m1 and gated else "missing",
        f"{len(m1)} tests ({', '.join(f'`{t}`' for t in m1[:2])}…); the model's schema has no "
        f"approval_id; happy-path approval minted by `{(h or {}).get('approvals', [{}])[0].get('reviewer')}`")
    add("M2", "Mandatory", "Repo credential cannot read a second customer; week-2 access test passes",
        "done" if acc_pass() and any(t.startswith("test_m2_") for t in tests) else "missing",
        f"`runs/week-2/access-test.json` pass={acc_pass()}; "
        f"{sum(t.startswith('test_m2_') for t in tests)} M2 tests")
    m3 = [t for t in tests if t.startswith("test_m3_")]
    add("M3", "Mandatory", "Tool errors returned or handled on an edge, never swallowed",
        "done" if len(m3) >= 3 else "missing", f"{len(m3)} tests: " + ", ".join(f"`{t}`" for t in m3))
    names = {fl.name for fl in fields(AgentConfig)}
    add("M4", "Mandatory", "Step budget in config fires an escalation in a test",
        "done" if "step_budget" in names and "test_m4_step_budget_fires_an_escalation" in tests else "missing",
        f"`AgentConfig.step_budget` (default {AgentConfig.step_budget}, env `STEP_BUDGET`); "
        "`test_m4_step_budget_fires_an_escalation`")
    add("M5", "Mandatory", "memory.md names what the agent refused to remember",
        "done" if "## Refused to remember" in mem else "missing",
        "`docs/memory.md` § Refused to remember" if "## Refused to remember" in mem else "section missing")

    # recommended
    add("R1", "Recommended", "MCP note", "done" if (DOCS / "mcp-note.md").exists() else "missing",
        "`docs/mcp-note.md`")
    add("R2", "Recommended", "Sandbox client timeout in config",
        "done" if "sandbox_timeout_s" in names else "missing",
        f"`AgentConfig.sandbox_timeout_s` (default {AgentConfig.sandbox_timeout_s}s, env `SANDBOX_TIMEOUT_S`)")

    tag = (_git("rev-parse", "--short", "week-3^{commit}") or "").strip()
    add("S1", "Submit", "Tag week-3 exists", "done" if tag else "missing",
        f"`week-3` → `{tag}`" if tag else "no tag yet")

    if run_tests:
        ok, line = _run_tests(["tests/test_week3_gate.py", "tests/test_week2_access.py"])
        add("T", "Tests", "Week 3 + week 2 access tests pass now", "done" if ok else "missing",
            f"`pytest tests/test_week3_gate.py tests/test_week2_access.py`: {line}")
    else:
        add("T", "Tests", "Week 3 + week 2 access tests pass now", "n/a",
            "Press **Recheck with tests** to run them (offline, fake model).")

    out = _base(items)
    out["traces"] = [{"name": n, "outcome": (t or {}).get("outcome"), "recorded_at": (t or {}).get("recorded_at")}
                     for n, t in traces.items()]
    return out


def acc_pass() -> bool:
    acc = _json(RUNS2 / "access-test.json")
    return bool(acc and acc.get("pass"))


def load_trace(name: str) -> dict | None:
    if name not in TRACES:
        return None
    return _json(RUNS3 / f"{name}.json")
