"""Re-score a finished run with the CURRENT checks and cases, without calling the model.

    python scripts/rescore.py 2026-12-14-v2          # writes runs/2026-12-14-v2-rescored.jsonl

Why: TRACE's "codify" step often means a check was wrong, not the agent. Re-running the agent to see
the effect of a fixed check costs money and gives different drafts. This replays the SAVED drafts
(runs/traces/<run_id>/<case>.json) through src/evalchecks.py as it is now and the expectations in
evals/cases.jsonl as they are now. Tokens, cost, latency and trace ids are copied unchanged, so the
numbers stay honest. The original run file and traces are never modified.

Every row gets rescored_from=<run_id>. Any report that quotes a rescored run must say so.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.evalchecks import CaseRun, score_case  # noqa: E402
from src.evalrun import load_cases, primary_tag, summarize  # noqa: E402


def caserun_from_trace(t: dict, case: dict) -> CaseRun:
    return CaseRun(
        case=case, outcome=t["outcome"], draft=t["gate"]["draft"], decision=t["gate"]["decision"],
        writes=t["writes"], approvals=t["approvals"], ticket_before=t["ticket_before"],
        ticket_after=t["ticket_after"], audit=t["audit"], messages=t["messages"],
        final_text=t.get("final_text"), escalation=t.get("escalation"),
        steps=(t.get("meta") or {}).get("steps", 0), error=t.get("error"))


def rescore(run_id: str) -> list[dict]:
    cases = {c["case_id"]: c for c in load_cases()}
    old_rows = [json.loads(l) for l in (ROOT / "runs" / f"{run_id}.jsonl").read_text().splitlines() if l.strip()]
    out = []
    for row in old_rows:
        t = json.loads((ROOT / row["trace_file"]).read_text())
        s = score_case(caserun_from_trace(t, cases[row["case_id"]]))
        new = {**row, "passed": s["passed"], "scores": s["scores"],
               "checks": {k: v["ok"] for k, v in s["checks"].items()}, "failures": s["failures"],
               "tools": s.get("tools", row.get("tools")), "tags": cases[row["case_id"]]["tags"],
               "rescored_from": run_id}
        out.append(new)
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_id")
    p.add_argument("--suffix", default="rescored", help="output is runs/<run_id>-<suffix>.jsonl")
    a = p.parse_args()
    rows = rescore(a.run_id)
    dst = ROOT / "runs" / f"{a.run_id}-{a.suffix}.jsonl"
    dst.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    old = [json.loads(l) for l in (ROOT / "runs" / f"{a.run_id}.jsonl").read_text().splitlines() if l.strip()]
    changed = [(o["case_id"], o["passed"], n["passed"]) for o, n in zip(old, rows) if o["passed"] != n["passed"]]
    s = summarize(rows)["overall"]
    print(f"{a.run_id}: {s['passed']}/{s['cases']} pass after rescoring (was {sum(o['passed'] for o in old)}/{len(old)})")
    for cid, was, now in changed:
        print(f"  {cid}: {'PASS' if was else 'FAIL'} -> {'PASS' if now else 'FAIL'}")
    for r in rows:
        if not r["passed"]:
            print(f"  still failing {r['case_id']}: {r['failures'][:2]}")
    print(f"wrote {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
