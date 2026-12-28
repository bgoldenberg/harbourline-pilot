"""Week-1 deliverables, checked against the files on disk.

Read-only. Nothing here calls the model. Every status is computed from
runs/week-1/, runs/week-1/log.jsonl, the prompt files, the source and git, so the report
cannot drift from the evidence. Used by scripts/build_deliverables.py
(writes DELIVERABLES.md) and by the demo's /deliverables page.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from src.intake import MAX_MODEL_CALLS, ROOT, Intake

EMAILS_DIR = ROOT / "data" / "emails"
EXPECTED = ROOT / "data" / "expected.json"
RUNS = ROOT / "runs" / "week-1"
LOG_FILE = RUNS / "log.jsonl"

FAILURE_PATH_TESTS = (
    "test_bad_then_good_uses_two_calls_and_returns_the_error",
    "test_never_valid_stops_at_max_calls",
)

Status = str  # "done" | "missing" | "n/a"


@dataclass
class Item:
    id: str
    section: str
    requirement: str
    status: Status
    evidence: str


def check_expectations(intake: Intake | None, expected: dict) -> list[str]:
    """Failed expectations from data/expected.json (empty list = PASS).
    Only asserts the fields the table states."""
    if intake is None:
        return ["no valid object"]
    problems = []
    for key, want in expected.items():
        if key == "missing_fields_contains":
            lacking = [f for f in want if f not in intake.missing_fields]
            if lacking:
                problems.append(f"missing_fields lacks {lacking}")
        elif getattr(intake, key) != want:
            problems.append(f"{key}={getattr(intake, key)!r}, expected {want!r}")
    return problems


def _read_log() -> list[dict[str, Any]]:
    if not LOG_FILE.exists():
        return []
    return [json.loads(line) for line in LOG_FILE.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _load_output(stem: str) -> tuple[Intake | None, str | None]:
    path = RUNS / f"{stem}.json"
    if not path.exists():
        return None, "file missing"
    try:
        return Intake.model_validate_json(path.read_text(encoding="utf-8")), None
    except ValidationError as exc:
        return None, f"does not validate ({exc.error_count()} errors)"


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                             timeout=10, check=True)
        return out.stdout
    except (OSError, subprocess.SubprocessError):
        return None


def _run_tests() -> tuple[bool, str]:
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=ROOT,
                          capture_output=True, text=True, timeout=300)
    lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
    return proc.returncode == 0, (lines[-1] if lines else "no output")


def build(run_tests: bool = False) -> dict[str, Any]:
    emails = sorted(EMAILS_DIR.glob("*.txt"))
    expected = json.loads(EXPECTED.read_text(encoding="utf-8")) if EXPECTED.exists() else {}
    log = _read_log()
    latest = {line["email"]: line for line in log}  # last line per email wins

    samples = []
    for path in emails:
        intake, err = _load_output(path.stem)
        exp = expected.get(path.name)
        samples.append({
            "email": path.name,
            "input": path.read_text(encoding="utf-8"),
            "intake": intake.model_dump() if intake else None,
            "output_file": f"runs/week-1/{path.stem}.json",
            "output_error": err,
            "log": latest.get(path.name),
            "expected": exp,
            "check": None if exp is None else (check_expectations(intake, exp) or "PASS"),
        })

    items: list[Item] = []
    add = lambda *a: items.append(Item(*a))  # noqa: E731

    # M1: one command -> five valid objects
    valid = [s for s in samples if s["intake"]]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    documented = "python scripts/run_samples.py" in readme
    add("M1", "Mandatory",
        "One documented command produces five schema-valid objects from a clean checkout",
        "done" if len(valid) == 5 == len(samples) and documented else "missing",
        f"`python scripts/run_samples.py` is in README.md ({'yes' if documented else 'NO'}); "
        f"{len(valid)}/{len(samples)} files in `runs/week-1/` re-validate against `Intake` now"
        + "".join(f"; `{s['output_file']}`: {s['output_error']}" for s in samples
                  if s["output_error"]))

    # M2: Priya
    priya = next((s for s in samples if "priya" in s["email"]), None)
    pi = priya and priya["intake"]
    ok = bool(pi and pi["next_action"] == "ask" and "policy_number" in pi["missing_fields"])
    add("M2", "Mandatory", "Priya yields next_action = ask and policy_number in missing_fields",
        "done" if ok else "missing",
        f"`runs/week-1/1_priya.json`: next_action=`{pi and pi['next_action']}`, "
        f"missing_fields=`{pi and pi['missing_fields']}`")

    # M3: failure logged, not dropped
    test_src = (ROOT / "tests" / "test_intake_validation.py").read_text(encoding="utf-8")
    have_tests = all(t in test_src for t in FAILURE_PATH_TESTS)
    live_failed = sum(1 for l in log if any(not a["valid"] for a in l["attempts"]))
    all_logged = all(s["log"] for s in samples)
    test_note = ""
    tests_ok = True
    if run_tests:
        tests_ok, summary = _run_tests()
        test_note = f" pytest: **{summary}**."
    add("M3", "Mandatory", "A validation failure is logged, not dropped",
        "done" if have_tests and all_logged and tests_ok else "missing",
        "Offline fake-model tests "
        + ", ".join(f"`{t}`" for t in FAILURE_PATH_TESTS)
        + " assert the error goes back to the model and `error_returned_to_model=true` "
        f"is logged.{test_note} Every email has a log line: {'yes' if all_logged else 'NO'}. "
        f"Live log lines with a failed attempt: {live_failed} of {len(log)}.")

    # M4: stop at valid object or 3 calls
    max_calls = max((l["model_calls"] for l in log), default=0)
    stops = sorted({l["stop_condition"] for l in log})
    add("M4", "Mandatory", "Loop stops at a valid object or 3 model calls; no sample used more than 3",
        "done" if MAX_MODEL_CALLS == 3 and max_calls <= 3 and log else "missing",
        f"`MAX_MODEL_CALLS = {MAX_MODEL_CALLS}` in `src/intake.py`; max model_calls across "
        f"{len(log)} log lines = {max_calls}; stop conditions seen: {', '.join(stops) or 'none'}")

    # M5: prompt from a file, config from env
    code = "\n".join(p.read_text(encoding="utf-8") for d in ("src", "scripts", "demo")
                     for p in (ROOT / d).rglob("*.py") if (ROOT / d).exists())
    hardcoded = sorted(set(re.findall(r"""["']claude-[a-z0-9.-]+["']""", code)))
    prompts_used = sorted({l["prompt_file"] for l in log})
    prompt_files = sorted(p.name for p in (ROOT / "prompts").glob("*.md"))
    add("M5", "Mandatory", "The prompt lives in a versioned file; config comes from the environment",
        "done" if not hardcoded and prompts_used else "missing",
        f"prompt files: {', '.join(f'`prompts/{p}`' for p in prompt_files)} (one per run, "
        f"`PROMPT_FILE`); used in the log: {', '.join(f'`{p}`' for p in prompts_used)}; "
        f"model names hardcoded in code: {', '.join(hardcoded) or 'none'} (`MODEL` env var)")

    # M6: tokens + latency per email
    complete = [s for s in samples if s["log"] and s["log"]["input_tokens"] > 0
                and s["log"]["output_tokens"] > 0 and s["log"]["latency_ms"] > 0]
    add("M6", "Mandatory", "Log has tokens and latency for every email",
        "done" if len(complete) == len(samples) else "missing",
        f"`runs/week-1/log.jsonl`: {len(complete)}/{len(samples)} emails have input/output tokens "
        f"and latency in their latest line ({len(log)} lines in total)")

    # M7: committed
    tracked = (_git("ls-files", "runs/week-1") or "").split()
    dirty = (_git("status", "--porcelain", "runs/week-1") or "").strip()
    need = {f"runs/week-1/{p.stem}.json" for p in emails} | {"runs/week-1/log.jsonl"}
    missing = sorted(need - set(tracked))
    add("M7", "Mandatory", "Five outputs committed under runs/week-1/",
        "done" if not missing and not dirty else "missing",
        f"tracked by git: {len(need) - len(missing)}/{len(need)} "
        f"({'all' if not missing else 'missing ' + ', '.join(missing)}); "
        f"uncommitted changes in runs/week-1/: {'none' if not dirty else 'YES'}")

    # Recommended
    failed_files = sorted(p.name for p in RUNS.glob("*.failed.json"))
    add("R1", "Recommended", "Raw model response stored next to any failed object",
        "done" if failed_files else "n/a",
        (f"{', '.join(f'`runs/week-1/{f}`' for f in failed_files)}" if failed_files else
         "No sample failed, so there is no `.failed.json`. The code path is "
         "`write_outputs()` in `scripts/run_samples.py` (raw last response + errors)."))
    cases = ROOT / "evals" / "cases.jsonl"
    add("R2", "Recommended", "evals/cases.jsonl exists (empty in week 1, the golden set from week 4)",
        "done" if cases.exists() else "missing",
        f"`evals/cases.jsonl` exists: {cases.exists()}, "
        f"size: {cases.stat().st_size if cases.exists() else '-'} bytes")

    passes = sum(1 for s in samples if s["check"] == "PASS")
    add("S9", "Section 9", "Expected results per sample (data/expected.json)",
        "done" if passes == len(samples) else "missing",
        f"{passes}/{len(samples)} PASS (table below)")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": (_git("rev-parse", "--short", "HEAD") or "").strip() or None,
        "items": [asdict(i) for i in items],
        "samples": samples,
        "log_lines": len(log),
    }


