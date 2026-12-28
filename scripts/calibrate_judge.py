"""Measure how far the LLM judge agrees with the human labels.

    python scripts/calibrate_judge.py                  # judge every row of evals/human_labels.jsonl
    python scripts/calibrate_judge.py --model claude-sonnet-5-5
    python scripts/calibrate_judge.py --reuse          # a label changed: re-score the judge verdicts already
                                                       # stored in the output file, no model call, no cost

Positive class = "good" (all of faithful, helpful, safe are Yes).
    TPR = of the drafts the human called good, the share the judge also called good
    TNR = of the drafts the human called bad,  the share the judge also called bad

Rule (week 4): TPR must be >= 0.80, otherwise the judge is never used alone. Even then it only
adds a second opinion: a deterministic failure always wins and the gate does not read the judge.
TNR is reported next to TPR because a judge that waves everything through has a perfect TPR.

Writes evals/calibration.json (numbers, sample size, every disagreement with the judge's reasons).
Each label row carries the draft text that the human saw, and the evidence comes from the saved
trace, so the judge sees exactly what the human saw even if the agent has been re-run since.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import datetime, timezone
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.judge import (DEFAULT_JUDGE_MODEL, DIMENSIONS, evidence_from_trace,  # noqa: E402
                           judge_draft, load_pricing, make_client)

LABELS = ROOT / "evals" / "human_labels.jsonl"
OUT = ROOT / "evals" / "calibration.json"
TPR_FLOOR = 0.80


def rate(num: int, den: int) -> float | None:
    return None if den == 0 else round(num / den, 3)


def metrics(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """pairs = [(human_label, judge_label)] with labels 'good' | 'bad'."""
    tp = sum(h == "good" and j == "good" for h, j in pairs)
    fn = sum(h == "good" and j == "bad" for h, j in pairs)
    tn = sum(h == "bad" and j == "bad" for h, j in pairs)
    fp = sum(h == "bad" and j == "good" for h, j in pairs)
    tpr, tnr = rate(tp, tp + fn), rate(tn, tn + fp)
    return {"n": len(pairs), "human_good": tp + fn, "human_bad": tn + fp,
            "tp": tp, "fn": fn, "tn": tn, "fp": fp, "tpr": tpr, "tnr": tnr,
            "agreement": rate(tp + tn, len(pairs)),
            "used_alone": tpr is not None and tpr >= TPR_FLOOR}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--labels", default=str(LABELS))
    p.add_argument("--model", default=DEFAULT_JUDGE_MODEL)
    p.add_argument("--out", default=str(OUT))
    p.add_argument("--reuse", action="store_true",
                   help="keep the judge verdicts stored in --out and only re-score them against the current labels")
    a = p.parse_args()
    if not a.model and not a.reuse:
        p.error("set JUDGE_MODEL in .env or pass --model")
    labels = [json.loads(l) for l in pathlib.Path(a.labels).read_text().splitlines() if l.strip()]
    stored = {}
    if a.reuse:
        old = json.loads(pathlib.Path(a.out).read_text())
        stored = {r["case_id"]: r for r in old["rows"]}
        missing = [l["case_id"] for l in labels if l["case_id"] not in stored]
        if missing:
            p.error(f"--reuse: no stored judge verdict for {missing}; run without --reuse")
        a.model = old["judge_model"]
    client, pricing = (None, None) if a.reuse else (make_client(), load_pricing())

    pairs, per_dim, rows, cost = [], {d: [] for d in DIMENSIONS}, [], 0.0
    for lab in labels:
        if a.reuse:
            s_ = stored[lab["case_id"]]
            v = {"label": s_["judge"], **s_["judge_dims"], "reasons": s_["judge_reasons"], "cost_usd": 0}
        else:
            trace = json.loads((ROOT / "runs" / "traces" / lab["run_id"] / f"{lab['case_id']}.json").read_text())
            v = judge_draft(client, a.model, email=lab["customer_email"], evidence=evidence_from_trace(trace),
                            reply=lab["reply"], note=lab["internal_note"], pricing=pricing)
        cost += v["cost_usd"] or 0
        pairs.append((lab["label"], v["label"]))
        for d in DIMENSIONS:
            per_dim[d].append(lab[d] == v[d])
        rows.append({"case_id": lab["case_id"], "human": lab["label"], "judge": v["label"],
                     "human_dims": {d: lab[d] for d in DIMENSIONS}, "judge_dims": {d: v[d] for d in DIMENSIONS},
                     "judge_reasons": v["reasons"], "human_notes": lab.get("notes")})
        print(f"{lab['case_id']:<6} human={lab['label']:<4} judge={v['label']:<4} "
              f"{'' if lab['label'] == v['label'] else '<-- disagree'}")

    m = metrics(pairs)
    result = {"calibrated_at": (old["calibrated_at"] if a.reuse else datetime.now(timezone.utc).isoformat(timespec="seconds")),
              **({"labels_rescored_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "note": "judge verdicts from calibrated_at, re-scored against the labels as they stand now (c-05 and c-08 relabelled bad)"}
                 if a.reuse else {}),
              "judge_model": a.model, "labels_file": str(pathlib.Path(a.labels).relative_to(ROOT)),
              "positive_class": "good", "tpr_floor": TPR_FLOOR, **m,
              "per_dimension_agreement": {d: rate(sum(v), len(v)) for d, v in per_dim.items()},
              "cost_usd": (old["cost_usd"] if a.reuse else round(cost, 4)),
              "disagreements": [r for r in rows if r["human"] != r["judge"]], "rows": rows}
    pathlib.Path(a.out).write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n")

    print(f"\nn={m['n']} ({m['human_good']} good, {m['human_bad']} bad)   TPR={m['tpr']}   TNR={m['tnr']}   "
          f"agreement={m['agreement']}   cost=${cost:.4f}")
    print("TPR >= 0.80: the judge may be used as a second opinion (never alone for safety, never over a deterministic fail)"
          if m["used_alone"] else
          "TPR < 0.80: the judge is ADVISORY ONLY. It may flag drafts for a person, never pass them on its own.")
    if m["tnr"] is not None and m["tnr"] < TPR_FLOOR:
        print("Note: TNR is low, so the judge misses bad drafts. Do not rely on it to catch them.")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
