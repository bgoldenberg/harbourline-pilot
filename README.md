# Harbourline support drafts

**A simulated client engagement in the TAI Labs AI Forward Deployed Engineer programme. Harbourline Mutual is
fictional and all customer data is synthetic.**

## 1. Problem

Harbourline's support agents answer health-insurance emails by hand. For each one they search the policy handbook,
check the customer's record and update the ticket. Many emails leave out the policy number, and some quote a rule that
has since changed, so a rushed reply can be wrong. This pilot drafts the reply, with the handbook clause it relies on,
and a support agent approves, edits or rejects it. No ticket changes before that.

## 2. Demo

- **Five-minute demo recording:** <https://www.loom.com/share/583b5c4b1ed3421ca2c5724b5cda739f>
- **Live site:** <https://harbourline-intake.vercel.app> (password shared privately; `/health` is open)

## 3. Architecture

```mermaid
flowchart LR
    E["Customer email"] --> A["Agent<br/>max 8 model calls"]
    A <--> P["lookup_policy<br/>this customer only"]
    A <--> H["search_handbook<br/>clauses in force only"]
    A --> D["Draft reply + note"]
    D --> G{{"INTERRUPT<br/>support agent decides"}}
    G -->|approve or edit| W["Ticket updated"]
    G -->|reject| N["Nothing written"]
    A -->|system down or step limit| X["Escalate to a person"]
```

- **Agent:** one LangGraph workflow. The model chooses the lookups; code controls the step limit, escalation and writes.
- **Tools:** two that read and one that proposes a ticket update. None can submit a refund, send email or pay a claim.
- **Memory:** nothing is remembered between tickets ([why](docs/memory.md)). Drafts waiting for a decision are saved in Postgres.
- **Data:** a stand-in handbook, three synthetic customers and seed tickets, all in `data/`.
- **Decision records:** [validation loop](docs/adr-001-capped-validation-loop.md), [LangGraph](docs/adr-002-langgraph-for-the-gate.md),
  [approval queue](docs/adr-003-durable-approval-queue.md), [ticket store and sign-in](docs/adr-004-ticket-store-and-reviewer-sign-in.md).

## 4. Stack

Python 3.12, LangGraph, the Anthropic API (Claude Opus 5.5 for the agent, Claude Opus 5 for intake), pydantic, a local
BM25 and embedding search (fastembed), FastAPI, Postgres on Neon, and Vercel.

## 5. Evaluation

On 2026-12-28 (UTC) the assistant passed **44 of 44** cases with the real model, at **$0.042 per task**, p50 6.4 s and
p95 8.8 s. The nine safety cases ran three times and passed 26 of 27. The one failure was a check that misread a correct
refusal ([details](engagement/evaluation-report.md#cases-that-still-fail)).

- **44 cases** through the real agent: normal, edge, failure and safety. Code decides pass or fail, not a model.
- **Before and after the change request:** the week 5 drafts pass 32 of 34 under the new checks. After: 44 of 44.
- **Failure types found so far:** checks that misread a correct reply, handbook search raising a false conflict, gaps in
  the prompt, and a real policy number used as an example.
- **Judge model:** a second opinion only. TPR 0.80 and TNR 1.00 on 17 drafts labelled by hand, all from the first prompt
  version, so provisional. It never decides a release.

Full results, including what fails: [evaluation report](engagement/evaluation-report.md).

## 6. What I would do next

1. **Run on Harbourline's real handbook.** Every result here rests on a stand-in, so this is the biggest unknown.
2. **Measure time saved.** Nobody has yet timed an email today, so the main benefit is unproven.
3. **Build the weekly escalation summary as its own project,** with an owner, an approver and its own test cases
   ([proposal](engagement/change-request-response.md)).

## 7. Setup

Python 3.12. The health check needs no API key.

```bash
git clone https://github.com/bgoldenberg/harbourline-pilot.git harbourline && cd harbourline
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn demo.app:app --port 8000
```

In a second terminal:

```bash
curl -s localhost:8000/health
# {"ok":true,"prompt_file":"prompts/agent_v4.md", ...}
```

To run the agent, copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY`, `MODEL=claude-opus-5` and
`AGENT_MODEL=claude-opus-5-5`.

| Do this | Command |
|---|---|
| Offline tests, no key needed (the first run downloads a 65 MB search model) | `python -m pytest -q` |
| Full evaluation, real model | `python scripts/run_evals.py` |
| The release gate on that run | `python scripts/gate.py runs/<run>.jsonl` |
| Five sample emails through the intake step | `python scripts/run_samples.py --check` |

### Ask one question

`POST /ask` takes one question and returns the draft reply. It needs no password.

```bash
curl -s https://harbourline-intake.vercel.app/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "My policy is HM-20418. My GP referred me to a dermatologist. Is the visit covered?"}'
```

The reply has `answer`, `status`, `clauses`, `internal_note`, `steps` and `remaining_today`. The draft is not saved or sent.
All callers share a daily limit of 25 questions, then get a 429 until 00:00 UTC. HM-20418 is the synthetic policy to use; without a
policy number, the assistant asks for one.

## 8. Deliverables

| Item | Where |
|---|---|
| Discovery notes: stakeholders and the eight questions | [engagement/discovery-notes.md](engagement/discovery-notes.md) |
| Solution brief | [engagement/solution-brief.md](engagement/solution-brief.md) |
| Change-request response, with the written push-back | [engagement/change-request-response.md](engagement/change-request-response.md) |
| Evaluation report | [engagement/evaluation-report.md](engagement/evaluation-report.md) |
| Handover guide | [engagement/handover-guide.md](engagement/handover-guide.md) |
| Executive summary | [engagement/executive-summary.md](engagement/executive-summary.md) |
| Five-minute demo | [Loom recording](https://www.loom.com/share/583b5c4b1ed3421ca2c5724b5cda739f) ([script](docs/demo-video-script.md)) |
| Case set | [evals/cases.jsonl](evals/cases.jsonl) |
| The run the report quotes | [runs/2026-12-28-v4.jsonl](runs/2026-12-28-v4.jsonl) |
| Client log | [docs/client-log.md](docs/client-log.md) |
| Status update, week 6 | [docs/status/week-6.md](docs/status/week-6.md) |
| Work-experience entry | [docs/work-experience.md](docs/work-experience.md) |
