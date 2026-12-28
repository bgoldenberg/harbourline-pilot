#!/usr/bin/env python3
"""Build the retrieval index from the supplied handbook.

    python scripts/ingest.py                      # data/handbook/harbourline-handbook.md -> index/
    python scripts/ingest.py --handbook PATH.md   # another handbook (must be under data/handbook/)

Writes index/chunks.jsonl (one clause per line: clause_id, title, section,
effective_date, superseded_by, text), index/vectors.npy and index/manifest.json.
No model call. Prints the manifest summary.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.ingest import DEFAULT_HANDBOOK, IngestError, build_index  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--handbook", type=pathlib.Path, default=DEFAULT_HANDBOOK)
    args = ap.parse_args()
    try:
        m = build_index(args.handbook)
    except IngestError as exc:
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 2
    print(f"indexed {m['chunks']} clauses from {m['handbook']} ({m['embedding_model']})")
    print(f"clause ids: {', '.join(m['clause_ids'])}")
    for old, new in m["superseded"].items():
        print(f"superseded: {old} -> {new} (stored, marked, dropped at query time)")
    for d in m["dropped_sections"]:
        print(f"dropped: {d['heading']!r} ({d['reason']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
