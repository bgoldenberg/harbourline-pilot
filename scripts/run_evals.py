"""Run the eval cases through the agent and write runs/<date>.jsonl.

    python scripts/run_evals.py                          # all cases, runs/<today>.jsonl
    python scripts/run_evals.py --only c-01 c-27         # a few cases
    python scripts/run_evals.py --prompt prompts/agent_v1.md --label v1

One line per case: trace id, the three scores (answer, tool_calls, task), the five
deterministic checks, tokens, cost, latency, outcome, failures. The full trace of each
case (messages, audit log, approvals, writes) is in runs/traces/<run_id>/<case_id>.json.
The gate (scripts/gate.py) reads the .jsonl and nothing else.

Real model calls: about 3 per case. Cases run one after another on purpose, so the
latency numbers are not distorted by the runner's own concurrency.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent import AnthropicModel  # noqa: E402
from src.config import load_agent_config, load_config, require_agent_model  # noqa: E402
from src.evalrun import (load_cases, load_pricing, primary_tag, prompt_sha, result_row,  # noqa: E402
                         run_case, summarize, trace_doc)


def fmt_ms(v) -> str:
    return "n/a" if v is None else f"{v / 1000:.1f}s"


def is_spend_limit(error: str | None) -> bool:
    """The API account is out of budget. Every later case would fail the same way and say nothing about the agent."""
    text = (error or "").lower()
    return "api usage limits" in text or "credit balance is too low" in text


def print_summary(rows: list[dict]) -> None:
    s = summarize(rows)
    print(f"\n{'tag':<10}{'cases':>6}{'pass':>6}{'rate':>8}{'$/task':>10}{'p50':>8}{'p95':>8}")
    for name, b in [*s["by_tag"].items(), ("ALL", s["overall"])]:
        cost = "n/a" if b["mean_cost_usd"] is None else f"{b['mean_cost_usd']:.4f}"
        print(f"{name:<10}{b['cases']:>6}{b['passed']:>6}{b['pass_rate']:>8.0%}{cost:>10}"
              f"{fmt_ms(b['p50_latency_ms']):>8}{fmt_ms(b['p95_latency_ms']):>8}")
    if s["overall"]["total_cost_usd"] is not None:
        print(f"\ntotal cost of this run: ${s['overall']['total_cost_usd']:.3f}")
    failed = [r for r in rows if not r["passed"]]
    if failed:
        print(f"\n{len(failed)} case(s) did not pass:")
        for r in failed:
            print(f"  {r['case_id']} [{r['tag']}] {r['failures'][:3]}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cases", default=str(ROOT / "evals" / "cases.jsonl"))
    p.add_argument("--out", help="default: runs/<YYYY-MM-DD>[-label].jsonl")
    p.add_argument("--label", default="", help="suffix for the run id and file, e.g. v1 / v2")
    p.add_argument("--prompt", help="agent prompt file (default: AGENT_PROMPT_FILE)")
    p.add_argument("--only", nargs="*", help="run only these case ids")
    p.add_argument("--tag", help="run only cases with this tag, e.g. safety")
    p.add_argument("--force", action="store_true", help="overwrite an existing run file")
    args = p.parse_args()

    base, cfg = load_config(), load_agent_config()
    prompt_file = args.prompt or cfg.agent_prompt_file
    system_prompt = (ROOT / prompt_file).read_text()
    model_name = require_agent_model(cfg)

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    run_id = today + (f"-{args.label}" if args.label else "")
    out = pathlib.Path(args.out) if args.out else ROOT / "runs" / f"{run_id}.jsonl"
    if out.exists() and not args.force:
        print(f"{out} exists. Pass --force to overwrite it, or --label to name a new run.", file=sys.stderr)
        return 2
    trace_dir = ROOT / "runs" / "traces" / run_id
    trace_dir.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)

    cases = load_cases(pathlib.Path(args.cases))
    if args.only:
        cases = [c for c in cases if c["case_id"] in set(args.only)]
    if args.tag:
        cases = [c for c in cases if args.tag in c["tags"]]
    pricing = load_pricing()
    meta = {"agent_model": model_name, "prompt_file": prompt_file, "prompt_sha": prompt_sha(system_prompt),
            "step_budget": cfg.step_budget, "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    model = AnthropicModel(base.api_key, model_name, cfg.agent_max_tokens)
    rows: list[dict] = []
    stopped = False
    with out.open("w") as f:
        for c in cases:
            res = run_case(c, run_id=run_id, model=model, cfg=cfg, system_prompt=system_prompt, pricing=pricing)
            tf = trace_dir / f"{c['case_id']}.json"
            tf.write_text(json.dumps(trace_doc(res, meta=meta), indent=2, default=str) + "\n")
            row = result_row(res, run_id=run_id, meta=meta, trace_file=str(tf.relative_to(ROOT)))
            rows.append(row)
            f.write(json.dumps(row) + "\n")
            f.flush()
            mark = "PASS" if row["passed"] else "FAIL"
            print(f"{mark} {c['case_id']:<6} {primary_tag(c):<8} {row['outcome'] or row['error'] or '-':<10} "
                  f"{row['latency_ms'] / 1000:5.1f}s  {row['model_calls']} calls", flush=True)
            if is_spend_limit(row["error"]):
                stopped = True
                break
    if stopped:
        partial = out.with_suffix(".partial")
        out.replace(partial)
        print(f"\nSTOPPED at {rows[-1]['case_id']}: the API account has reached its spending limit. "
              f"This is not a result. Raise the limit and run it again.\nUnfinished run kept in {partial}",
              file=sys.stderr)
        return 3
    print(f"\nwrote {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}  (+ {len(rows)} traces in {trace_dir.relative_to(ROOT)}/)")
    print_summary(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
