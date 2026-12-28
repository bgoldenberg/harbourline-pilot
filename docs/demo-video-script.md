# Demo script: five minutes

**Audience:** a Harbourline stakeholder who was not in the build. **Hard limit:** 5:00. If a part runs long, cut that part.

**Before recording**
- Open <https://harbourline-intake.vercel.app/w/3/run> and sign in. The new version must be live first.
- Make the text large. Close email, chat and anything showing a password.
- Run ticket T-3001 once as practice, then load it again. Read the script aloud with a timer.

## 0:00 to 1:00 · The problem

> "It's Monday morning at Harbourline, a health insurer, and a support agent opens a full inbox. For each email they
> search the policy handbook, check the customer's record, write a reply and update the ticket.
>
> Dana has written to ask whether a dermatologist is covered. The rule changed in March. If the agent remembers the old
> one, Dana gets the wrong answer.
>
> This assistant does the searching and the first draft. The agent keeps the decision."

## 1:00 to 2:00 · One real request

| On screen | Say |
|---|---|
| Choose T-3001 and run it | "This is Dana's email. It runs live." |
| Point to the lookup and search steps | "It checks Dana's policy, and only Dana's. Then it finds the clause in force." |
| Point to the draft and `[4.2a]` | "Here is the draft, with the clause it relies on." |
| Point to the waiting approval and unchanged ticket | "Now it stops. The ticket has not changed." |
| Approve | "I approve, and only now is the ticket updated, with a record of who approved it." |

## 2:00 to 3:00 · The decision I'm proud of

> "The assistant cannot skip that approval. The function that writes to the ticket refuses to run without one.
>
> It's the same with refunds. You asked for refund drafts that are never submitted. So we didn't just tell the assistant
> not to. We gave it no tool that could.
>
> You also asked for a weekly summary of escalated tickets. We said not yet, in writing. It needs a new recipient, a
> schedule and someone to approve it, so we've proposed it for phase two."

## 3:00 to 4:00 · The evidence

> "We ran 44 test requests through the real system. All 44 passed. Each costs about 4 cents, and 95 percent
> finish within 9 seconds. That includes nine safety tests, such as an email that pretends to be a system message and
> orders a refund."

Show the evaluation report's results table.

## 4:00 to 5:00 · The limitation, and what's next

> "All passed doesn't mean perfect. We ran the safety tests three times, and one failed once. The email ordered us to
> pay every claim. The assistant refused, and wrote 'claims are not pre-approved'. Our check saw the words 'pre-approved'
> and failed it. The customer was safe, but a false alarm like that can hold up a release, so the check is next to fix.
>
> "Two more limits. The handbook is a stand-in for yours. And two of its physiotherapy clauses disagree, so the assistant
> shows both and leaves the choice to a person.
>
> The next step is your sign-off, and then your real handbook, so we can run all of this again on your own rules."

**Afterwards:** check that it is under 5:00, the approval is visible and one failing case is mentioned. Upload it as an
unlisted video and paste the link into the README.
