#!/usr/bin/env bash
# Deploy to production ONLY if the eval gate says ship.
#
#   scripts/deploy.sh                      run the full eval suite (real model, about $1.60), gate, deploy
#   scripts/deploy.sh runs/<run>.jsonl     use a run you already made (it must be of the prompt you are shipping)
#   scripts/deploy.sh --dry-run            do everything except the deploy
#   scripts/deploy.sh --approve-review     proceed on a yellow gate after you have read a sample of traces
#
# Order: 1 eval run  2 gate (reads only the run file + runs/last_run.jsonl)  3 prompt check
#        4 vercel deploy --prod  5 /health must answer fast and report the prompt that was evaluated
#        6 only then: runs/last_run.jsonl = this run, one line appended to runs/deploys.jsonl
#
# Exit: 0 shipped (or dry run ok) | 1 blocked / refused / health failed | 2 bad usage
# Rollback: scripts/rollback.sh prompts/<previous>.md [--deploy]
set -euo pipefail
cd "$(dirname "$0")/.."

DEPLOY_URL="${DEPLOY_URL:-https://harbourline-intake.vercel.app}"
DRY=0; APPROVE_REVIEW=0; RUN_FILE=""
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --approve-review) APPROVE_REVIEW=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    -*) echo "unknown option $arg" >&2; exit 2 ;;
    *) RUN_FILE="$arg" ;;
  esac
done
[ -f .venv/bin/activate ] && source .venv/bin/activate

# 1. eval run (unless the caller supplied one)
if [ -z "$RUN_FILE" ]; then
  LABEL="deploy-$(date -u +%H%M%S)"
  echo "== 1/5 running the eval suite (label $LABEL)"
  python scripts/run_evals.py --label "$LABEL"
  RUN_FILE="runs/$(date -u +%F)-$LABEL.jsonl"
else
  echo "== 1/5 using the run you gave: $RUN_FILE"
fi
[ -f "$RUN_FILE" ] || { echo "no such run file: $RUN_FILE" >&2; exit 2; }

# 2. the gate
echo; echo "== 2/5 gate"
set +e
python scripts/gate.py "$RUN_FILE" --baseline runs/last_run.jsonl
GATE=$?
set -e
case "$GATE" in
  0) DECISION=ship ;;
  10)
    if [ "$APPROVE_REVIEW" = 1 ]; then DECISION=review-approved
    else echo; echo "YELLOW: a person must read a sample of traces first (python3 scripts/show_trace.py --failed)."
         echo "Then re-run with --approve-review."; exit 1; fi ;;
  *) echo; echo "BLOCKED: the deploy did not happen. Nothing was changed."; exit 1 ;;
esac

# 3. ship what was evaluated: the run's prompt fingerprint must equal the prompt this checkout would serve
echo; echo "== 3/5 prompt check"
read -r PROMPT_FILE PROMPT_SHA <<EOF
$(python - <<'PY'
from src.config import load_agent_config, prompt_fingerprint
c = load_agent_config()
print(c.agent_prompt_file, prompt_fingerprint(c.agent_prompt_file))
PY
)
EOF
RUN_SHA="$(python -c "import json,sys; print(json.loads(open(sys.argv[1]).readline())['prompt_sha'])" "$RUN_FILE")"
if [ "$RUN_SHA" != "$PROMPT_SHA" ]; then
  echo "REFUSED: the run evaluated prompt $RUN_SHA but this checkout would serve $PROMPT_FILE ($PROMPT_SHA)." >&2
  exit 1
fi
echo "ok: $PROMPT_FILE ($PROMPT_SHA) is the prompt the suite ran with"
if ! git diff --quiet HEAD -- src prompts data demo evals 2>/dev/null; then
  echo "note: uncommitted changes in src/prompts/data/demo/evals will be deployed as they are on disk"
fi

if [ "$DRY" = 1 ]; then
  echo; echo "DRY RUN: gate=$DECISION. Would run: vercel deploy --prod --yes, then check $DEPLOY_URL/health"
  exit 0
fi

# 4. deploy
echo; echo "== 4/5 vercel deploy --prod"
vercel deploy --prod --yes

# 5. health: fast, no model call, and it must name the prompt we evaluated
echo; echo "== 5/5 health check on $DEPLOY_URL"
OK=0
for i in 1 2 3 4 5 6; do
  OUT="$(curl -s -m 10 -w '\n%{time_total}' "$DEPLOY_URL/health" || true)"
  BODY="$(echo "$OUT" | head -1)"; SECS="$(echo "$OUT" | tail -1)"
  if echo "$BODY" | grep -q "\"prompt_sha\": *\"$PROMPT_SHA\""; then OK=1; break; fi
  sleep 5
done
MS="$(python -c "print(round(float('${SECS:-0}')*1000))")"
if [ "$OK" != 1 ]; then
  echo "HEALTH FAILED: $BODY" >&2
  echo "Roll back now: scripts/rollback.sh prompts/<previous>.md --deploy" >&2
  exit 1
fi
echo "ok: $BODY  (${MS} ms)"

# 6. record: this run becomes the baseline the next deploy is compared against
cp "$RUN_FILE" runs/last_run.jsonl
python - "$RUN_FILE" "$DECISION" "$PROMPT_FILE" "$PROMPT_SHA" "$DEPLOY_URL" "$MS" <<'PY'
import json, subprocess, sys, datetime
run, decision, pf, sha, url, ms = sys.argv[1:7]
rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
with open("runs/deploys.jsonl", "a") as f:
    f.write(json.dumps({"at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                        "run_file": run, "gate": decision, "prompt_file": pf, "prompt_sha": sha,
                        "url": url, "health_ms": int(ms), "git_head": rev}) + "\n")
PY
echo; echo "SHIPPED. Baseline is now $RUN_FILE (runs/last_run.jsonl). Roll back with scripts/rollback.sh."
