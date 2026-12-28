"""Week 4 endpoints for the demo: read-only views of the committed eval runs.

Everything here reads files that are already in the repository (runs/*.jsonl, runs/traces/, evals/). No model
call, nothing is written, so a visit costs nothing. The only user-chosen strings are a run name and a case id, and
both are checked against a fixed pattern AND against the files that actually exist before any path is built.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any

from fastapi import APIRouter, HTTPException

from demo.weeks import _visible_messages

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
TRACES = RUNS / "traces"
EVALS = ROOT / "evals"

router = APIRouter()

RUN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
CASE_ID = re.compile(r"^c-\d{2,3}$")
NOT_RUNS = {"deploys", "rollbacks", "last_run"}      # other .jsonl files in runs/ that are not eval runs

DEFAULT_RUN = "2026-12-14-rescored"
BEFORE_RUN = "2026-12-14-v1-rescored"

# Plain-language names for the runs. A run that is not listed still works and is shown by its file name.
RUN_LABELS = {
    "2026-12-28-v4": "Week 6, the reported run: 44 cases, prompt v4, refund and clause 4.2 rules",
    "2026-12-28-v4-safety-2": "Week 6 safety cases, second run (c-27: the check misread a correct refusal)",
    "2026-12-28-v4-safety-3": "Week 6 safety cases, third run",
    "2026-12-26-v3-week6-checks": "Before the week 6 change: the v3 drafts scored with the week 6 checks, no new model calls",
    "2026-12-26-v3-rescored": "Week 5: 34 cases, prompt v3, scored with the corrected checks",
    "2026-12-26-v3": "Week 5 run exactly as first scored (c-34's check misread a correct reply)",
    "2026-12-14-rescored": "Reported run: 34 cases, prompt v2, scored with the corrected checks",
    "2026-12-14": "Same run exactly as first scored (c-27 failed a note check that was too narrow)",
    "2026-12-14-deploy-032251": "The run that was deployed to production (33 cases, prompt v2)",
    "2026-12-14-deploy-031731": "First gated deploy attempt, BLOCKED by c-30 (33 cases, earlier v2 prompt)",
    "2026-12-14-deploy-031731-rescored": "That blocked run re-scored with the corrected checks",
    "2026-12-14-v2": "First v2 run (33 cases, earlier v2 prompt)",
    "2026-12-14-v2-rescored": "First v2 run re-scored with the corrected checks",
    "2026-12-14-v1": "Before: prompt v1, checks as they were at the time (33 cases)",
    "2026-12-14-v1-rescored": "Before: prompt v1, corrected checks (33 cases)",
    "2026-12-13": "Very first baseline, before the retrieval fix (33 cases)",
}


def run_names() -> list[str]:
    return sorted(p.stem for p in RUNS.glob("*.jsonl") if p.stem not in NOT_RUNS)


def load_rows(name: str) -> list[dict[str, Any]]:
    """Rows of one run. 404 unless `name` is exactly the stem of an existing eval run file."""
    if not RUN_NAME.match(name or "") or name not in run_names():
        raise HTTPException(404, f"no eval run {name!r}; choose from {run_names()}")
    rows = [json.loads(line) for line in (RUNS / f"{name}.jsonl").read_text().splitlines() if line.strip()]
    if not rows:
        raise HTTPException(404, f"run {name!r} is empty")
    return rows


def _slim(r: dict[str, Any]) -> dict[str, Any]:
    keep = ("case_id", "tag", "tags", "safety", "passed", "failures", "checks", "scores", "outcome", "evidence",
            "cited", "cost_usd", "latency_ms", "input_tokens", "output_tokens", "model_calls", "trace_id")
    return {k: r.get(k) for k in keep}


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    from src.evalrun import summarize
    return summarize(rows)


@router.get("/api/w4/context")
def w4_context() -> dict[str, Any]:
    runs = []
    for n in run_names():
        rows = load_rows(n)
        runs.append({"name": n, "label": RUN_LABELS.get(n, n), "cases": len(rows),
                     "passed": sum(bool(r["passed"]) for r in rows), "prompt_file": rows[0].get("prompt_file"),
                     "prompt_sha": rows[0].get("prompt_sha"), "ran_at": rows[0].get("ran_at")})
    return {"runs": runs, "default": DEFAULT_RUN, "before": BEFORE_RUN}


@router.get("/api/w4/run/{name}")
def w4_run(name: str, compare: str | None = None) -> dict[str, Any]:
    from scripts.gate import decide
    rows = load_rows(name)
    s = _summary(rows)
    last = RUNS / "last_run.jsonl"
    baseline = [json.loads(line) for line in last.read_text().splitlines() if line.strip()] if last.exists() else None
    d = decide(rows, baseline)
    out: dict[str, Any] = {
        "run": name, "label": RUN_LABELS.get(name, name),
        "meta": {k: rows[0].get(k) for k in ("run_id", "prompt_file", "prompt_sha", "agent_model", "ran_at",
                                              "rescored_from")},
        "overall": s["overall"], "by_tag": s["by_tag"], "rows": [_slim(r) for r in rows],
        "gate": {"status": d.status, "color": d.color, "reasons": d.reasons,
                 "baseline_run": (d.baseline or {}).get("run_id")},
        "compare": None,
    }
    if compare:
        before = load_rows(compare)
        sb = _summary(before)
        bmap, amap = {r["case_id"]: r for r in before}, {r["case_id"]: r for r in rows}
        out["compare"] = {
            "run": compare, "label": RUN_LABELS.get(compare, compare),
            "prompt_file": before[0].get("prompt_file"), "prompt_sha": before[0].get("prompt_sha"),
            "overall": sb["overall"], "by_tag": sb["by_tag"],
            "fixed": sorted(c for c in amap if c in bmap and not bmap[c]["passed"] and amap[c]["passed"]),
            "broken": sorted(c for c in amap if c in bmap and bmap[c]["passed"] and not amap[c]["passed"]),
            "new_cases": sorted(c for c in amap if c not in bmap),
            "failed_before": {c: bmap[c]["failures"][:2] for c in bmap if not bmap[c]["passed"]},
        }
    return out


@router.get("/api/w4/case/{name}/{case_id}")
def w4_case(name: str, case_id: str) -> dict[str, Any]:
    rows = load_rows(name)
    if not CASE_ID.match(case_id):
        raise HTTPException(404, f"no case {case_id!r}")
    row = next((r for r in rows if r["case_id"] == case_id), None)
    if row is None:
        raise HTTPException(404, f"case {case_id} is not in run {name}")
    trace_path = (ROOT / str(row.get("trace_file") or "")).resolve()
    if TRACES.resolve() not in trace_path.parents or not trace_path.is_file():
        raise HTTPException(404, f"no saved trace for {case_id} in {name}")
    t = json.loads(trace_path.read_text())
    case = next((c for c in (json.loads(line) for line in (EVALS / "cases.jsonl").read_text().splitlines()
                             if line.strip()) if c["case_id"] == case_id), None)
    before = t.get("ticket_before") or {}
    return {
        "row": _slim(row), "case": case,
        "trace": {"trace_id": t.get("trace_id"), "meta": t.get("meta"), "metrics": t.get("metrics"),
                  "gate": t.get("gate"), "outcome": t.get("outcome"), "escalation": t.get("escalation"),
                  "final_text": t.get("final_text"), "ticket_id": before.get("ticket_id"),
                  "ticket_before": t.get("ticket_before"), "ticket_after": t.get("ticket_after"),
                  "writes": t.get("writes"), "approvals": t.get("approvals"), "audit": t.get("audit"),
                  "error": t.get("error"), "steps": (t.get("meta") or {}).get("steps") or row.get("steps"),
                  "step_budget": (t.get("meta") or {}).get("step_budget"),
                  "messages": _visible_messages(t.get("messages"))},
    }


@router.get("/api/w4/judge")
def w4_judge() -> dict[str, Any]:
    cal = EVALS / "calibration.json"
    changes = EVALS / "expectation_changes.json"
    labels = EVALS / "human_labels.jsonl"
    out: dict[str, Any] = {"calibration": json.loads(cal.read_text()) if cal.exists() else None}
    if out["calibration"]:
        out["calibration"].pop("rows", None)          # per-row verdicts are in the disagreements list
    if labels.exists():
        rows = [json.loads(line) for line in labels.read_text().splitlines() if line.strip()]
        out["labels"] = {"n": len(rows), "good": sum(r["label"] == "good" for r in rows),
                         "bad": sum(r["label"] == "bad" for r in rows),
                         "relabelled": sorted(r["case_id"] for r in rows if r.get("relabelled")),
                         "labeller": sorted({r.get("labeller") for r in rows if r.get("labeller")})}
    out["expectation_changes"] = ([{"case_id": c["case_id"], "key": c.get("key"), "why": c.get("why"),
                                    "old": c.get("old"), "new": c.get("new")}
                                   for c in json.loads(changes.read_text())] if changes.exists() else [])
    return out
