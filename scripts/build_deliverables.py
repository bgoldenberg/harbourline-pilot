#!/usr/bin/env python3
"""Write DELIVERABLES.md: every week-1 requirement, its status and its evidence,
computed from the files on disk. No model calls.

    python scripts/build_deliverables.py              # also runs the offline tests
    python scripts/build_deliverables.py --no-tests
"""

from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.deliverables import ICON, build, to_markdown  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-tests", action="store_true", help="skip running pytest")
    args = parser.parse_args()

    report = build(run_tests=not args.no_tests)
    (ROOT / "DELIVERABLES.md").write_text(to_markdown(report) + "\n", encoding="utf-8")

    for item in report["items"]:
        print(f"{ICON[item['status']]} {item['id']:3} {item['requirement']}")
    missing = [i for i in report["items"] if i["status"] == "missing"]
    print(f"\nWrote DELIVERABLES.md ({len(missing)} missing)")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
