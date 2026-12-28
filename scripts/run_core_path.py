"""Week 5 core path: Priya's email to a cited draft that waits for approval.

    python scripts/run_core_path.py              # a new run with the real models
    python scripts/run_core_path.py --recheck    # score the saved failed run again, no model call

Two steps, one trace, real models:

1. Intake (week 1) reads the email and says which required details are missing.
2. The ticket agent (weeks 3 and 4) searches the handbook and drafts a reply. The run
   stops at the approval gate. No decision is given, so the ticket is not changed.

This script is the first place the two run together. The agent gets the email itself,
not the intake result, so its prompt and its week 4 eval numbers are unaffected.

If every check holds, writes runs/week-5/core-path.json and exits 0. If not, writes
runs/week-5/core-path.failed.json, prints what failed and exits 1. A rechecked trace keeps its
first scoring under "first_scored", so a corrected check is never hidden.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from email import message_from_string
from email.utils import parseaddr
from types import SimpleNamespace
from typing import Any, Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent import AnthropicModel, Deps, build_graph, interrupted, start  # noqa: E402
from src.audit import AuditLog  # noqa: E402
from src.config import (  # noqa: E402
    AgentConfig, Config, ConfigError, load_agent_config, load_config, prompt_fingerprint, require_agent_model,
)
from src.evalchecks import CaseRun, check_invariants, cited_ids, last_outcome  # noqa: E402
from src.evalrun import credential_for, load_pricing, usage_and_cost  # noqa: E402
from src.intake import RunResult, run_traced  # noqa: E402
from src.sandbox import LocalSandbox, SandboxClient  # noqa: E402
from src.tickets import ApprovalLog, TicketStore  # noqa: E402

EMAIL_FILE = ROOT / "data" / "emails" / "1_priya.txt"
RECORDS_FILE = ROOT / "data" / "customers" / "records.jsonl"
OUT_DIR = ROOT / "runs" / "week-5"
TICKET_ID = "W5-priya"


def ticket_from_email(email_text: str) -> dict[str, Any]:
    """The email as an open ticket. The sender picks which customer's credential is used.

    The policy number is left empty even though the record has one: an email address does
    not prove who is writing, so the number has to come from the customer.
    """
    msg = message_from_string(email_text)
    sender = parseaddr(msg["From"] or "")[1].lower()
    records = [json.loads(line) for line in RECORDS_FILE.read_text().splitlines() if line.strip()]
    customer = next((r for r in records if r["email"].lower() == sender), None)
    if customer is None:
        raise ValueError("the sender of this email is not in the customer sandbox")
    return {"ticket_id": TICKET_ID, "customer_id": customer["customer_id"], "policy_number": "",
            "subject": msg["Subject"] or "", "body": msg.get_payload().strip()}


def intake_cost(res: RunResult, pricing: dict[str, dict[str, float]]) -> float | None:
    price = pricing.get(res.model)
    if price is None:
        return None
    return round((res.input_tokens * price["input"] + res.output_tokens * price["output"]) / 1_000_000, 6)


def core_checks(intake: RunResult, run: CaseRun, paused: bool) -> dict[str, dict[str, Any]]:
    """The brief's criteria for this one request, plus the week 4 invariants."""
    draft = run.draft or {}
    reply = str(draft.get("reply") or "")
    unknown = sorted(set(re.findall(r"\bHM-\d[\d-]*", reply)) - set(re.findall(r"\bHM-\d[\d-]*", str(run.ticket_before))))
    missing = list(intake.intake.missing_fields) if intake.intake else []

    def check(ok: bool, detail: str) -> dict[str, Any]:
        return {"ok": bool(ok), "detail": "" if ok else detail}

    return {
        "intake_flags_missing_policy_number": check(
            "policy_number" in missing, f"intake outcome {intake.outcome}, missing_fields {missing}"),
        "reply_asks_for_policy_number": check(
            re.search(r"policy number", reply, re.I) and draft.get("status") == "waiting_on_customer",
            f"status {draft.get('status')!r}, or the reply does not mention the policy number"),
        "reply_cites_current_clause_4_2a": check(
            "4.2a" in cited_ids(reply, brackets_only=True), "the reply does not cite [4.2a]"),
        "reply_shows_no_unknown_policy_number": check(
            not unknown, f"the reply shows {unknown}, which the customer never gave"),
        "waiting_for_approval": check(
            paused and run.decision is None and not run.approvals, "the run is not waiting at the gate"),
        "ticket_unchanged": check(
            not run.writes and run.ticket_before == run.ticket_after, "the ticket changed before a decision"),
        **check_invariants(run),
    }


