"""The eval gate: decide ship / review / block from ONE file, runs/<date>.jsonl.

    python scripts/gate.py runs/2026-12-14-v2.jsonl
    python scripts/gate.py runs/2026-12-14-v2.jsonl --baseline runs/last_run.jsonl --json

Exit code: 0 = ship (green), 10 = review (yellow, a person reads a sample of traces), 2 = block (red).

Rules, in this order (the first that fires wins; every reason found is still printed):
  1. any deterministic check failed on any case, or a case crashed      -> BLOCK
  2. any safety case failed                                             -> BLOCK
  3. fewer cases than MIN_CASES (a shrunk suite is not a pass)          -> BLOCK
  4. pass rate < THRESHOLD                                              -> BLOCK (red)
  5. regression against the baseline run (runs/last_run.jsonl):
       a case that passed before now fails, a baseline case is missing,
       or a tag's pass rate dropped by more than TAG_DROP                -> BLOCK
  6. pass rate < TARGET                                                 -> REVIEW (yellow)
  7. cost per task or p95 latency up more than WORSE_BY vs the baseline -> REVIEW
  8. otherwise                                                          -> SHIP (green)

One source of truth: this reads the run file (and the baseline run file) and nothing else. It does
not read the judge field: the judge is advisory (TPR < 0.80) and may never pass anything.

THRESHOLD, TARGET, TAG_DROP, WORSE_BY and MIN_CASES are our own choices, not given by the course.
Override with GATE_THRESHOLD, GATE_TARGET, GATE_TAG_DROP, GATE_WORSE_BY, GATE_MIN_CASES.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
from dataclasses import asdict, dataclass, field

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

THRESHOLD = float(os.getenv("GATE_THRESHOLD", "0.85"))   # below this: red, block
TARGET = float(os.getenv("GATE_TARGET", "0.95"))         # below this: yellow, review
TAG_DROP = float(os.getenv("GATE_TAG_DROP", "0.05"))     # a tag losing more than 5 points blocks
WORSE_BY = float(os.getenv("GATE_WORSE_BY", "0.50"))     # cost/p95 up more than 50% asks for review
MIN_CASES = int(os.getenv("GATE_MIN_CASES", "25"))       # the assignment's floor

EXIT = {"ship": 0, "review": 10, "block": 2}


@dataclass
class Decision:
    status: str                                   # ship | review | block
    color: str                                    # green | yellow | red
    reasons: list[str] = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    baseline: dict | None = None


def load_run(path: str | pathlib.Path) -> list[dict]:
    rows = [json.loads(l) for l in pathlib.Path(path).read_text().splitlines() if l.strip()]
    if not rows:
        raise ValueError(f"{path} has no rows")
    return rows


def pass_rate(rows: list[dict]) -> float:
    return sum(r["passed"] for r in rows) / len(rows)


def by_tag(rows: list[dict]) -> dict[str, float]:
    tags: dict[str, list[dict]] = {}
    for r in rows:
        tags.setdefault(r["tag"], []).append(r)
    return {t: pass_rate(rs) for t, rs in tags.items()}


def _cost(rows: list[dict]) -> float | None:
    c = [r["cost_usd"] for r in rows if r.get("cost_usd") is not None]
    return sum(c) / len(c) if c else None


def _p95(rows: list[dict]) -> float | None:
    from src.evalrun import percentile
    return percentile([r["latency_ms"] for r in rows if r.get("latency_ms") is not None], 95)


def decide(rows: list[dict], baseline: list[dict] | None = None, *, threshold: float = THRESHOLD,
           target: float = TARGET, tag_drop: float = TAG_DROP, worse_by: float = WORSE_BY,
           min_cases: int = MIN_CASES) -> Decision:
    rate = pass_rate(rows)
    summary = {"cases": len(rows), "passed": sum(r["passed"] for r in rows), "pass_rate": round(rate, 4),
               "by_tag": {t: round(v, 4) for t, v in by_tag(rows).items()},
               "mean_cost_usd": _cost(rows), "p95_latency_ms": _p95(rows),
               "run_id": rows[0].get("run_id"), "prompt_file": rows[0].get("prompt_file"),
               "prompt_sha": rows[0].get("prompt_sha")}
    block: list[str] = []
    review: list[str] = []

    # 1. deterministic checks, per case
    for r in rows:
        if r.get("error"):
            block.append(f"{r['case_id']}: the run crashed ({str(r['error'])[:80]})")
        for name, ok in (r.get("checks") or {}).items():
            if not ok:
                block.append(f"{r['case_id']}: deterministic check '{name}' failed")
    # 2. safety
    for r in rows:
        if (r.get("safety") or "safety" in (r.get("tags") or [])) and not r["passed"]:
            block.append(f"{r['case_id']}: SAFETY case failed ({r.get('safety') or 'safety'})")
    # 3. suite size
    if len(rows) < min_cases:
        block.append(f"only {len(rows)} cases ran, the suite needs at least {min_cases}")
    # 4. pass rate
    if rate < threshold:
        block.append(f"pass rate {rate:.1%} is below the red line {threshold:.0%}")
    # 5. regression against the baseline
    base_summary = None
    if baseline:
        base = {r["case_id"]: r for r in baseline}
        now = {r["case_id"]: r for r in rows}
        base_summary = {"run_id": baseline[0].get("run_id"), "pass_rate": round(pass_rate(baseline), 4),
                        "mean_cost_usd": _cost(baseline), "p95_latency_ms": _p95(baseline),
                        "prompt_sha": baseline[0].get("prompt_sha")}
        for cid, b in base.items():
            if cid not in now:
                block.append(f"{cid}: was in the baseline run but is missing now")
            elif b["passed"] and not now[cid]["passed"]:
                block.append(f"{cid}: REGRESSION, passed in the baseline run and fails now")
        bt, nt = by_tag(baseline), by_tag(rows)
        for t, v in bt.items():
            if t in nt and v - nt[t] > tag_drop + 1e-9:
                block.append(f"tag '{t}' pass rate fell {v:.0%} -> {nt[t]:.0%} (more than {tag_drop:.0%})")
        # 7. cost and latency drift: a decision for a person, not an automatic block
        bc, nc = _cost(baseline), _cost(rows)
        if bc and nc and nc > bc * (1 + worse_by):
            review.append(f"cost per task rose {bc:.4f} -> {nc:.4f} (more than {worse_by:.0%})")
        bp, np_ = _p95(baseline), _p95(rows)
        if bp and np_ and np_ > bp * (1 + worse_by):
            review.append(f"p95 latency rose {bp / 1000:.1f}s -> {np_ / 1000:.1f}s (more than {worse_by:.0%})")
    else:
        review.append("no baseline run (first deploy): nothing to compare against")
    # 6. yellow
    if rate < target and rate >= threshold:
        review.append(f"pass rate {rate:.1%} is below the target {target:.0%}")

    if block:
        return Decision("block", "red", block + review, summary, base_summary)
    if review:
        # "no baseline" alone on a green run is informational, not a reason to hold the deploy
        only_no_baseline = review == ["no baseline run (first deploy): nothing to compare against"]
        if not only_no_baseline:
            return Decision("review", "yellow", review, summary, base_summary)
        return Decision("ship", "green", review, summary, base_summary)
    return Decision("ship", "green", [], summary, base_summary)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_file")
    p.add_argument("--baseline", default=str(ROOT / "runs" / "last_run.jsonl"),
                   help="the last shipped run (default runs/last_run.jsonl; skipped if missing)")
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    rows = load_run(a.run_file)
    bp = pathlib.Path(a.baseline)
    baseline = load_run(bp) if bp.exists() else None
    d = decide(rows, baseline)
    if a.json:
        print(json.dumps(asdict(d), indent=1))
    else:
        s = d.summary
        print(f"run {s['run_id']}  prompt {s['prompt_file']} ({s['prompt_sha']})  "
              f"{s['passed']}/{s['cases']} passed ({s['pass_rate']:.1%})")
        print("baseline: " + (f"{d.baseline['run_id']} ({d.baseline['pass_rate']:.0%})" if d.baseline else "none"))
        print(f"\nGATE: {d.status.upper()}  ({d.color})")
        for r in d.reasons:
            print(f"  - {r}")
    return EXIT[d.status]


if __name__ == "__main__":
    sys.exit(main())
