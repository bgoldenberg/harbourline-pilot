#!/usr/bin/env bash
# Put an earlier prompt file back as the active one. No eval run, no gate: a rollback has to be fast.
#
#   scripts/rollback.sh prompts/agent_v1.md                 switch locally (prompts/ACTIVE) and verify
#   scripts/rollback.sh prompts/agent_v1.md --deploy        ...and redeploy to production, then verify /health there
#   scripts/rollback.sh prompts/agent_v1.md --reason "why"  free text kept in runs/rollbacks.jsonl
#
# How you know it worked: GET /health reports prompt_file and prompt_sha. The script prints the sha before
# and after and checks the new one (locally always; on production with --deploy).
# To roll back the code and not just the prompt: `vercel rollback` (previous deployment) or git revert.
#
# Exit: 0 done and verified | 1 verification failed | 2 bad usage
set -euo pipefail
cd "$(dirname "$0")/.."

DEPLOY_URL="${DEPLOY_URL:-https://harbourline-intake.vercel.app}"
LOCAL_URL="${LOCAL_URL:-}"            # e.g. http://127.0.0.1:8000 to also verify a running local server
TARGET=""; DEPLOY=0; REASON=""
while [ $# -gt 0 ]; do
  case "$1" in
    --deploy) DEPLOY=1 ;;
    --reason) shift; REASON="${1:-}" ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    -*) echo "unknown option $1" >&2; exit 2 ;;
    *) TARGET="$1" ;;
  esac
  shift
done
[ -n "$TARGET" ] || { echo "usage: scripts/rollback.sh prompts/<file>.md [--deploy] [--reason TEXT]" >&2; exit 2; }
case "$TARGET" in prompts/*.md) ;; *) echo "the prompt must be a file under prompts/" >&2; exit 2 ;; esac
[ -f "$TARGET" ] || { echo "no such prompt file: $TARGET" >&2; exit 2; }
[ -f .venv/bin/activate ] && source .venv/bin/activate

fingerprint() { python -c "from src.config import prompt_fingerprint as f; print(f('$1'))"; }
FROM="$(python -c "from src.config import active_prompt_file as a; print(a('prompts/agent_v4.md'))")"
FROM_SHA="$(fingerprint "$FROM")"; TO_SHA="$(fingerprint "$TARGET")"
echo "active now: $FROM ($FROM_SHA)"
echo "rolling to: $TARGET ($TO_SHA)"

printf '%s\n' "$TARGET" > prompts/ACTIVE
python - "$FROM" "$FROM_SHA" "$TARGET" "$TO_SHA" "$REASON" "$DEPLOY" <<'PY'
import json, sys, datetime
f, fs, t, ts, reason, dep = sys.argv[1:7]
with open("runs/rollbacks.jsonl", "a") as fh:
    fh.write(json.dumps({"at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                         "from": f, "from_sha": fs, "to": t, "to_sha": ts, "reason": reason,
                         "deployed": dep == "1"}) + "\n")
PY

check() {   # $1 = base URL; succeeds when /health reports the new sha
  local out
  out="$(curl -s -m 10 -w '\n%{time_total}' "$1/health" || true)"
  echo "  $1/health -> $(echo "$out" | head -1)  ($(python -c "print(round(float('$(echo "$out" | tail -1)' or 0)*1000))") ms)"
  echo "$out" | head -1 | grep -q "\"prompt_sha\": *\"$TO_SHA\""
}

STATUS=0
python - "$TARGET" "$TO_SHA" <<'PY' || STATUS=1
import sys
from src.config import load_agent_config, prompt_fingerprint
c = load_agent_config()
ok = c.agent_prompt_file == sys.argv[1] and prompt_fingerprint(c.agent_prompt_file) == sys.argv[2]
print(f"  config now resolves to {c.agent_prompt_file}: {'ok' if ok else 'MISMATCH (is AGENT_PROMPT_FILE set in the environment?)'}")
sys.exit(0 if ok else 1)
PY
if [ -n "$LOCAL_URL" ]; then check "$LOCAL_URL" || STATUS=1; fi

if [ "$DEPLOY" = 1 ]; then
  echo "== vercel deploy --prod"
  vercel deploy --prod --yes
  ok=0; for i in 1 2 3 4 5 6; do if check "$DEPLOY_URL"; then ok=1; break; fi; sleep 5; done
  [ "$ok" = 1 ] || STATUS=1
else
  echo "(production not touched. To roll production back too: re-run with --deploy)"
fi
[ "$STATUS" = 0 ] && echo "ROLLBACK OK: $TARGET is active." || { echo "ROLLBACK NOT VERIFIED" >&2; exit 1; }
