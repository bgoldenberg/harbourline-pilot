"""Offline tests. No API calls: the loop tests use a fake model client.

    python -m pytest -q
"""

from __future__ import annotations

import json
import pathlib
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from src.config import Config  # noqa: E402
from src.intake import (  # noqa: E402
    MAX_MODEL_CALLS,
    RETRY_INSTRUCTION,
    TOOL_NAME,
    Intake,
    IntakeFailed,
    load_prompt,
    run_traced,
    tool_definition,
    validate,
)

PRIYA = (pathlib.Path(__file__).resolve().parent.parent / "data/emails/1_priya.txt")

GOOD_ASK = {
    "category": "coverage",
    "missing_fields": ["policy_number"],
    "next_action": "ask",
    "customer_message": "Could you share your policy number so we can check?",
    "confidence": 0.9,
}


def fields(errors):
    return {e["field"] for e in errors}


# ---------------------------------------------------------------- schema + rules

def test_missing_policy_number_on_coverage_is_ask():
    res = validate(GOOD_ASK)
    assert res.ok
    assert "policy_number" in res.intake.missing_fields
    assert res.intake.next_action == "ask"


def test_ask_with_empty_missing_fields_is_rejected():
    res = validate({**GOOD_ASK, "missing_fields": []})
    assert not res.ok
    assert "next_action" in fields(res.errors)


def test_draft_with_missing_fields_is_rejected():
    res = validate({**GOOD_ASK, "next_action": "draft"})
    assert not res.ok
    assert "next_action" in fields(res.errors)


def test_wrong_case_category_is_rejected():
    res = validate({**GOOD_ASK, "category": "Coverage"})
    assert not res.ok
    assert fields(res.errors) == {"category"}


@pytest.mark.parametrize("value", [1.4, -0.1])
def test_confidence_out_of_range_is_rejected(value):
    res = validate({**GOOD_ASK, "confidence": value})
    assert not res.ok
    assert fields(res.errors) == {"confidence"}


def test_unknown_key_is_rejected():
    res = validate({**GOOD_ASK, "priority": "P1"})
    assert not res.ok
    assert fields(res.errors) == {"priority"}


def test_unknown_missing_field_is_rejected():
    res = validate({**GOOD_ASK, "missing_fields": ["date_of_birth"]})
    assert not res.ok
    assert fields(res.errors) == {"missing_fields.0"}


def test_duplicate_missing_fields_are_rejected():
    res = validate({**GOOD_ASK, "missing_fields": ["policy_number", "policy_number"]})
    assert not res.ok
    assert "missing_fields" in fields(res.errors)


def test_blank_customer_message_is_rejected():
    res = validate({**GOOD_ASK, "customer_message": "   "})
    assert not res.ok
    assert "customer_message" in fields(res.errors)


def test_errors_are_field_message_dicts():
    res = validate({**GOOD_ASK, "category": "Coverage", "extra": 1})
    assert res.errors and all(set(e) == {"field", "message"} for e in res.errors)


def test_non_object_is_rejected():
    assert not validate(["not", "an", "object"]).ok


def test_valid_object_round_trips():
    intake = Intake.model_validate(GOOD_ASK)
    again = Intake.model_validate_json(intake.model_dump_json())
    assert again == intake
    assert again.model_dump() == GOOD_ASK


def test_tool_schema_comes_from_the_model():
    schema = tool_definition()["input_schema"]
    assert schema == Intake.model_json_schema()
    assert schema["additionalProperties"] is False


# ---------------------------------------------------------------- the loop (fake model)

CONFIG = Config(api_key="test", model="fake-model", max_tokens=1024,
                temperature=None, log_level="INFO")


def tool_response(payload, n, stop_reason="tool_use"):
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="tool_use", id=f"toolu_{n}", name=TOOL_NAME, input=payload)],
        usage=SimpleNamespace(input_tokens=100, output_tokens=40),
    )


class FakeClient:
    """Returns scripted responses and records every request it receives."""

    def __init__(self, payloads):
        self._payloads = list(payloads)
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        # Snapshot: the loop mutates its message list after the call.
        self.requests.append(json.loads(json.dumps(kwargs)))
        n = len(self.requests)
        return tool_response(self._payloads[n - 1], n)


