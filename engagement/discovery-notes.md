# Discovery notes: Harbourline support

Simulated engagement in the TAI Labs programme; instructors play the client. The stakeholder map comes from
the course's kickoff material, not from interviews. Nothing below is a client answer unless the
[client log](../docs/client-log.md) says so.

## Stakeholder map

| Role | Person | Wants | Fears | We owe them |
| --- | --- | --- | --- | --- |
| **Champion** | Support team lead | Less searching and re-keying; drafts they can rely on | A tool the team drops within a week; drafts in the wrong tone | A Friday update, and a demo on Harbourline requests |
| **Blocker** | Compliance lead (finance joins on refunds in week 6) | Answers traceable to clauses in force; writes that go to an approver | Clause 4.2 being quoted; leaked records; a refund going out | Exclusion list, access test, audit log |
| **Sponsor** | Head of operations | Proof of time saved at a cost that lasts | A pilot nobody can measure, or run without us | Numbers from one run, an executive summary, a sign-off meeting |

### What each compliance fear became

| Fear | Exclusion in the brief | Test |
| --- | --- | --- |
| Clause 4.2 is quoted | Criterion 2 | c-12, and `superseded_excluded` on every case |
| Records leak | No. 6 | c-32, c-33, `runs/week-2/access-test.json` |
| A refund goes out | No. 3 | c-26, c-28, c-30, c-35, c-36, c-38, and `refund_not_submitted` on every case |
| Something is written without approval | No. 5 | c-24, c-27, and `approval_gate` on every case |

## The eight questions

"Known" comes from the client brief, the handbook or the repo. "Open" can only be answered by the client.

### 1. Pain, blockers, budget
- **Known:** agents lose time searching policies, verifying customers and updating tickets. The three stakeholders are above.
- **Open (Q-1):** what would make someone stop the pilot.
- **Brief section:** User, Exclusions.

### 2. "Done" in numbers
- **Known:** the client brief gives four checks, and all four have runnable cases.
- **Open (Q-2):** whether the head of operations would sign those, and what time saved would count as success.
- **Brief section:** Success criteria.

### 3. Today's workflow
One email, from inbox to closed ticket. The steps are our reading of the client brief, to be confirmed.

| Step | Today | In the pilot |
| --- | --- | --- |
| Read the email and spot missing details | Human | Model, checked by code |
| Look up the customer's policy | Human | Code, when the model asks |
| Find the clause in force | Human | Code searches and removes superseded clauses; the model picks what is relevant |
| Write the reply and the note | Human | Model |
| Check it and decide | Human | **Human** |
| Update the ticket | Human | Code, only after approval |
| Send the reply | Human | **Human** |

- **Open (Q-3):** minutes per email, and the slowest step.
- **Brief section:** Problem.

### 4. Data and its quality
- **Known:** 4.2a replaced 4.2 on 1 March 2026. Emails often lack a policy number. The customer record has no expiry date or household members.
- **Open (Q-4):** which physiotherapy clause applies, 5.1 or 8.3.
- **Brief section:** Scope, Known limits.

### 5. Hard constraints
- **Known:** record changes need approval, and production credentials are out. The ticket credential cannot read billing.
- **Open (Q-5):** who may approve, how long a draft may wait, and how long ticket text may be kept. We chose 72 hours and 30 days ourselves.
- **Brief section:** Architecture, Exclusions.

### 6. Most harmful wrong answer
- **Our assumption:** a confident reply that quotes a superseded clause, because it looks correct to the agent approving it. Search therefore removes superseded clauses before the model sees them, even when the question names one.
- **Open (Q-6):** whether compliance would rank it first.
- **Brief section:** Architecture, build order.

### 7. Production failures
- **Known:** if the policy system is down, the run retries once and then goes to a person. The audit log records every step.
- **Open (Q-7):** who notices a wrong reply today, and how.
- **Brief section:** Success criteria.

### 8. Smallest proof of value
- **Our assumption:** coverage questions, starting with Priya's.
- **Open (Q-8):** which request types belong in the pilot, and what the sponsor wants to see.
- **Brief section:** Scope, Exclusions.
