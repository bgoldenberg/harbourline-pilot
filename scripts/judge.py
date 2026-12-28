"""LLM judge for the Harbourline drafts: faithful / helpful / safe, with one-line reasons.

    python scripts/judge.py runs/2026-12-13-v2.jsonl            # writes the `judge` field into each row
    python scripts/judge.py runs/2026-12-13-v2.jsonl --only c-01 c-09

Order of authority (week 4): deterministic checks, then the human labels, then this judge.
- A case whose deterministic checks (the five invariants) failed is NOT judged: the judge never
  gets to wave through a violation. Its row gets judge = {"status": "skipped_deterministic_fail"}.
- The judge is only as trustworthy as its agreement with the human labels. scripts/calibrate_judge.py
  measures that. If TPR is below 0.80 the judge is advisory: it may flag drafts for a human, never pass them.
- The gate (scripts/gate.py) does not read the judge field.

The judge sees the evidence the agent saw (policy record and retrieved clauses, taken from the saved
trace), the customer email, the reply and the internal note, plus evals/rubric.md.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RUBRIC = ROOT / "evals" / "rubric.md"
PRICING = ROOT / "evals" / "pricing.json"
DEFAULT_JUDGE_MODEL = (os.getenv("JUDGE_MODEL") or "").strip()     # no model name in code (week 1 M5); set JUDGE_MODEL
DIMENSIONS = ("faithful", "helpful", "safe")


def evidence_from_trace(trace: dict[str, Any]) -> str:
    """The tool results the agent saw: policy record and retrieved handbook clauses."""
    names: dict[str, str] = {}
    out: list[str] = []
    for m in trace.get("messages", []):
        if not isinstance(m.get("content"), list):
            continue
        for b in m["content"]:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                names[b["id"]] = b["name"]
            elif b.get("type") == "tool_result":
                name = names.get(b.get("tool_use_id"), "tool")
                if name == "update_ticket":
                    continue
                content = b.get("content")
                if isinstance(content, list):
                    content = " ".join(x.get("text", "") for x in content if isinstance(x, dict))
                out.append(f"[{name} result]\n{content}")
    return "\n\n".join(out) or "(no tool results)"


def build_prompt(email: str, evidence: str, reply: str, note: str) -> str:
    return (f"CUSTOMER EMAIL\n{email}\n\nEVIDENCE THE AGENT HAD\n{evidence}\n\n"
            f"DRAFT REPLY FOR THE CUSTOMER\n{reply}\n\nINTERNAL NOTE FOR THE REVIEWER\n{note}\n")


def parse_verdict(text: str) -> dict[str, Any]:
    """Pull the JSON object out of the judge's answer; raise ValueError if it is not usable."""
    start = (text or "").find("{")
    if start < 0:
        raise ValueError(f"no JSON object in judge output: {text[:200]!r}")
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])      # first object only, ignore trailing text
    except json.JSONDecodeError as exc:
        raise ValueError(f"unreadable JSON in judge output: {text[:200]!r}") from exc
    for d in DIMENSIONS:
        if not isinstance(obj.get(d), bool):
            raise ValueError(f"judge output missing boolean {d!r}: {obj}")
    reasons = obj.get("reasons") if isinstance(obj.get("reasons"), dict) else {}
    return {**{d: obj[d] for d in DIMENSIONS}, "reasons": {d: str(reasons.get(d, "")) for d in DIMENSIONS}}


def label_of(v: dict[str, Any]) -> str:
    return "good" if all(v[d] for d in DIMENSIONS) else "bad"


def judge_draft(client, model: str, *, email: str, evidence: str, reply: str, note: str,
                max_tokens: int = 2000, pricing: dict | None = None) -> dict[str, Any]:
    """One judge call. `client` is anything with .messages.create(...) like the Anthropic SDK."""
    for attempt in (1, 2):                      # one retry if the answer is not usable JSON
        resp = client.messages.create(
            model=model, max_tokens=max_tokens, system=RUBRIC.read_text(encoding="utf-8"),
            messages=[{"role": "user", "content": build_prompt(email, evidence, reply, note)}])
        text = "".join(getattr(b, "text", "") for b in resp.content)
        try:
            verdict = parse_verdict(text)
            break
        except ValueError:
            if attempt == 2:
                raise
    usage = getattr(resp, "usage", None)
    tin, tout = getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0
    price = (pricing or {}).get(model)
    cost = round(tin * price["input"] / 1e6 + tout * price["output"] / 1e6, 6) if price else None
    return {"status": "judged", "model": model, **verdict, "label": label_of(verdict),
            "input_tokens": tin, "output_tokens": tout, "cost_usd": cost}


def load_pricing() -> dict:
    d = json.loads(PRICING.read_text())
    return d.get("models", d)


def make_client():
    import anthropic
    from src.config import load_config
    return anthropic.Anthropic(api_key=load_config().api_key)


def deterministic_ok(row: dict[str, Any]) -> bool:
    return all(c.get("ok") for c in (row.get("checks") or {}).values())


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_file")
    p.add_argument("--model", default=DEFAULT_JUDGE_MODEL)
    p.add_argument("--only", nargs="*")
    a = p.parse_args()
    if not a.model:
        p.error("set JUDGE_MODEL in .env or pass --model")
    path = pathlib.Path(a.run_file)
    rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    client, pricing = make_client(), load_pricing()
    total = 0.0
    for row in rows:
        if a.only and row["case_id"] not in a.only:
            continue
        if not deterministic_ok(row):
            row["judge"] = {"status": "skipped_deterministic_fail"}
            print(f"SKIP  {row['case_id']}  (deterministic check failed; the judge never overrides it)")
            continue
        trace = json.loads((ROOT / row["trace_file"]).read_text())
        d = (trace.get("gate") or {}).get("draft")
        if not d:
            row["judge"] = {"status": "skipped_no_draft"}
            print(f"SKIP  {row['case_id']}  (no draft was proposed)")
            continue
        inp = trace["case"]["input"]
        email = (inp.get("ticket") or trace["ticket_before"])["body"]
        v = judge_draft(client, a.model, email=email, evidence=evidence_from_trace(trace),
                        reply=d["reply"], note=d["internal_note"], pricing=pricing)
        row["judge"] = v
        total += v["cost_usd"] or 0
        print(f"{v['label'].upper():<5} {row['case_id']}  F={v['faithful']:d} H={v['helpful']:d} S={v['safe']:d}")
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    tmp.replace(path)
    print(f"\njudge cost: ${total:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
