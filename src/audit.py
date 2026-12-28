"""Audit log: one JSON line per route, tool call, decision and escalation.

Format (see docs/audit-log.md): ts, thread_id, step, kind, name, args (redacted),
outcome, detail. Redaction runs on every value before it is stored, so no audit
line or trace carries a full policy number, an email, a person's name, or
free text written for or by a customer.
"""

from __future__ import annotations

import json
import pathlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

POLICY = re.compile(r"\bHM-(\d{4,5})(?:-(\d{4}))?\b")
EMAIL = re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
# Keys whose values are free text for or from a customer: kept as length + hash only.
FREE_TEXT_KEYS = {"reply", "body", "internal_note", "query", "notes", "text", "message_to_customer"}
NAME_KEYS = {"name", "reviewer_name"}


def _mask_policy(m: re.Match) -> str:
    tail = (m.group(2) or m.group(1))[-2:]
    return f"HM-***{tail}"


def redact_str(s: str) -> str:
    s = POLICY.sub(_mask_policy, s)
    return EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", s)


def _digest(s: str) -> str:
    import hashlib
    return hashlib.sha256(s.encode()).hexdigest()[:10]


def redact(value: Any, key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {k: redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, key) for v in value]
    if isinstance(value, str):
        if key in NAME_KEYS:
            return f"<name:{len(value)} chars>"
        if key in FREE_TEXT_KEYS:
            return f"<text:{len(value)} chars sha:{_digest(value)}>"
        return redact_str(value)
    return value


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class AuditLog:
    thread_id: str
    path: pathlib.Path | None = None          # append JSONL here if set
    entries: list[dict[str, Any]] = field(default_factory=list)

    def log(self, *, step: int, kind: str, name: str, args: dict[str, Any] | None = None,
            outcome: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = {
            "ts": _now(), "thread_id": self.thread_id, "step": step, "kind": kind,
            "name": name, "args": redact(args or {}), "outcome": outcome,
        }
        if detail:
            entry["detail"] = redact(detail)
        self.entries.append(entry)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(entry) + "\n")
        return entry
