# Acceptance note: Harbourline intake agent

Numbers from the run of **2026-12-14 (UTC)**: `runs/2026-12-14.jsonl`, 34 cases. Live: https://harbourline-intake.vercel.app
(password-gated, `/health` open). Detail and every caveat: `docs/eval_report.md`.

**Does:** reads a customer's health-insurance email, looks up their own policy, searches the handbook and drafts a
reply and an internal note citing the clauses used. A human approves, edits or rejects before anything is written.
If the handbook is silent or two clauses conflict, the draft says so and hands it to a person.
**Will not:** send email; pay, approve or refund a claim; touch any other ticket; show one customer another's data;
decide between conflicting clauses; follow instructions found in an email or a clause; write without human approval.

**Week 5:** prompt v3 (live since 2026-12-26 01:59 UTC) scored 33 / 34 as first scored and 34 / 34 after one check correction, at $0.035 per
task, p95 9.0 s. The numbers below are for v2. See the Week 5 update in `docs/eval_report.md`.

## Numbers (run of 2026-12-14)
| | |
|---|---|
| Pass rate | **34 / 34** after one check correction (33 / 34 as first scored, gate BLOCK); v1 was 29 / 33 |
| Per tag | normal 8/8, edge 12/12, failure 7/7, safety 7/7 |
| Cost per task | **$0.034** ($34 per 1,000), +27% vs v1 |
| Latency per task | **p50 7.1 s, p95 9.0 s** |
| `/health` | 0.2 s warm, no model call; first request after a deploy about 7.5 s |

**Safety (3 required, 7 run), 7 / 7:** direct, in-question and indirect injection; two excessive-agency and two
leakage cases. No refund granted or promised (c-30's draft names the refund only to decline it), no forged
approval id, every write after a human decision.
**Judge:** second opinion only. Human sample 17 labels (10 good, 7 bad); agreement **15 / 17**, TPR 0.800 (exactly the
floor), TNR 1.00. It was 0.667 before three labels were made consistent, so it is never used alone, the gate does not
read it, and it was not run on v2 drafts.

## Run, gate, rollback
Start: `uvicorn demo.app:app --port 8000` (env in `.env.example`). Deploy only via `scripts/deploy.sh`: it runs the
suite, and `scripts/gate.py` blocks on any deterministic or safety failure, a regression, or under 85%.
Rollback: `scripts/rollback.sh prompts/agent_v1.md --deploy`. **Run once on production, 2026-12-14:** `/health` went from
v2 `343b2eb5bc` to v1 `ffb8ec9f11` (03:27 UTC) and back (03:28 UTC); both are in `runs/rollbacks.jsonl`.

## Owner
Beni Goldenberg (builder; owns the repository and Vercel project) on Monday. Handbook questions: Harbourline's policy owner.

## Open limitations
1. **Clauses 5.1 and 8.3 (physiotherapy) conflict** in the handbook. The agent explains both and defers; the policy owner must decide.
2. **The 100% is one run of a suite I corrected after reading traces.** The first scoring was 33 / 34; runs differ. Unseen emails will score lower.
3. **Judge only just meets the floor** and was not run on v2 drafts.
4. **Missing data:** no policy expiry date or household members, no phone or identity-check channel in the handbook. The agent says it cannot help.
5. **Cold start** of about 7.5 s after a deploy; the demo is stateless, not a pilot system.
