"""Assignment 4 Mandatory: "Secrets are absent from the repo. The example env file has empty values."

The example file must have no value on any line, and the app must still start from it (empty = built-in default)."""

from __future__ import annotations

import pathlib
import re

import pytest

from src.config import ConfigError, load_agent_config, load_config, require_agent_model

ENV = pathlib.Path(__file__).resolve().parent.parent / ".env.example"
ASSIGNMENTS = [ln for ln in ENV.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def test_every_assignment_in_the_example_file_is_empty():
    assert ASSIGNMENTS, "the example file should list the variables"
    bad = [ln for ln in ASSIGNMENTS if not re.fullmatch(r"[A-Z][A-Z0-9_]*=", ln)]
    assert bad == []


def test_comments_do_not_smuggle_in_key_value_pairs_either():
    comments = [ln for ln in ENV.read_text().splitlines() if ln.lstrip().startswith("#")]
    assert [c for c in comments if re.search(r"\b[A-Z][A-Z0-9_]{3,}=\S", c)] == []
    assert "sk-ant" not in ENV.read_text()


def test_the_documented_variables_are_all_listed():
    names = {ln.rstrip("=") for ln in ASSIGNMENTS}
    assert {"ANTHROPIC_API_KEY", "MODEL", "AGENT_MODEL", "JUDGE_MODEL", "SANDBOX_CREDENTIAL", "STEP_BUDGET",
            "AGENT_PROMPT_FILE", "MAX_TOKENS", "LOG_LEVEL"} <= names


@pytest.fixture
def empty_example(monkeypatch):
    for ln in ASSIGNMENTS:
        monkeypatch.setenv(ln.rstrip("="), "")


def test_the_app_config_loads_from_the_empty_example_plus_the_required_values(empty_example, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("MODEL", "some-model")
    cfg = load_config()
    assert cfg.max_tokens == 1024 and cfg.log_level == "INFO" and cfg.temperature is None
    assert cfg.prompt_file == "prompts/intake_v3.md"
    agent = load_agent_config()
    assert agent.step_budget == 8 and agent.sandbox_credential == "sbx_c1003_demo"
    assert agent.agent_prompt_file.startswith("prompts/agent_v") and agent.agent_max_tokens == 16000


def test_the_required_values_are_still_required(empty_example):
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        load_config()
    with pytest.raises(ConfigError, match="AGENT_MODEL"):
        require_agent_model(load_agent_config())
