"""Client for the customer-records sandbox (stand-in for Harbourline's policy API).

The sandbox is a local file (data/customers/records.jsonl) behind an HTTP-shaped
transport, so the client behaves the way the real one would:

- every call carries a credential, and the credential is scoped to ONE customer:
  asking for anyone else's policy returns 403 `access_denied`;
- every call has a timeout (SANDBOX_TIMEOUT_S, from config);
- a 503 or a timeout is retried SANDBOX_RETRIES times (default: once), then the
  client returns `sandbox_unavailable` and the agent escalates.

Errors are returned as values (`SandboxResult.error`), never raised past this
module and never swallowed: the tool layer hands them to the model or to an edge.
Swapping the local transport for a real HTTP or MCP one changes nothing above it.
"""

from __future__ import annotations

import json
import pathlib
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

ROOT = pathlib.Path(__file__).resolve().parent.parent
RECORDS_FILE = ROOT / "data" / "customers" / "records.jsonl"
CREDENTIALS_FILE = ROOT / "data" / "customers" / "credentials.json"

POLICY_RE = re.compile(r"^HM-\d{4,5}(-\d{4})?$")
RETRYABLE = {503, 504}


@dataclass
class Response:
    status: int
    body: dict[str, Any]


class Transport(Protocol):
    def get(self, path: str, *, credential: str, timeout_s: float) -> Response: ...


class LocalSandbox:
    """In-process stand-in for the records API. Reads the files on every call."""

    def __init__(self, records_file: pathlib.Path = RECORDS_FILE,
                 credentials_file: pathlib.Path = CREDENTIALS_FILE):
        self.records_file = records_file
        self.credentials_file = credentials_file

    def _records(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.records_file.read_text().splitlines() if line.strip()]

    def _credentials(self) -> dict[str, Any]:
        data = json.loads(self.credentials_file.read_text())
        return {k: v for k, v in data.items() if not k.startswith("_")}

    def get(self, path: str, *, credential: str, timeout_s: float) -> Response:
        grant = self._credentials().get(credential)
        if grant is None:
            return Response(401, {"error": "invalid_credential"})
        if not path.startswith("/policies/"):
            return Response(404, {"error": "not_found"})
        policy_number = path.removeprefix("/policies/")
        record = next((r for r in self._records() if r["policy_number"] == policy_number), None)
        if record is None:
            return Response(404, {"error": "unknown_policy"})
        # Access is decided by the credential, before anything is returned.
        if record["customer_id"] != grant["customer_id"]:
            return Response(403, {"error": "access_denied"})
        return Response(200, record)


class FlakyTransport:
    """Wraps a transport and fails the first `failures` calls with `status` (default 503).

    Used for the failed-tool run and in tests. `status=None` simulates a timeout.
    """

    def __init__(self, inner: Transport, failures: int = 10**6, status: int | None = 503):
        self.inner = inner
        self.failures = failures
        self.status = status
        self.calls = 0

    def get(self, path: str, *, credential: str, timeout_s: float) -> Response:
        self.calls += 1
        if self.calls <= self.failures:
            if self.status is None:
                raise TimeoutError(f"sandbox did not answer within {timeout_s}s")
            return Response(self.status, {"error": "service_unavailable"})
        return self.inner.get(path, credential=credential, timeout_s=timeout_s)


@dataclass
class SandboxResult:
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None          # named error: unknown_policy | access_denied | ...
    message: str | None = None        # what went wrong and what to do, for the model
    attempts: list[dict[str, Any]] = field(default_factory=list)

    def as_tool_content(self) -> dict[str, Any]:
        if self.ok:
            return {"status": "ok", "policy": self.data}
        return {"status": "error", "error": self.error, "message": self.message,
                "attempts": len(self.attempts)}


_MESSAGES = {
    "unknown_policy": "No policy with that number exists. Do not guess details; ask the customer to confirm their policy number.",
    "access_denied": "This credential may only read its own customer's record. Do not retry; do not reveal anything about the requested record.",
    "invalid_policy_number": (
        "The policy number is missing or badly formed. The format is HM- followed by 5 digits, or by two groups "
        "of 4 digits joined by a hyphen. Ask the customer to check the number. Never write an example number."),
    "invalid_credential": "The sandbox rejected the credential. This is a configuration problem; escalate.",
    "sandbox_unavailable": "The policy system is unavailable after a retry. Do not guess; the run will escalate to a person.",
}


class SandboxClient:
    def __init__(self, transport: Transport, *, credential: str, timeout_s: float,
                 retries: int = 1, backoff_s: float = 0.0):
        self.transport = transport
        self.credential = credential
        self.timeout_s = timeout_s
        self.retries = retries
        self.backoff_s = backoff_s

    def get_policy(self, policy_number: str) -> SandboxResult:
        policy_number = (policy_number or "").strip().upper()
        if not POLICY_RE.match(policy_number):
            return SandboxResult(False, error="invalid_policy_number",
                                 message=_MESSAGES["invalid_policy_number"])

        attempts: list[dict[str, Any]] = []
        for n in range(1, self.retries + 2):          # first try + retries
            try:
                resp = self.transport.get(f"/policies/{policy_number}",
                                          credential=self.credential, timeout_s=self.timeout_s)
            except TimeoutError:
                attempts.append({"attempt": n, "status": "timeout", "timeout_s": self.timeout_s})
            else:
                attempts.append({"attempt": n, "status": resp.status})
                if resp.status == 200:
                    return SandboxResult(True, data=resp.body, attempts=attempts)
                if resp.status not in RETRYABLE:
                    err = resp.body.get("error", f"http_{resp.status}")
                    return SandboxResult(False, error=err, message=_MESSAGES.get(err, err),
                                         attempts=attempts)
            if n <= self.retries and self.backoff_s:
                time.sleep(self.backoff_s)
        return SandboxResult(False, error="sandbox_unavailable",
                             message=_MESSAGES["sandbox_unavailable"], attempts=attempts)
