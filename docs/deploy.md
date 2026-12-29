# Deploying the demo to Vercel

The hosted demo is the same FastAPI app as `uvicorn demo.app:app`, with a
password in front. It's for graders and reviewers. The graded evidence is still
the committed `runs/` folders and the tests (tags `week-1`, `week-3`, `week-3-v2`).

## What differs from the local server

| | Local (`uvicorn demo.app:app`) | Hosted (Vercel) |
|---|---|---|
| Access | open (no `DEMO_PASSWORD`) | password gate, signed 7-day cookie (`demo/gate.py`); **fails closed** (503) if `DEMO_PASSWORD` is unset |
| Week 3 runs | background thread, the trace fills in live (`/api/w3/runs`) | one request per step (`/api/w3/sync/*`), see below |
| Deliverables tabs | computed live from files, git and tests | snapshot from `demo/deliverables_snapshot.json` (no git or tests on Vercel) |
| Week 2 search | local embedder from the fastembed cache | same; the model (~65 MB) downloads to `/tmp` on a cold start |

### One question without the password

`POST /ask` (`demo/ask.py`) is the only paid route outside the password gate. It takes `{"question": "..."}` and is open to
anyone, so a daily limit caps its cost: 25 questions per UTC day over all callers. Each question takes one slot in Postgres
(`src/ask_limit.py`) before the model is called, even if the run then fails. Without the database it returns 503. Anyone can
use up the day's questions; the password-protected site keeps working if they do.

Run `db/003_ask_usage.sql` before the first deploy. To switch it off, set `ASK_DAILY_LIMIT` to 0 and redeploy.

### Week 3 without server memory

On Vercel two requests may land on different instances, and nothing survives
after a response. A run paused at the approval gate therefore waits in Postgres
(`src/approvals.py`, [ADR 3](adr-003-durable-approval-queue.md)):

1. `POST /api/w3/sync/start` runs the graph until it pauses at the gate (or
   ends), saves the draft as one `approvals` row, and returns its `draft_id`.
2. `GET /api/w3/drafts` lists waiting drafts, so any reviewer can open one.
3. `POST /api/w3/sync/decide` rebuilds the graph at the gate from the row. The
   decision must claim the row (`pending` to `approved` or `rejected`, in one
   conditional update) before `execute` can write. A second decision, an expired
   draft or a changed ticket gets a 409 and writes nothing.

The app returns 503 for these routes if `DATABASE_URL` is unset on Vercel.

A visitor's run uses a throwaway ticket. A signed-in reviewer's run uses the saved
tickets, and the decision and the ticket change commit together
([ADR 4](adr-004-ticket-store-and-reviewer-sign-in.md)). To add or remove a reviewer:

```sql
INSERT INTO reviewers (email, name) VALUES ('<lower-case email>', '<name>');
UPDATE reviewers SET active = false WHERE email = '<lower-case email>';
```

## One-time setup (you)

Set these Vercel project environment variables (Production and Preview):

| Name | Value |
|---|---|
| `DEMO_PASSWORD` | the password reviewers will use |
| `SESSION_SECRET` | a long random string (`python -c "import secrets; print(secrets.token_urlsafe(32))"`) |
| `ANTHROPIC_API_KEY` | your key |
| `DATABASE_URL` | the pooled Postgres connection string; run the files in `db/` on it in order |
| `NEON_AUTH_BASE_URL` | set by the Neon integration; sends reviewers their sign-in code |
| `MODEL` | `claude-opus-5` (week 1 intake; Opus 5.5 rejects its forced tool_choice) |
| `AGENT_MODEL` | `claude-opus-5-5` (week 3 agent) |

Optional: `ASK_DAILY_LIMIT` (default 25), `STEP_BUDGET`, `SANDBOX_TIMEOUT_S`, `APPROVAL_TTL_HOURS`, `APPROVAL_RETENTION_DAYS` (defaults in `src/config.py`).

Also set a monthly spend limit on the Anthropic workspace this key belongs to.
It's the backstop if the password leaks.

```bash
vercel env add DEMO_PASSWORD
vercel env add SESSION_SECRET
vercel env add ANTHROPIC_API_KEY
vercel env add DATABASE_URL
vercel env add MODEL
vercel env add AGENT_MODEL
```

## Each deploy (week 4: through the eval gate)

Pushing to GitHub no longer deploys: `vercel.json` sets `"git": {"deploymentEnabled": false}`, so the only
way to production is `scripts/deploy.sh`, which runs the eval suite and refuses on a failing gate.

```bash
python scripts/snapshot_deliverables.py   # runs the tests, writes demo/deliverables_snapshot.json
scripts/deploy.sh --dry-run               # eval run + gate + prompt check, no deploy
scripts/deploy.sh                         # the same, then vercel deploy --prod and a /health check
scripts/rollback.sh prompts/agent_v1.md --deploy   # put an earlier prompt back, redeploy, verify /health
```

A preview deploy for a manual look is still `vercel deploy` (not production).

Files: `app.py` (entrypoint), `vercel.json` (300 s limit; excludes tests and
`.venv`), `.vercelignore`, `.python-version` (3.12). Vercel installs the root
`requirements.txt`.

## Cost

| Piece | Monthly |
|---|---|
| Vercel Hobby | $0 |
| Week 1 run (`claude-opus-5`) | a few cents per email |
| Week 3 run (`claude-opus-5-5`, 2-3 model steps) | a few cents per ticket |
| Week 2 | $0 (local embedder, no model call) |
| `POST /ask` | about $0.04 per question, so about $1 a day at the default limit |