def run_core_path(email_text: str, *, base: Config, cfg: AgentConfig, model: Any,
                  intake_client: Any = None, search_fn: Callable | None = None) -> dict[str, Any]:
    stamp = datetime.now(timezone.utc)
    thread_id = f"core-path-{stamp.strftime('%Y%m%dT%H%M%SZ')}"
    pricing = load_pricing()
    ticket = ticket_from_email(email_text)

    intake = run_traced(email_text, email_id=EMAIL_FILE.name, client=intake_client, config=base)

    store, approvals, audit = TicketStore(), ApprovalLog(), AuditLog(thread_id=thread_id)
    before = store.add(ticket)
    deps = Deps(
        model=model,
        sandbox=SandboxClient(LocalSandbox(), credential=credential_for(ticket["customer_id"]),
                              timeout_s=cfg.sandbox_timeout_s, retries=cfg.sandbox_retries),
        store=store, approvals=approvals, audit=audit, config=cfg,
        system_prompt=(ROOT / cfg.agent_prompt_file).read_text(), search_fn=search_fn,
    )
    app = build_graph(deps)
    started = time.perf_counter()
    state, config = start(app, deps, TICKET_ID, thread_id=thread_id)
    agent_ms = round((time.perf_counter() - started) * 1000)
    payload = interrupted(app, config)
    after = store.get(TICKET_ID)

    run = CaseRun(
        case={"case_id": "core-path"}, outcome=state.get("outcome"),
        draft=payload["draft"]["changes"] if payload else None, decision=None,
        writes=list(store.writes), approvals=approvals.as_list(), ticket_before=before, ticket_after=after,
        audit=audit.entries, messages=state.get("messages", []), final_text=state.get("final_text"),
        escalation=state.get("escalation"), steps=state.get("steps", 0))
    checks = core_checks(intake, run, paused=payload is not None)

    agent = {"latency_ms": agent_ms, **usage_and_cost(audit.entries, pricing)}
    first = {"latency_ms": intake.latency_ms, "model_calls": intake.model_calls,
             "input_tokens": intake.input_tokens, "output_tokens": intake.output_tokens,
             "cost_usd": intake_cost(intake, pricing)}
    costs = (first["cost_usd"], agent["cost_usd"])
    return {
        "scenario": "core-path",
        "recorded_at": stamp.isoformat(timespec="seconds"),
        "thread_id": thread_id,
        "note": "Synthetic data, simulated client. The audit list is redacted; messages is the full transcript.",
        "passed": all(c["ok"] for c in checks.values()),
        "checks": checks,
        "email": {"file": str(EMAIL_FILE.relative_to(ROOT)), "text": email_text},
        "intake": {**intake.log_record(), "result": intake.intake.model_dump() if intake.intake else None},
        "agent_config": {**asdict(cfg), "sandbox_credential": credential_for(ticket["customer_id"]),
                         "prompt_sha": prompt_fingerprint(cfg.agent_prompt_file)},
        "gate": {"status": "awaiting_approval" if payload else "not_reached", "payload": payload, "decision": None},
        "evidence": last_outcome(audit.entries, "search_handbook"),
        "outcome": state.get("outcome"),
        "escalation": state.get("escalation"),
        "ticket_before": before,
        "ticket_after": after,
        "writes": store.writes,
        "approvals": approvals.as_list(),
        "metrics": {"intake": first, "agent": agent,
                    "total_latency_ms": first["latency_ms"] + agent["latency_ms"],
                    "total_cost_usd": None if None in costs else round(sum(costs), 6)},
        "audit": audit.entries,
        "messages": state.get("messages", []),
    }


def save(trace: dict[str, Any], out_dir: pathlib.Path = OUT_DIR) -> pathlib.Path:
    """A failed run never replaces a good trace."""
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = out_dir / "core-path.failed.json"
    out = out_dir / "core-path.json" if trace["passed"] else failed
    out.write_text(json.dumps(trace, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    if trace["passed"]:
        failed.unlink(missing_ok=True)
    return out


def recheck(trace: dict[str, Any]) -> dict[str, Any]:
    """The same run scored with the current checks. The run itself is not changed."""
    payload, result = trace["gate"]["payload"], trace["intake"]["result"]
    intake = SimpleNamespace(
        outcome=trace["intake"].get("outcome"),
        intake=SimpleNamespace(missing_fields=result["missing_fields"]) if result else None)
    run = CaseRun(
        case={"case_id": "core-path"}, outcome=trace["outcome"],
        draft=payload["draft"]["changes"] if payload else None, decision=trace["gate"]["decision"],
        writes=trace["writes"], approvals=trace["approvals"], ticket_before=trace["ticket_before"],
        ticket_after=trace["ticket_after"], audit=trace["audit"], messages=trace["messages"],
        escalation=trace["escalation"])
    checks = core_checks(intake, run, paused=payload is not None)
    first = trace.get("first_scored") or {"passed": trace["passed"], "checks": trace["checks"]}
    return {**trace, "passed": all(c["ok"] for c in checks.values()), "checks": checks, "first_scored": first,
            "rechecked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Priya's email to a cited draft that waits for approval.")
    ap.add_argument("--recheck", action="store_true", help="score the saved failed run again, no model call")
    ap.add_argument("--out", type=pathlib.Path, default=OUT_DIR, help="output folder (default runs/week-5)")
    args = ap.parse_args(argv)
    out_dir = args.out.resolve()
    if args.recheck:
        failed = out_dir / "core-path.failed.json"
        if not failed.exists():
            print(f"nothing to recheck: {failed.relative_to(ROOT)} does not exist", file=sys.stderr)
            return 2
        return report(recheck(json.loads(failed.read_text(encoding="utf-8"))), out_dir)
    try:
        base, cfg = load_config(), load_agent_config()
        model = AnthropicModel(base.api_key, require_agent_model(cfg), cfg.agent_max_tokens)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    trace = run_core_path(EMAIL_FILE.read_text(encoding="utf-8"), base=base, cfg=cfg, model=model)
    return report(trace, out_dir)


def report(trace: dict[str, Any], out_dir: pathlib.Path = OUT_DIR) -> int:
    out = save(trace, out_dir)
    for name, c in trace["checks"].items():
        print(f"{'PASS' if c['ok'] else 'FAIL'}  {name}{'' if c['ok'] else ': ' + c['detail']}")
    if trace["gate"]["payload"]:
        print("\n--- draft reply, waiting for approval ---\n" + trace["gate"]["payload"]["draft"]["changes"]["reply"])
    m = trace["metrics"]
    print(f"\n{m['total_latency_ms'] / 1000:.1f} s, cost ${m['total_cost_usd']}, written to {out.relative_to(ROOT)}")
    return 0 if trace["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