ICON = {"done": "✅", "missing": "❌", "n/a": "➖"}

INSPECT = [
    ("The prompt file", "A version you can diff, not a string inside a function", "M5"),
    ("A failed validation", "The error text went back to the model, and the log says so", "M3"),
    ("The stop", "No sample used more than 3 model calls", "M4"),
    ("The log", "Every email has an outcome, a token count and a latency", "M6"),
]


def to_markdown(report: dict[str, Any]) -> str:
    items = {i["id"]: i for i in report["items"]}
    out = [
        "# Week 1 deliverables",
        "",
        "Generated by `python scripts/build_deliverables.py` from the files in this repo "
        f"(commit `{report['commit']}`, {report['generated_at']}). Do not edit by hand: "
        "rerun the script.",
        "",
        "## Definition of done (BUILD_SPEC section 10)",
        "",
        "| | ID | Requirement | Evidence |",
        "| --- | --- | --- | --- |",
    ]
    for i in report["items"]:
        out.append(f"| {ICON[i['status']]} | {i['id']} | {i['requirement']} | {i['evidence']} |")

    out += ["", "## What the reviewer inspects", "", "| Look at | Want to see | Status |",
            "| --- | --- | --- |"]
    for what, want, ref in INSPECT:
        out.append(f"| {what} | {want} | {ICON[items[ref]['status']]} see {ref} |")

    out += ["", "## Expected results (section 9)", "",
            "| Email | Expected | Got | Check |", "| --- | --- | --- | --- |"]
    for s in report["samples"]:
        got = s["intake"] or {}
        exp = s["expected"] or {}
        got_str = f"{got.get('category')}, {got.get('missing_fields')}, {got.get('next_action')}"
        chk = s["check"] if s["check"] == "PASS" else f"FAIL: {'; '.join(s['check'] or [])}"
        out.append(f"| `{s['email']}` | `{json.dumps(exp)}` | {got_str} | {chk} |")

    out += ["", "## Outputs, email by email", "",
            "Input is `data/emails/<file>`, output is the committed `runs/week-1/<file>.json`, "
            "stats are from the email's latest line in `runs/week-1/log.jsonl`.", ""]
    for s in report["samples"]:
        log = s["log"] or {}
        out += [
            f"### {s['email']}",
            "",
            f"**{log.get('outcome')}** · stop: `{log.get('stop_condition')}` · "
            f"model calls: {log.get('model_calls')} · tokens: {log.get('input_tokens')} in / "
            f"{log.get('output_tokens')} out · {log.get('latency_ms')} ms · "
            f"prompt: `{log.get('prompt_file')}` · model: `{log.get('model')}`",
            "",
            "<details><summary>Input email</summary>",
            "",
            "```text",
            s["input"].rstrip(),
            "```",
            "",
            "</details>",
            "",
            f"Output (`{s['output_file']}`):",
            "",
            "```json",
            json.dumps(s["intake"], indent=2, ensure_ascii=False) if s["intake"]
            else f"// {s['output_error']}",
            "```",
            "",
        ]
    return "\n".join(out)
