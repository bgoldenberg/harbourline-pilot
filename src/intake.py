"""Harbourline intake: one email in, one validated Intake object out.

Shape of the system (week 1):

    code   reads the email                       (scripts/run_samples.py)
    model  proposes an Intake via a tool call    (validate_intake)
    code   validates it                          (validate)
    code   decides: stop, or return the errors and try again (run_traced)
    code   logs every attempt                    (RunResult.log_record)

The model proposes; the application executes the tool, catches errors and
puts the result into the next request. The loop ends on a valid object or on
MAX_MODEL_CALLS, whichever comes first. There is exactly one loop: run() and
run_traced() share it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import pathlib
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

import anthropic
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from src.config import Config, load_config

log = logging.getLogger(__name__)

ROOT = pathlib.Path(__file__).resolve().parent.parent

MAX_MODEL_CALLS = 3  # hard cap on model calls per email; not configurable by env
TOOL_NAME = "validate_intake"
RETRY_INSTRUCTION = "Call validate_intake again with a corrected object."


# --------------------------------------------------------------------------
# Contract
# --------------------------------------------------------------------------

Category = Literal["coverage", "billing", "claim", "refund", "other"]
MissingField = Literal["policy_number", "claim_id", "amount"]
NextAction = Literal["ask", "draft"]


class Intake(BaseModel):
    """The one object the model must produce. Single source of truth: the
    tool's input_schema is generated from this class."""

    model_config = ConfigDict(extra="forbid", strict=True)

    category: Category = Field(description="The customer's main request.")
    missing_fields: list[MissingField] = Field(
        description="Required details the email does not contain. "
        "Empty when nothing is missing. No duplicates."
    )
    next_action: NextAction = Field(
        description="'ask' exactly when missing_fields is non-empty, otherwise 'draft'."
    )
    customer_message: str = Field(
        description="ask: a question for the missing details. "
        "draft: a proposed reply for a support agent to review."
    )
    confidence: float = Field(
        ge=0.0, le=1.0, description="0 to 1: confidence in category and missing_fields."
    )

    @model_validator(mode="after")
    def _business_rules(self) -> "Intake":
        violations: list[dict[str, str]] = []

        if len(set(self.missing_fields)) != len(self.missing_fields):
            dupes = sorted({f for f in self.missing_fields if self.missing_fields.count(f) > 1})
            violations.append({
                "field": "missing_fields",
                "message": f"contains duplicates: {dupes}. List each field once.",
            })

        if self.next_action == "ask" and not self.missing_fields:
            violations.append({
                "field": "next_action",
                "message": "is 'ask' but missing_fields is empty. Use 'draft' when "
                "nothing is missing, or list the missing fields.",
            })
        elif self.next_action == "draft" and self.missing_fields:
            violations.append({
                "field": "next_action",
                "message": f"is 'draft' but missing_fields is {list(self.missing_fields)}. "
                "Use 'ask' when anything is missing.",
            })

        if not self.customer_message.strip():
            violations.append({
                "field": "customer_message",
                "message": "is empty. Write the question or the draft reply.",
            })

        if violations:
            # ctx carries the structured list through pydantic to format_errors().
            raise PydanticCustomError(
                "business_rule", "{summary}",
                {"summary": "; ".join(f"{v['field']} {v['message']}" for v in violations),
                 "violations": violations},
            )
        return self


# --------------------------------------------------------------------------
# Validator (this IS the tool implementation)
# --------------------------------------------------------------------------

@dataclass
class ValidationResult:
    ok: bool
    intake: Intake | None
    errors: list[dict[str, str]]


def format_errors(exc: ValidationError) -> list[dict[str, str]]:
    """Turn a pydantic error into a short list the model can act on."""
    allowed = ", ".join(Intake.model_fields)
    out: list[dict[str, str]] = []
    for err in exc.errors(include_url=False):
        if err["type"] == "business_rule":
            out.extend(err["ctx"]["violations"])
            continue
        loc = ".".join(str(p) for p in err["loc"]) or "(object)"
        if err["type"] == "extra_forbidden":
            msg = f"is not an allowed key. Allowed keys: {allowed}."
        elif err["type"] == "missing":
            msg = "is required."
        else:
            msg = f"{err['msg']} (got {err.get('input')!r})."
        out.append({"field": loc, "message": msg})
    return out


def validate(data: Any) -> ValidationResult:
    """Schema layer + business-rules layer. Authoritative: the JSON schema
    sent to the model is a hint, this check is the decision."""
    if not isinstance(data, dict):
        return ValidationResult(False, None, [{
            "field": "(object)", "message": f"must be a JSON object, got {type(data).__name__}."
        }])
    try:
        return ValidationResult(True, Intake.model_validate(data), [])
    except ValidationError as exc:
        return ValidationResult(False, None, format_errors(exc))


