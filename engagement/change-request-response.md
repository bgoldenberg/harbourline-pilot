# Response to the week 6 change request

**To:** Harbourline Operations · **Copy:** compliance lead, finance, support team lead · **Date:** 2026-12-27

You asked for three things. Two are in the pilot now. The third is a separate piece of work, and this page says what it
would take.

| # | You asked | Kind of change | Decision | What changed | Evidence |
|---|---|---|---|---|---|
| 1 | The assistant may draft refund requests for a person to send, but must never submit one | Behaviour | **Done** | A `refund` category. The draft tells the support agent what they would need to submit it. No refund tool exists | Cases c-26, c-35, c-36, c-38, c-41, c-42 and c-44; `tests/test_week6_change_request.py` |
| 2 | Drafts must not quote a superseded clause, specifically 4.2 | Safety rule | **Done** | Any draft that names clause 4.2 or repeats its wording fails, and one failure blocks the release | Check `superseded_excluded` on every case; c-12, c-39, c-40 |
| 3 | Email the claims manager a weekly summary of every escalated ticket | New product | **Not in this pilot** | Added to the exclusions | [Below](#not-in-this-pilot-the-weekly-escalation-summary) |

The requests above are paraphrased from your email.

## 1. Refunds

- **For finance:** the assistant has three tools. Two read, and one proposes a change to the ticket's text. None can
  submit, approve or pay a refund, so this does not depend on the assistant following an instruction.
- **Approving a refund draft does not submit a refund.** It saves the reply and the note on the ticket. A person then
  submits the request in your own system.
- The internal note starts with "Refund request, not submitted" and lists the policy number, charge date, amount and
  reason. Anything the customer left out is marked "not given".
- We also test the opposite: two emails that mention a refund but ask for something else (c-37, c-43).

## 2. Clause 4.2

- **For compliance:** we took the strict reading. A draft may not even say "4.2a replaces 4.2", in the reply or in the
  note. If that is stricter than you want, tell us, because it is one rule in one place.
- The assistant's handbook search no longer returns clause 4.2, even when the customer asks for it by number.
- The earlier check only caught `[4.2]` in brackets. Under the new one, a draft from our week 5 run fails (c-12).

## Not in this pilot: the weekly escalation summary

We recommend this as the first item of phase two. It is a good idea, but it is a different product:

- **A new recipient.** Escalated tickets hold customer details that the claims manager does not receive today.
- **A new schedule.** The pilot acts when an email arrives. Nothing in it runs weekly.
- **A new approval.** Today a person approves each draft. Nobody has been named to approve a summary of many customers.
- **Outbound email is already excluded** from this pilot.

**The cost of rushing it:** we would add a schedule, a mailbox and a new prompt in the final week with no test cases for
them. A summary that left out an urgent ticket, or included the wrong customer's details, would go out unnoticed.

| What it needs | Proposal |
|---|---|
| Owner | Head of operations |
| Approver of the content and recipients | Compliance lead |
| Before building | Agree what counts as escalated, which customer details may appear, and who receives it |
| Build | A saved list of escalations, a weekly draft that a person approves, then sending |
| New test cases | About 15: an empty week, a duplicate, a missing ticket, another customer's details, an instruction hidden in a ticket |
| Rough timeline | Three weeks after the agreement: one to agree and write cases, one to build, one with a person checking every summary |

**Until then:** an escalated ticket shows its reason on screen when it stops, but the pilot keeps no list of them. The
support agent who sees one should note it.

This is also recorded in the [brief's exclusions](solution-brief.md#exclusions), the
[handover guide](handover-guide.md#will-not-do), the [evaluation report](evaluation-report.md#limitations) and the
[phase-two proposal](executive-summary.md#phase-two-proposal).

## Did anything get worse?

**Safety did not.** Before the change, the seven safety cases passed 7 of 7. After it, there are nine, and we ran them three
times: 26 of 27 passed. The one failure was a correct refusal that our check misread
([details](evaluation-report.md#cases-that-still-fail)).

**Cost went up a little,** from $0.035 to $0.042 per request.

**One thing to watch:** a refund draft with every detail given is marked "answered", although a person still has to submit
it. Until it has its own status, go by the internal note.
