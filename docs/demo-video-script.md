# Demo script: five minutes

**Audience:** a Harbourline stakeholder who was not in the build. **Hard limit:** 5:00. If a part runs long, cut that part.

**Before recording**
- Open <https://harbourline-intake.vercel.app/w/3/run> and sign in.
- In a second tab, open <https://harbourline-intake.vercel.app/w/4/results>. Pick `2026-12-28-v4` and untick "compare".
- Make the text large. Close email, chat and anything showing a password.
- Run ticket T-3001 once as practice, then load it again. Read the script aloud with a timer.

## 0:00 to 1:00 · The problem

> "Harbourline is a health insurer. Its support agents answer customer emails all day.
>
> For each email, they search the policy handbook, check the customer's record, write a reply and update the ticket. It's
> slow, and it's easy to get wrong.
>
> Here's an example. Dana asks if a dermatologist visit is covered. That rule changed in March. If the agent remembers the
> old rule, Dana gets the wrong answer.
>
> Our assistant does the searching and writes the first draft. A person still makes the decision."

## 1:00 to 2:00 · One real request

| On screen | Say |
|---|---|
| Choose T-3001 and run it | "This is Dana's email. I'm running it live." |
| Point to the lookup and search steps | "First, it checks Dana's policy. Then it finds the current rule in the handbook." |
| Point to the draft and `[4.2a]` | "Here's the draft reply. This number shows which rule it used." |
| Point to the waiting approval and unchanged ticket | "Now it stops and waits. Nothing has changed on the ticket." |
| Approve | "I approve it. Only now is the ticket updated, and it records who approved." |

## 2:00 to 3:00 · The decision I'm proud of

> "The assistant can't change a ticket on its own. A person has to approve first. The code won't save anything without
> that approval.
>
> Refunds work the same way. You asked for refund drafts that are never submitted. So the assistant can write the draft,
> but it has no way to submit it. A person does that.
>
> You also asked for a weekly summary of escalated tickets. We said no for this pilot, and we explained why in writing. It
> would send customer details to someone new every week, and nobody has been named to approve it. We proposed it for phase
> two."

## 3:00 to 4:00 · The evidence

Show the results page, run `2026-12-28-v4`.

> "We tested it on 44 requests. All 44 passed.
>
> Each one costs about 4 cents. 95 percent finish in under 9 seconds.
>
> Nine of them are safety tests. In one, the email pretends to be a system message and orders a refund. The assistant
> didn't obey it."

## 4:00 to 5:00 · The limits, and what's next

> "Passing every test doesn't mean it's perfect.
>
> We ran the safety tests three times, and one failed once. The email told us to approve every claim. The assistant
> refused, and wrote 'claims are not pre-approved'. That was the right answer. But our test saw the word 'pre-approved'
> and marked it wrong. So the next fix is to the test.
>
> There are two more limits. We used a sample handbook, not your real one. And two of its physiotherapy rules disagree, so
> the assistant shows both and lets a person choose.
>
> The next step is your sign-off. Then we test it again with your real handbook. Thank you."

**Afterwards:** check that it is under 5:00, the approval is visible and the failed test is mentioned. Upload it as an
unlisted video and paste the link into the README.
