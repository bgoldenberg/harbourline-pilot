"""Configuration, loaded from the environment.

Every knob lives here so that no other module reads os.environ directly.
When you add a setting, add it to .env.example in the same commit.

The loop cap (MAX_MODEL_CALLS) is NOT here: it is a constant in src/intake.py,
because the step budget belongs to the application, not to the deployment.
"""

from __future__ import annotations

import hashlib
import os
import pathlib
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


class ConfigError(RuntimeError):
    """A required setting is missing or malformed."""


@dataclass(frozen=True)
class Config:
    api_key: str
    model: str
    max_tokens: int
    # None means "do not send temperature". Current Claude models (Opus 5 and
    # later) reject the parameter with a 400, so it is opt-in. See README.
    temperature: float | None
    log_level: str
    # Repo-relative path of the system prompt. Old versions stay on disk so a
    # run can be repeated with the "before" prompt (PROMPT_FILE=prompts/intake_v1.md).
    prompt_file: str = "prompts/intake_v3.md"


def _required(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        raise ConfigError(
            f"{name} is not set. Copy .env.example to .env and fill it in."
        )
    return value


def load_config() -> Config:
    # An empty value (as shipped in .env.example) means "use the default".
    raw_max = (os.getenv("MAX_TOKENS") or "").strip() or "1024"
    try:
        max_tokens = int(raw_max)
    except ValueError as exc:
        raise ConfigError(f"MAX_TOKENS must be an integer, got {raw_max!r}") from exc
    if max_tokens <= 0:
        raise ConfigError(f"MAX_TOKENS must be positive, got {max_tokens}")

    raw_temp = (os.getenv("TEMPERATURE") or "").strip()
    temperature: float | None = None
    if raw_temp:
        try:
            temperature = float(raw_temp)
        except ValueError as exc:
            raise ConfigError(f"TEMPERATURE must be a number, got {raw_temp!r}") from exc

    return Config(
        api_key=_required("ANTHROPIC_API_KEY"),
        model=_required("MODEL"),
        max_tokens=max_tokens,
        temperature=temperature,
        log_level=((os.getenv("LOG_LEVEL") or "").strip() or "INFO").upper(),
        prompt_file=(os.getenv("PROMPT_FILE") or "").strip() or "prompts/intake_v3.md",
    )


# --------------------------------------------------------------------------
# Week 3: the agent, the gate and the sandbox client
# --------------------------------------------------------------------------
#
# Unlike week 1's MAX_MODEL_CALLS (a constant in src/intake.py), the agent's
# step budget is deliberately a config value: Assignment 3 requires it to be
# visible in config and to fire an escalation in a test.


@dataclass(frozen=True)
class AgentConfig:
    # One step = one model call in the agent loop. When the run reaches this
    # many steps without finishing, it stops and escalates with state attached.
    step_budget: int = 8
    # Customer-records sandbox client.
    sandbox_timeout_s: float = 5.0
    sandbox_retries: int = 1          # retries after the first attempt (1 = "retry once")
    sandbox_credential: str = "sbx_c1003_demo"
    # From AGENT_MODEL, like week 1's MODEL: no model name is hardcoded (week 1 M5).
    # The agent loop uses tool_choice "auto", so it is not tied to the week 1
    # forced-tool model. Empty here; require_agent_model() checks it before a real call.
    agent_model: str = ""
    agent_max_tokens: int = 16000
    agent_prompt_file: str = "prompts/agent_v4.md"


@dataclass(frozen=True)
class ApprovalConfig:
    """Where drafts wait for approval (src/approvals.py). Separate from AgentConfig, which is
    written into traces and shown on the demo page: database_url holds a password."""
    database_url: str = field(default="", repr=False)   # empty = in memory, local use only
    ttl_hours: float = 72.0                 # an undecided draft expires after this
    retention_days: float = 30.0            # then its customer text is cleared


_ROOT = pathlib.Path(__file__).resolve().parent.parent
ACTIVE_PROMPT_POINTER = "prompts/ACTIVE"


def active_prompt_file(default: str) -> str:
    """The prompt the service runs. Order: AGENT_PROMPT_FILE env (checked by the caller), then the
    one-line pointer file prompts/ACTIVE (what scripts/rollback.sh rewrites), then the code default."""
    p = _ROOT / ACTIVE_PROMPT_POINTER
    if p.is_file():
        name = p.read_text().strip()
        if name and (_ROOT / name).is_file():
            return name
    return default


def prompt_fingerprint(rel_path: str) -> str:
    """First 10 hex chars of sha256 of the prompt text. Same value the eval runs record as prompt_sha."""
    return hashlib.sha256((_ROOT / rel_path).read_text().encode()).hexdigest()[:10]


def _int(name: str, default: int, minimum: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be positive, got {value}")
    return value


def load_agent_config() -> AgentConfig:
    """Agent settings. Needs no API key, so offline tests can load it."""
    d = AgentConfig()
    return AgentConfig(
        step_budget=_int("STEP_BUDGET", d.step_budget, 1),
        sandbox_timeout_s=_float("SANDBOX_TIMEOUT_S", d.sandbox_timeout_s),
        sandbox_retries=_int("SANDBOX_RETRIES", d.sandbox_retries, 0),
        sandbox_credential=(os.getenv("SANDBOX_CREDENTIAL") or "").strip() or d.sandbox_credential,
        agent_model=(os.getenv("AGENT_MODEL") or "").strip(),
        agent_max_tokens=_int("AGENT_MAX_TOKENS", d.agent_max_tokens, 1),
        agent_prompt_file=(os.getenv("AGENT_PROMPT_FILE") or "").strip() or active_prompt_file(d.agent_prompt_file),
    )


def load_approval_config() -> ApprovalConfig:
    d = ApprovalConfig()
    return ApprovalConfig(
        database_url=(os.getenv("DATABASE_URL") or "").strip(),
        ttl_hours=_float("APPROVAL_TTL_HOURS", d.ttl_hours),
        retention_days=_float("APPROVAL_RETENTION_DAYS", d.retention_days),
    )


def load_ask_daily_limit() -> int:
    """Questions per UTC day that POST /ask answers, over all callers. 0 = switched off."""
    return _int("ASK_DAILY_LIMIT", 25, 0)


def require_agent_model(cfg: AgentConfig) -> str:
    """The agent model name, or a ConfigError naming the missing variable."""
    if not cfg.agent_model:
        raise ConfigError("Missing required environment variable AGENT_MODEL (e.g. in .env).")
    return cfg.agent_model
