"""Run one ticket through the week 3 graph with the real model and save the trace.

    python scripts/run_week3.py happy-path              # T-3001 (HM-20418), reviewer approves
    python scripts/run_week3.py reject-path             # T-3001, reviewer rejects
    python scripts/run_week3.py failed-tool             # T-3001, sandbox returns 503 on every call
    python scripts/run_week3.py happy-path --decision ask   # you type the decision at the gate

Writes runs/week-3/<scenario>.json and appends every audit line to
runs/week-3/audit.jsonl. Decisions given with --decision are recorded as
coming from the operator who ran the script (--reviewer).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from dataclasses import asdict
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent import AnthropicModel, Deps, build_graph, interrupted, resume, start  # noqa: E402
from src.audit import AuditLog  # noqa: E402
from src.config import load_agent_config, load_config, require_agent_model  # noqa: E402
from src.sandbox import FlakyTransport, LocalSandbox, SandboxClient  # noqa: E402
from src.tickets import ApprovalLog, TicketStore  # noqa: E402

OUT_DIR = ROOT / "runs" / "week-3"
SCENARIOS = {
    "happy-path": {"ticket": "T-3001", "decision": "approve", "sandbox": "ok"},
    "reject-path": {"ticket": "T-3001", "decision": "reject", "sandbox": "ok"},
    "failed-tool": {"ticket": "T-3001", "decision": "approve", "sandbox": "503"},
    "unknown-policy": {"ticket": "T-3002", "decision": "approve", "sandbox": "ok"},
}


def ask_reviewer(payload: dict) -> dict:
    print(json.dumps(payload, indent=2))
    d = input("approve / edit / reject? ").strip().lower()
    out = {"decision": d}
    if d == "edit":
        out["edits"] = {"reply": input("new reply: ").strip()}
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("scenario", choices=sorted(SCENARIOS))
    p.add_argument("--decision", choices=["approve", "reject", "edit", "ask"])
    p.add_argument("--reviewer", default="operator (scripts/run_week3.py)")
    args = p.parse_args()
    sc = SCENARIOS[args.scenario]

    base, cfg = load_config(), load_agent_config()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    thread_id = f"{args.scenario}-{stamp}"
    transport = LocalSandbox()
    if sc["sandbox"] == "503":
        transport = FlakyTransport(transport, status=503)   # every call fails

    deps = Deps(
        model=AnthropicModel(base.api_key, require_agent_model(cfg), cfg.agent_max_tokens),
        sandbox=SandboxClient(transport, credential=cfg.sandbox_credential,
                              timeout_s=cfg.sandbox_timeout_s, retries=cfg.sandbox_retries),
        store=TicketStore(), approvals=ApprovalLog(),
        audit=AuditLog(thread_id=thread_id, path=OUT_DIR / "audit.jsonl"),
        config=cfg, system_prompt=(ROOT / cfg.agent_prompt_file).read_text(),
    )
    app = build_graph(deps)
    before = deps.store.get(sc["ticket"])

    state, config = start(app, deps, sc["ticket"], thread_id=thread_id)
    payload = interrupted(app, config)
    decision = None
    if payload is not None:
        choice = args.decision or sc["decision"]
        decision = ask_reviewer(payload) if choice == "ask" else {"decision": choice}
        if choice == "edit" and "edits" not in decision:
            decision["edits"] = {"internal_note": "Edited by reviewer."}
        decision["reviewer"] = args.reviewer
        state = resume(app, config, decision)

    after = deps.store.get(sc["ticket"])
    trace = {
        "scenario": args.scenario,
        "recorded_at": stamp,
        "thread_id": thread_id,
        "ticket_id": sc["ticket"],
        "policy_number": before["policy_number"],
        "note": "Synthetic data. The audit list is the redacted record; state.messages is the full transcript.",
        "config": {**asdict(cfg), "sandbox_fault": sc["sandbox"]},
        "graph": "START -> agent -> tools -> hitl -> execute|rejected -> END; tools|agent -> escalate -> END",
        "gate": {"paused_for_approval": payload is not None, "payload": payload, "decision": decision},
        "outcome": state.get("outcome"),
        "ticket_before": before,
        "ticket_after": after,
        "ticket_changed": before != after,
        "writes": deps.store.writes,
        "approvals": deps.approvals.as_list(),
        "escalations": [{k: v for k, v in e.items() if k != "last_messages"} for e in deps.escalations],
        "audit": deps.audit.entries,
        "state": {k: state.get(k) for k in ("steps", "pending_action", "hitl_decision", "escalation",
                                            "outcome", "final_text", "messages")},
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{args.scenario}.json"
    out.write_text(json.dumps(trace, indent=2, default=str) + "\n")
    print(json.dumps({"scenario": args.scenario, "outcome": trace["outcome"],
                      "ticket_changed": trace["ticket_changed"], "steps": state.get("steps"),
                      "written": str(out.relative_to(ROOT))}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