BAD = {**GOOD_ASK, "category": "Coverage"}


def test_bad_then_good_uses_two_calls_and_returns_the_error():
    fake = FakeClient([BAD, GOOD_ASK])
    res = run_traced(PRIYA.read_text(), email_id="1_priya.txt", client=fake, config=CONFIG)

    assert res.outcome == "valid"
    assert res.stop_condition == "valid_object"
    assert res.model_calls == 2 and len(fake.requests) == 2

    second = fake.requests[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    tool_result = second[2]["content"][0]
    assert tool_result["type"] == "tool_result"
    assert tool_result["tool_use_id"] == "toolu_1"
    assert tool_result["is_error"] is True
    assert "category" in tool_result["content"]
    assert RETRY_INSTRUCTION in tool_result["content"]

    log = res.log_record()
    assert log["attempts"][0]["error_returned_to_model"] is True
    assert log["attempts"][0]["valid"] is False
    assert log["attempts"][1]["valid"] is True
    assert log["input_tokens"] == 200 and log["output_tokens"] == 80


def test_never_valid_stops_at_max_calls():
    fake = FakeClient([BAD] * 10)
    res = run_traced("Hello", email_id="x.txt", client=fake, config=CONFIG)

    assert len(fake.requests) == MAX_MODEL_CALLS == 3
    assert res.model_calls == 3
    assert res.stop_condition == "max_calls"
    assert res.outcome == "failed"
    assert res.intake is None
    assert res.raw_last_response is not None
    # The last attempt has no call left, so nothing is returned to the model.
    assert [a.error_returned_to_model for a in res.attempts] == [True, True, False]


def test_valid_on_first_call_stops_with_one_call():
    fake = FakeClient([GOOD_ASK])
    res = run_traced("Hello", client=fake, config=CONFIG)
    assert res.model_calls == 1 and res.outcome == "valid"


def test_request_forces_the_tool_and_sends_only_the_email():
    fake = FakeClient([GOOD_ASK])
    email = PRIYA.read_text()
    run_traced(email, client=fake, config=CONFIG)
    req = fake.requests[0]
    assert req["tool_choice"]["type"] == "tool" and req["tool_choice"]["name"] == TOOL_NAME
    assert req["messages"] == [{"role": "user", "content": email}]
    assert "temperature" not in req  # CONFIG.temperature is None
    assert req["system"] == load_prompt(CONFIG.prompt_file).text


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_prompt_file_is_selectable_and_logged(version):
    config = replace(CONFIG, prompt_file=f"prompts/intake_{version}.md")
    fake = FakeClient([GOOD_ASK])
    res = run_traced("Hello", client=fake, config=config)
    assert fake.requests[0]["system"].startswith(f"# Harbourline intake, {version}")
    log = res.log_record()
    assert log["prompt_file"] == f"prompts/intake_{version}.md"
    assert log["prompt_sha256"] == load_prompt(config.prompt_file).sha256


def test_truncated_response_is_a_failed_attempt():
    class Truncating(FakeClient):
        def create(self, **kwargs):
            super().create(**kwargs)
            n = len(self.requests)
            if n == 1:
                return tool_response({"category": "cov"}, n, stop_reason="max_tokens")
            return tool_response(GOOD_ASK, n)

    fake = Truncating([None, None])
    res = run_traced("Hello", client=fake, config=CONFIG)
    assert res.model_calls == 2 and res.outcome == "valid"
    assert res.attempts[0].validation_errors[0]["message"] == "output truncated at max_tokens"


def test_run_raises_intake_failed_with_trace(monkeypatch):
    import src.intake as intake_mod

    fake = FakeClient([BAD] * 3)
    real = intake_mod.run_traced
    monkeypatch.setattr(intake_mod, "run_traced",
                        lambda email, email_id=None: real(email, email_id=email_id,
                                                          client=fake, config=CONFIG))
    with pytest.raises(IntakeFailed) as exc:
        intake_mod.run("Hello", email_id="x.txt")
    assert exc.value.result.stop_condition == "max_calls"