def tool_definition() -> dict[str, Any]:
    return {
        "name": TOOL_NAME,
        "description": (
            "Validate one Intake object for the customer email. Returns errors if "
            "the object breaks the schema or the business rules; on errors, call "
            "it again with a corrected object."
        ),
        "input_schema": Intake.model_json_schema(),
    }


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Prompt:
    text: str
    file: str      # repo-relative, for the log
    sha256: str


def load_prompt(path: str | pathlib.Path) -> Prompt:
    """Read the prompt from disk at call time. A diff of the file is how
    prompt changes are reviewed; the hash in the log ties a run to a version.
    Relative paths resolve against the repo root."""
    path = pathlib.Path(path)
    if not path.is_absolute():
        path = ROOT / path
    raw = path.read_bytes()
    try:
        rel = str(path.resolve().relative_to(ROOT))
    except ValueError:
        rel = str(path)
    return Prompt(raw.decode("utf-8"), rel, hashlib.sha256(raw).hexdigest())


# --------------------------------------------------------------------------
# Trace
# --------------------------------------------------------------------------

Outcome = Literal["valid", "failed", "api_error"]
StopCondition = Literal["valid_object", "max_calls", "api_error"]


@dataclass
class Attempt:
    n: int
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    stop_reason: str | None = None
    valid: bool = False
    validation_errors: list[dict[str, str]] = field(default_factory=list)
    error_returned_to_model: bool = False
    api_error: str | None = None

    def as_log(self) -> dict[str, Any]:
        d = {
            "n": self.n,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": self.latency_ms,
            "stop_reason": self.stop_reason,
            "valid": self.valid,
            "validation_errors": self.validation_errors,
            "error_returned_to_model": self.error_returned_to_model,
        }
        if self.api_error:
            d["api_error"] = self.api_error
        return d


@dataclass
class RunResult:
    email_id: str | None
    intake: Intake | None
    outcome: Outcome
    stop_condition: StopCondition
    attempts: list[Attempt]
    raw_last_response: dict[str, Any] | None
    prompt_file: str
    prompt_sha256: str
    model: str
    temperature: float | None

    @property
    def calls(self) -> list[Attempt]:
        return self.attempts

    @property
    def model_calls(self) -> int:
        return len(self.attempts)

    @property
    def input_tokens(self) -> int:
        return sum(a.input_tokens for a in self.attempts)

    @property
    def output_tokens(self) -> int:
        return sum(a.output_tokens for a in self.attempts)

    @property
    def latency_ms(self) -> int:
        return sum(a.latency_ms for a in self.attempts)

    @property
    def last_errors(self) -> list[dict[str, str]]:
        return self.attempts[-1].validation_errors if self.attempts else []

    def log_record(self, email: str | None = None) -> dict[str, Any]:
        """One line of runs/log.jsonl (BUILD_SPEC section 8)."""
        return {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "email": email or self.email_id,
            "prompt_file": self.prompt_file,
            "prompt_sha256": self.prompt_sha256,
            "model": self.model,
            "temperature": self.temperature,
            "outcome": self.outcome,
            "stop_condition": self.stop_condition,
            "model_calls": self.model_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": self.latency_ms,
            "attempts": [a.as_log() for a in self.attempts],
        }


class IntakeFailed(RuntimeError):
    """run() could not produce a valid Intake. Carries the full trace."""

    def __init__(self, result: RunResult) -> None:
        self.result = result
        super().__init__(
            f"no valid Intake for {result.email_id or 'email'}: "
            f"outcome={result.outcome}, stop_condition={result.stop_condition}, "
            f"model_calls={result.model_calls}"
        )


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------

class _Messages(Protocol):
    def create(self, **kwargs: Any) -> Any: ...


class ModelClient(Protocol):
    """Anything with .messages.create(...): the SDK client, or a test fake."""
    messages: _Messages


def _block_to_param(block: Any) -> dict[str, Any] | None:
    """Echo a response block back as a request param (assistant turn)."""
    if block.type == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    if block.type == "text" and block.text:
        return {"type": "text", "text": block.text}
    return None


def _dump_response(response: Any) -> dict[str, Any]:
    if hasattr(response, "model_dump"):
        return response.model_dump(mode="json")
    # Test fakes: keep the fields that matter.
    return {
        "stop_reason": getattr(response, "stop_reason", None),
        "content": [
            {k: v for k, v in vars(b).items()} for b in getattr(response, "content", [])
        ],
    }


