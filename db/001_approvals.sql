-- Drafts waiting at the approval gate (docs/adr-003-durable-approval-queue.md).
-- One row per draft. A decision claims the row once: pending -> approved | rejected; approved -> written.
CREATE TABLE IF NOT EXISTS approvals (
    id           text PRIMARY KEY,
    ticket_id    text NOT NULL,
    status       text NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'approved', 'rejected', 'written')),
    changes      jsonb,                    -- the draft, or the reviewer's edited version; cleared by retention
    draft_hash   text NOT NULL,
    state        jsonb,                    -- what is needed to re-enter the gate; no model transcript; cleared by retention
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    decision     text CHECK (decision IN ('approve', 'edit', 'reject')),
    reviewer     text,
    approval_id  text UNIQUE,
    decided_at   timestamptz,
    written_at   timestamptz
);
CREATE INDEX IF NOT EXISTS approvals_pending ON approvals (expires_at) WHERE status = 'pending';
