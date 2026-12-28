# Harbourline pilot: status, week 5

**To:** support team lead (champion), head of operations (sponsor) · **Date:** 2026-12-25 · Sent with the week 5 submission

## Done

- The solution brief is rewritten around the support agent, with four checks that can be re-run and seven exclusions.
- Priya's email now runs from start to finish with the real model. The draft cites the current clause (4.2a), asks for
  the missing policy number and waits for approval. It took 14.2 seconds and cost $0.06.
- That run showed a flaw: the agent gave another customer's policy number as an example. It is fixed, and a test now
  catches it. The live demo has the fix.
- The latest full test run (25 December, 34 requests) passed 33 as first scored, and 34 after we corrected a check that
  misread a correct reply. It cost $0.035 per request, and 95% finished within 9.0 seconds.

## Next

1. Lock the brief once your answers are in.
2. Week 6: take in your change request, re-run all the tests, record the demo and write the handover guide.

## Risks

| Risk | Our response |
| --- | --- |
| Clauses 5.1 and 8.3 disagree on physiotherapy, so those questions cannot be fully answered | The draft shows both and leaves the choice to a person until you decide |
| Time saved cannot be shown, because we do not know how long an email takes today | We need your figure (Q-3 below) |
| Our handbook is a stand-in, so results may change with the real one | Re-run the search index and all 34 tests when we receive it |

## Decisions needed

All eight discovery questions are open. We need each answer before week 6 starts.

| Question | Owner | Deadline |
| --- | --- | --- |
| Who can stop this pilot, and what would make them do it? (Q-1) | Head of operations | Before week 6 starts |
| Which three or four numbers would you sign off on? The brief proposes four checks. (Q-2) | Head of operations | Before week 6 starts |
| How long does an agent spend on an email like Priya's, and which step is slowest? (Q-3) | Support team lead | Before week 6 starts |
| Clauses 5.1 and 8.3 give different physiotherapy limits and referral rules. Which one may agents send? And does 4.2a always replace 4.2? (Q-4) | Compliance lead | Before week 6 starts |
| Who may approve a ticket change, how long may a draft wait, and how long may we keep ticket text? (Q-5) | Compliance lead | Before week 6 starts |
| Which wrong answer would do the most harm: an old clause, another member's details, or a promised payment? (Q-6) | Compliance lead | Before week 6 starts |
| Who notices a wrong reply today, and how? (Q-7) | Support team lead | Before week 6 starts |
| Which request types belong in the pilot, and what do you want to see in the demo? (Q-8) | Head of operations | Before week 6 starts |
