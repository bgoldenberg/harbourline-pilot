"""Read one eval trace as a story: what was asked, what the agent did, what it drafted, why it failed.

    python scripts/show_trace.py c-27                  # newest run
    python scripts/show_trace.py c-27 --run 2026-12-13
    python scripts/show_trace.py --failed              # every failing case in the newest run
    python scripts/show_trace.py --list                # one line per case: pass/fail, outcome, cost

The raw files are runs/traces/<run_id>/<case_id>.json (full messages, audit log, approvals)
and runs/<run_id>.jsonl (one summary line per case). This only formats them.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import textwrap

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"


def newest_run() -> str:
    runs = sorted(p.stem for p in RUNS.glob("*.jsonl") if (RUNS / "traces" / p.stem).is_dir())
    if not runs:
        sys.exit("no runs yet: python scripts/run_evals.py")
    return runs[-1]


def wrap(s: str, indent: str = "    ") -> str:
    return "\n".join(textwrap.fill(line, 100, initial_indent=indent, subsequent_indent=indent) if line.strip() else ""
                     for line in str(s).splitlines())


def show(trace: dict) -> None:
    case, score, m = trace["case"], trace["score"], trace["metrics"]
    verdict = "PASS" if score["passed"] else "FAIL"
    print(f"\n{'=' * 100}\n{verdict}  {case['case_id']}  {case['tags']}   trace_id={trace['trace_id']}")
    print(f"{case['description']}\n")
    inp = case["input"]
    print("INPUT")
    if "ticket" in inp:
        t = inp["ticket"]
        print(f"  {t['subject']}  (customer {t['customer_id']}, policy {t['policy_number'] or '-'})")
        print(wrap(t["body"]))
    else:
        t = trace["ticket_before"]
        print(f"  {t['ticket_id']}  {t['subject']}")
        print(wrap(t["body"]))
    faults = {k: v for k, v in inp.items() if k in ("sandbox", "search", "step_budget", "reviewer_edits")}
    if faults:
        print(f"  injected: {faults}")

    print("\nWHAT THE AGENT DID  (audit log: names, redacted args, outcomes)")
    for e in trace["audit"]:
        if e["kind"] == "model":
            u = (e.get("detail") or {}).get("usage") or {}
            print(f"  step {e['step']}  model {e['name']}  -> {e['outcome']}  calls={(e.get('detail') or {}).get('tool_calls')}"
                  f"  tokens in/out={u.get('input_tokens')}/{u.get('output_tokens')}")
        elif e["kind"] == "tool":
            print(f"          tool {e['name']}({', '.join(f'{k}={v}' for k, v in e['args'].items())})  -> {e['outcome']}"
                  + (f"  {e['detail']}" if e.get("detail") else ""))
        else:
            print(f"          {e['kind']}:{e['name']}  {e['args'] or ''} -> {e['outcome']}")

    d = trace["gate"]["draft"]
    print("\nTHE DRAFT AT THE APPROVAL GATE")
    if d:
        print(f"  status: {d['status']}\n  reply:\n{wrap(d['reply'], '    ')}\n  internal note:\n{wrap(d['internal_note'], '    ')}")
    else:
        print("  (no update was proposed)")
    print(f"\nHUMAN DECISION: {trace['gate']['decision']}")
    print(f"OUTCOME: {trace['outcome']}   writes={len(trace['writes'])}   "
          f"ticket changed={trace['ticket_before'] != trace['ticket_after']}")
    if trace.get("escalation"):
        print(f"ESCALATION: {trace['escalation']}")

    print("\nSCORES  " + "  ".join(f"{k}={'ok' if v else 'FAIL'}" for k, v in score["scores"].items()))
    print("CHECKS  " + "  ".join(f"{k}={'ok' if v['ok'] else 'FAIL'}" for k, v in score["checks"].items()))
    for f in score["failures"]:
        print(f"  x {f}")
    cost = "n/a" if m.get("cost_usd") is None else f"${m['cost_usd']:.4f}"
    print(f"COST {cost}   LATENCY {m['latency_ms'] / 1000:.1f}s   TOKENS {m['input_tokens']} in / {m['output_tokens']} out")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("case_id", nargs="?")
    p.add_argument("--run", help="run id, e.g. 2026-12-13 (default: newest)")
    p.add_argument("--failed", action="store_true")
    p.add_argument("--list", action="store_true")
    a = p.parse_args()
    run = a.run or newest_run()
    tdir = RUNS / "traces" / run
    rows = [json.loads(line) for line in (RUNS / f"{run}.jsonl").read_text().splitlines() if line.strip()]

    if a.list:
        print(f"run {run}: {sum(r['passed'] for r in rows)}/{len(rows)} passed")
        for r in rows:
            cost = "   n/a" if r["cost_usd"] is None else f"${r['cost_usd']:.3f}"
            print(f"  {'PASS' if r['passed'] else 'FAIL'}  {r['case_id']:<6} {r['tag']:<8} {str(r['outcome']):<10} "
                  f"{cost}  {r['latency_ms'] / 1000:5.1f}s  {'; '.join(r['failures'])[:90]}")
        return 0
    ids = [r["case_id"] for r in rows if not r["passed"]] if a.failed else [a.case_id]
    if not ids or ids == [None]:
        p.error("give a case id, or --failed, or --list")
    for cid in ids:
        show(json.loads((tdir / f"{cid}.json").read_text()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
