#!/usr/bin/env python3
"""Run every sample email through the intake loop. The one documented command.

    python scripts/run_samples.py            # five emails -> runs/week-1/
    python scripts/run_samples.py --check    # also compare with data/expected.json

stdout : one JSON object per email, one per line.
stderr : diagnostics, --check results, and the summary.
runs/week-1/ : <stem>.json (valid object) or <stem>.failed.json (raw last response +
               errors), plus one line per email appended to runs/week-1/log.jsonl.

Exit code is 0 only if every email produced a valid Intake (and, with --check,
every stated expectation held).
"""

from __future__ import annotations

import argparse
import json
import logging
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import anthropic  # noqa: E402

from src.config import ConfigError, load_config  # noqa: E402
from src.deliverables import check_expectations  # noqa: E402
from src.intake import RunResult, run_traced  # noqa: E402
from src.logging_setup import setup_logging  # noqa: E402

log = logging.getLogger("run_samples")

EMAILS_DIR = ROOT / "data" / "emails"
EXPECTED = ROOT / "data" / "expected.json"
RUNS = ROOT / "runs" / "week-1"
LOG_FILE = RUNS / "log.jsonl"


def write_outputs(path: pathlib.Path, res: RunResult) -> None:
    ok_file = RUNS / f"{path.stem}.json"
    failed_file = RUNS / f"{path.stem}.failed.json"
    # Never leave a stale file from an earlier run next to this run's result.
    for stale in (ok_file, failed_file):
        stale.unlink(missing_ok=True)

    if res.intake is not None:
        ok_file.write_text(res.intake.model_dump_json(indent=2) + "\n", encoding="utf-8")
    elif res.outcome == "failed":
        failed_file.write_text(json.dumps({
            "email": path.name,
            "outcome": res.outcome,
            "stop_condition": res.stop_condition,
            "model_calls": res.model_calls,
            "validation_errors": res.last_errors,
            "raw_last_response": res.raw_last_response,
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # api_error: no object written; the log line records what happened.

    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(res.log_record(path.name), ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true",
                        help="compare results with data/expected.json, or expected.json in --emails")
    parser.add_argument("--emails", type=pathlib.Path, help="folder of .txt emails (default data/emails)")
    parser.add_argument("--out", type=pathlib.Path, help="output folder (default runs/week-1)")
    args = parser.parse_args()
    global EMAILS_DIR, EXPECTED, RUNS, LOG_FILE
    if args.emails:
        EMAILS_DIR, EXPECTED = args.emails.resolve(), args.emails.resolve() / "expected.json"
    if args.out:
        RUNS, LOG_FILE = args.out.resolve(), args.out.resolve() / "log.jsonl"

    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    setup_logging(config.log_level)

    paths = sorted(EMAILS_DIR.glob("*.txt"))
    if not paths:
        print(f"No emails found in {EMAILS_DIR}", file=sys.stderr)
        return 2
    RUNS.mkdir(parents=True, exist_ok=True)

    client = anthropic.Anthropic(api_key=config.api_key)
    results: list[tuple[pathlib.Path, RunResult]] = []

    for path in paths:
        res = run_traced(path.read_text(encoding="utf-8"), email_id=path.name,
                         client=client, config=config)
        write_outputs(path, res)
        results.append((path, res))
        print(json.dumps({
            "email": path.name,
            "outcome": res.outcome,
            "stop_condition": res.stop_condition,
            "model_calls": res.model_calls,
            "intake": res.intake.model_dump() if res.intake else None,
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "latency_ms": res.latency_ms,
        }, ensure_ascii=False), flush=True)

    all_valid = all(r.outcome == "valid" for _, r in results)
    all_pass = True

    if args.check:
        expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
        print(f"\ncheck against {EXPECTED.relative_to(ROOT) if EXPECTED.is_relative_to(ROOT) else EXPECTED}", file=sys.stderr)
        for path, res in results:
            if path.name not in expected:
                print(f"  SKIP  {path.name} (no expectation)", file=sys.stderr)
                continue
            problems = check_expectations(res.intake, expected[path.name])
            all_pass &= not problems
            line = f"  PASS  {path.name}" if not problems else \
                f"  FAIL  {path.name}: " + "; ".join(problems)
            print(line, file=sys.stderr)

    valid = sum(r.outcome == "valid" for _, r in results)
    print(
        f"\n{valid}/{len(results)} valid | "
        f"{sum(r.model_calls for _, r in results)} model calls | "
        f"{sum(r.input_tokens for _, r in results)} in + "
        f"{sum(r.output_tokens for _, r in results)} out tokens | "
        f"{sum(r.latency_ms for _, r in results)} ms",
        file=sys.stderr,
    )
    return 0 if all_valid and all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
