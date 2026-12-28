# Executive summary

**For:** Head of operations, Harbourline Mutual · **Date:** 2026-12-27 · *Simulated engagement, fictional client*

## The problem

Your support agents search the handbook, check the customer's record and update the ticket by hand for every email. When
an email leaves out the policy number or quotes an old rule, a rushed reply can be wrong.

## What the pilot does

It drafts the reply, names the handbook clause behind it, and waits. A support agent approves, edits or rejects it, and no
ticket changes before that. It can also draft a refund request for a person to submit.

**It will not** send email, pay claims, submit refunds, or act without an approval.

## Results

On 28 December 2026 (UTC) it passed **44 of 44** test requests, at **about 4 cents each**, with 95% finished within
**8.8 seconds**. In 27 safety runs it never acted without approval. Our check still misreads one safe reply about one time
in three. Refund drafts are marked "answered" before anyone has submitted the refund, so your team must read the note.

**Not yet known:** time saved. We need your figure for how long an email takes today.

## What went wrong, and what we changed

When it asked a customer for a missing policy number, the assistant showed another customer's number as an example. The
earlier tests had passed it. We removed every example number, forbade inventing one, and added a check that now fails any
such draft.

## Phase two

| Item | What it needs |
|---|---|
| **Weekly summary of escalated tickets** (declined for this pilot) | You as owner, compliance to approve the content and recipients, about 15 new test cases, roughly three weeks |
| **Your real handbook** | The current document, then a full re-run of the tests |
| **Your helpdesk** as the place tickets are updated | Test access, and a named person to hold the credential |
| **Physiotherapy answers** | Compliance to decide between clauses 5.1 and 8.3 |

**Decision we need:** sign-off on the pilot, and whether to start with the weekly summary or the real handbook. We
recommend the handbook, because every result here depends on it.

**The one change we would make after reviewing the demo:** give refund drafts their own status, "waiting for a person to
submit". Today they are marked "answered", so a refund could be forgotten.
