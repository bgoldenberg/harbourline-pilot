# ADR 1: A capped tool loop with code validation, instead of one structured-output call

- **Status:** Accepted
- **Date:** 2026-11-22

## Context

The starter's pipeline was one structured-output call. Harbourline intake has
business rules the JSON schema cannot express (`next_action` is `ask` exactly
when `missing_fields` is non-empty; no duplicate fields). A schema-only call
either passes such an object or loses the email. The bar is a validated object
for every sample email.

## Decision

The model proposes an `Intake` through one tool, `validate_intake`. Code
validates it with pydantic plus business rules, sends the errors back as an
`is_error` tool result, and stops at a valid object or after 3 model calls.

## Options considered

| Option | Why not |
| --- | --- |
| Single structured-output call (starter) | Cannot enforce cross-field rules; a rule failure drops the email |
| `strict: true` tool schema | Guarantees shape only, and limits which schema keywords work; code must still validate |
| Open-ended agent with several tools | Retrieval and ticket writes are weeks 2 and 3; more tools = more ways to fail now |
| **Forced single tool + code validator + cap of 3** | **Chosen: one tool, one validator, one stop condition** |

## Consequences

**Good:** every failure has a readable reason; the retry is bounded; the log
shows exactly which stop fired and what went back to the model.

**Bad:** a retry costs a second full request (the email and prompt are resent).
Forced `tool_choice` ties us to models that accept it (Claude Opus 5 does;
Opus 5.5 and Sonnet 5.5 return a 400).

**Revisit when:** moving to a model that rejects forced tool choice (switch to
`tool_choice: auto` plus a prompt instruction; the loop already treats "no tool
call" as a failed attempt), or when week 4 evals show retries are frequent
enough to fix in the prompt instead.
