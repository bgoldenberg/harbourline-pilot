"""Freeze the week 1-3 deliverables (tests included) for the hosted demo.

The Vercel copy has no git history and does not ship tests/, so its
Deliverables tabs serve this file instead of computing live. Run it right
before `vercel deploy`:

    python scripts/snapshot_deliverables.py     # writes demo/deliverables_snapshot.json
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.deliverables import _git, build  # noqa: E402
from src.deliverables_w23 import build_week2, build_week3  # noqa: E402

OUT = ROOT / "demo" / "deliverables_snapshot.json"


def main() -> int:
    weeks = {"1": build(run_tests=True), "2": build_week2(run_tests=True), "3": build_week3(run_tests=True)}
    snap = {
        "taken_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": (_git("rev-parse", "--short", "HEAD") or "").strip() or None,
        "dirty": bool((_git("status", "--porcelain", "--", "src", "runs", "docs", "tests") or "").strip()),
        "weeks": weeks,
    }
    OUT.write_text(json.dumps(snap, indent=2, default=str) + "\n")
    bad = [f"week {w} {i['id']}" for w, d in weeks.items() for i in d["items"] if i["status"] == "missing"]
    print(json.dumps({"written": str(OUT.relative_to(ROOT)), "commit": snap["commit"], "missing": bad}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
