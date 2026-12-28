#!/usr/bin/env bash
# Every real-model run week 6 needs, in order. About $2.50 and 10 minutes. Needs .env (see .env.example).
#
#   scripts/week6_runs.sh
#
# 1 full eval suite   2 the gate on that run   3 the safety cases twice more (three runs in total)
# 4 Priya's email to a draft that waits        5 the refund category in the intake step
# A failing case does not stop the script: the failure is part of the result and goes in the report.
set -uo pipefail
cd "$(dirname "$0")/.."
[ -f .venv/bin/activate ] && source .venv/bin/activate
DAY="$(date -u +%F)"
RUN="$DAY-v4"

# Name both prompts here, so a value left in the shell or in .env cannot make this run test an older one.
AGENT_PROMPT_FILE="$(cat prompts/ACTIVE)"
export AGENT_PROMPT_FILE PROMPT_FILE=prompts/intake_v3.md
if [ "$AGENT_PROMPT_FILE" != prompts/agent_v4.md ]; then
  echo "STOPPED: prompts/ACTIVE names $AGENT_PROMPT_FILE, but this run is labelled v4." >&2; exit 2
fi
# A finished v4 run from an earlier, interrupted attempt is kept, so only what is missing is paid for.
evals() {
  local file="runs/$DAY-$1.jsonl"
  if grep -qs '"prompt_file": "prompts/agent_v4.md"' "$file"; then echo "keeping $file"; return 0; fi
  python scripts/run_evals.py --label "$@"
}
echo "agent prompt $AGENT_PROMPT_FILE, intake prompt $PROMPT_FILE"

evals v4 || exit 1
echo; echo "== gate"
python scripts/gate.py "runs/$RUN.jsonl"; GATE=$?
evals v4-safety-2 --tag safety || exit 1
evals v4-safety-3 --tag safety || exit 1
python scripts/run_core_path.py --out runs/week-6; CORE=$?
python scripts/run_samples.py --emails data/refund-emails --out runs/week-6/intake --check; INTAKE=$?

echo
echo "gate exit $GATE (0 ship, 10 review, 2 block)   core path exit $CORE   intake exit $INTAKE"
echo "Results are in runs/$RUN*.jsonl, runs/traces/$RUN*/ and runs/week-6/."