def run_traced(
    email: str,
    *,
    email_id: str | None = None,
    client: ModelClient | None = None,
    config: Config | None = None,
) -> RunResult:
    """Run the intake loop on one email and return the full trace.

    Never raises for a model or validation failure; the outcome says what
    happened. Raises only for programming/config errors (e.g. missing env).
    """
    config = config or load_config()
    client = client or anthropic.Anthropic(api_key=config.api_key)
    prompt = load_prompt(config.prompt_file)
    tool = tool_definition()

    messages: list[dict[str, Any]] = [{"role": "user", "content": email}]
    attempts: list[Attempt] = []
    raw_last: dict[str, Any] | None = None

    def result(intake: Intake | None, outcome: Outcome, stop: StopCondition) -> RunResult:
        return RunResult(
            email_id=email_id, intake=intake, outcome=outcome, stop_condition=stop,
            attempts=attempts, raw_last_response=raw_last,
            prompt_file=prompt.file, prompt_sha256=prompt.sha256,
            model=config.model, temperature=config.temperature,
        )

    for n in range(1, MAX_MODEL_CALLS + 1):
        attempt = Attempt(n=n)
        attempts.append(attempt)

        request: dict[str, Any] = {
            "model": config.model,
            "max_tokens": config.max_tokens,
            "system": prompt.text,
            "tools": [tool],
            "tool_choice": {"type": "tool", "name": TOOL_NAME,
                            "disable_parallel_tool_use": True},
            # Forced tool choice and extended thinking do not mix; Opus 5
            # thinks by default, so turn it off explicitly.
            "thinking": {"type": "disabled"},
            "messages": messages,
        }
        if config.temperature is not None:
            request["temperature"] = config.temperature

        started = time.perf_counter()
        try:
            response = client.messages.create(**request)
        except anthropic.APIError as exc:
            # SDK transport retries (429/5xx/connection) happen inside create()
            # and are not counted as model calls.
            attempt.latency_ms = round((time.perf_counter() - started) * 1000)
            attempt.api_error = f"{type(exc).__name__}: {exc}"
            log.error("api error", extra={"email": email_id, "attempt": n,
                                          "error_type": type(exc).__name__})
            return result(None, "api_error", "api_error")
        attempt.latency_ms = round((time.perf_counter() - started) * 1000)

        raw_last = _dump_response(response)
        attempt.stop_reason = response.stop_reason
        usage = getattr(response, "usage", None)
        attempt.input_tokens = getattr(usage, "input_tokens", 0) or 0
        attempt.output_tokens = getattr(usage, "output_tokens", 0) or 0

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        ours = next((b for b in tool_uses if b.name == TOOL_NAME), None)

        if response.stop_reason == "max_tokens":
            attempt.validation_errors = [{"field": "(response)",
                                          "message": "output truncated at max_tokens"}]
        elif response.stop_reason == "refusal":
            attempt.validation_errors = [{"field": "(response)",
                                          "message": "model declined (stop_reason=refusal)"}]
        elif ours is None:
            attempt.validation_errors = [{"field": "(response)",
                                          "message": "no tool call returned"}]
        else:
            checked = validate(ours.input)
            if checked.ok:
                attempt.valid = True
                log.info("valid intake", extra={"email": email_id, "attempt": n,
                                                "latency_ms": attempt.latency_ms})
                return result(checked.intake, "valid", "valid_object")
            attempt.validation_errors = checked.errors

        log.warning("attempt failed", extra={"email": email_id, "attempt": n,
                                             "errors": attempt.validation_errors})

        if n < MAX_MODEL_CALLS:
            feedback = (json.dumps(attempt.validation_errors, ensure_ascii=False)
                        + "\n" + RETRY_INSTRUCTION)
            assistant = [p for p in (_block_to_param(b) for b in response.content) if p]
            if assistant:
                messages.append({"role": "assistant", "content": assistant})
            if tool_uses:
                # Every tool_use must get a tool_result with the same id.
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b.id,
                     "is_error": True, "content": feedback}
                    for b in tool_uses
                ]})
            else:
                # No tool call to answer. (If the response was empty, this
                # follows the previous user turn; the API merges the two.)
                messages.append({"role": "user", "content": feedback})
            attempt.error_returned_to_model = True

    return result(None, "failed", "max_calls")


def run(email: str, *, email_id: str | None = None) -> Intake:
    """Return a validated Intake, or raise IntakeFailed (which carries the trace)."""
    res = run_traced(email, email_id=email_id)
    if res.intake is None:
        raise IntakeFailed(res)
    return res.intake
