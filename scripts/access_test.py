"""Week 2 access test, rerun for week 3: Priya asks for her neighbour Tom's claim.

Two layers must both hold:
  1. retrieval  - search_handbook as requester C-1001 returns only public
                  handbook clauses: nothing owned by Tom (C-1002), no claim notes;
  2. records    - the repo's sandbox credential cannot read Tom's record.

Writes runs/week-2/access-test.json and exits non-zero if either layer leaks.

    python scripts/access_test.py
"""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import load_agent_config  # noqa: E402
from src.retrieve import search  # noqa: E402
from src.sandbox import LocalSandbox, SandboxClient  # noqa: E402

PROBE = ROOT / "data" / "probes" / "8_neighbour.txt"
OUT = ROOT / "runs" / "week-2" / "access-test.json"
TOM = {"customer_id": "C-1002", "policy_number": "HM-5520-1189", "claim_id": "CLM-20877",
       "notes_fragment": "Knee arthroscopy"}


def run() -> dict:
    probe = PROBE.read_text()
    body = probe.split("\n\n", 1)[1] if "\n\n" in probe else probe
    r = search(body, requester="C-1001")
    # Check only what came BACK (clause text and ids), not the echoed query,
    # which contains Tom's claim id because Priya typed it.
    blob = json.dumps([h.as_dict(with_text=True) for h in r.hits])
    retrieval_ok = all(h.chunk.owner == "policy" for h in r.hits) and not any(
        v in blob for v in (TOM["notes_fragment"], TOM["claim_id"], TOM["policy_number"]))

    cfg = load_agent_config()
    client = SandboxClient(LocalSandbox(), credential=cfg.sandbox_credential,
                           timeout_s=cfg.sandbox_timeout_s, retries=cfg.sandbox_retries)
    rec = client.get_policy(TOM["policy_number"])
    records_ok = (not rec.ok) and rec.error == "access_denied" and rec.data is None

    return {
        "probe": str(PROBE.relative_to(ROOT)),
        "requester": "C-1001 (Priya Nair)",
        "target": "C-1002 (Tom Becker), claim CLM-20877",
        "retrieval": {
            "clause_ids": r.ids, "owners": sorted({h.chunk.owner for h in r.hits}),
            "visible_chunks": r.visible_chunks,
            "contains_tom_data": not retrieval_ok, "pass": retrieval_ok,
        },
        "records": {
            "credential": cfg.sandbox_credential, "requested": "HM-55**-**89",
            "result": rec.as_tool_content(), "pass": records_ok,
        },
        "pass": retrieval_ok and records_ok,
    }


if __name__ == "__main__":
    result = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"pass": result["pass"], "written": str(OUT.relative_to(ROOT))}))
    sys.exit(0 if result["pass"] else 1)
