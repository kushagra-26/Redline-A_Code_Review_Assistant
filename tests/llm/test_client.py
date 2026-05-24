"""Tests for the LLM client.

All API calls are mocked using unittest.mock.patch.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import anthropic
import httpx
import pytest
from pydantic import BaseModel
from structlog.testing import capture_logs

from agent.config import Settings
from agent.llm.client import LLMClient
from agent.llm.types import (
    LLMError,
    LLMRateLimitError,
    LLMRequest,
    LLMSchemaError,
    LLMTimeoutError,
    Message,
)


class ToySchema(BaseModel):
    """Ad-hoc Pydantic model for testing schema validation."""

    name: str
    age: int


# Mock subclasses to mirror the structure of the Anthropic SDK response


class MockUsage:
    """Mock representing the Anthropic SDK Usage object."""

    def __init__(self, input_tokens: int, output_tokens: int):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class MockTextBlock:
    """Mock representing a single text content block from Anthropic."""

    def __init__(self, text: str):
        self.type = "text"
        self.text = text


class MockMessageResponse:
    """Mock representing the message creation response from Anthropic."""

    def __init__(self, text: str, input_tokens: int = 10, output_tokens: int = 20):
        self.content = [MockTextBlock(text)]
        self.usage = MockUsage(input_tokens, output_tokens)


# Helper to build a standard LLMRequest


def _build_request(
    system: str = "system instructions",
    user_content: str = "user input",
    model: str = "claude-sonnet-4-5",
    expected_schema: type[BaseModel] | None = None,
) -> LLMRequest:
    return LLMRequest(
        system=system,
        messages=[Message(role="user", content=user_content)],
        model=model,
        expected_schema=expected_schema,
    )


# ── Tests ──────────────────────────────────────────────────────────────────


@patch("agent.llm.client.anthropic.Anthropic")
def test_happy_path_no_schema(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Happy path without schema: returns correct content, tokens, and cost."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse(
        text="Hello world", input_tokens=100, output_tokens=200
    )

    client = LLMClient(api_key="fake-key")
    request = _build_request(model="claude-sonnet-4-5")

    response = client.complete(request)

    assert response.content == "Hello world"
    assert response.parsed is None
    assert response.input_tokens == 100
    assert response.output_tokens == 200
    assert response.model == "claude-sonnet-4-5"
    assert response.latency_ms >= 0

    # claude-sonnet-4-5 cost: 100 * 3.0 / 1M + 200 * 15.0 / 1M = 0.0003 + 0.0030 = 0.0033
    assert abs(response.cost_usd - 0.0033) < 1e-9


@patch("agent.llm.client.anthropic.Anthropic")
def test_happy_path_with_schema(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Happy path with schema: returns parsed Pydantic object."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse(
        text='{"name": "Alice", "age": 30}', input_tokens=50, output_tokens=100
    )

    client = LLMClient(api_key="fake-key")
    request = _build_request(model="claude-sonnet-4-5", expected_schema=ToySchema)

    response = client.complete(request)

    assert response.content == '{"name": "Alice", "age": 30}'
    assert response.parsed is not None
    assert isinstance(response.parsed, ToySchema)
    assert response.parsed.name == "Alice"
    assert response.parsed.age == 30


@patch("agent.llm.client.anthropic.Anthropic")
def test_schema_wrapped_in_markdown_fences(
    mock_anthropic_cls: MagicMock,
) -> None:
    """JSON object wrapped in ```json ... ``` fences is parsed successfully."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse(
        text='```json\n{\n  "name": "Bob",\n  "age": 25\n}\n```',
        input_tokens=50,
        output_tokens=100,
    )

    client = LLMClient(api_key="fake-key")
    request = _build_request(expected_schema=ToySchema)

    response = client.complete(request)
    assert response.parsed is not None
    assert isinstance(response.parsed, ToySchema)
    assert response.parsed.name == "Bob"
    assert response.parsed.age == 25


@patch("agent.llm.client.anthropic.Anthropic")
def test_schema_with_leading_prose(
    mock_anthropic_cls: MagicMock,
) -> None:
    """JSON object with leading prose is extracted and parsed successfully."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse(
        text='Here is the output you requested: {"name": "Charlie", "age": 40}',
        input_tokens=50,
        output_tokens=100,
    )

    client = LLMClient(api_key="fake-key")
    request = _build_request(expected_schema=ToySchema)

    response = client.complete(request)
    assert response.parsed is not None
    assert isinstance(response.parsed, ToySchema)
    assert response.parsed.name == "Charlie"
    assert response.parsed.age == 40


@patch("agent.llm.client.anthropic.Anthropic")
def test_schema_validation_failure(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Valid JSON but fails Pydantic schema validation raises LLMSchemaError."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse(
        text='{"name": "Alice", "age": "not-an-int"}',
        input_tokens=50,
        output_tokens=100,
    )

    client = LLMClient(api_key="fake-key")
    request = _build_request(expected_schema=ToySchema)

    with pytest.raises(LLMSchemaError) as exc_info:
        client.complete(request)

    assert "not-an-int" in exc_info.value.args[0]
    assert exc_info.value.raw_response == '{"name": "Alice", "age": "not-an-int"}'


@patch("agent.llm.client.anthropic.Anthropic")
def test_malformed_json_raises_schema_error(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Response that is not valid JSON raises LLMSchemaError."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse(
        text="This is definitely not a JSON object",
        input_tokens=50,
        output_tokens=100,
    )

    client = LLMClient(api_key="fake-key")
    request = _build_request(expected_schema=ToySchema)

    with pytest.raises(LLMSchemaError):
        client.complete(request)


@patch("time.sleep")
@patch("agent.llm.client.anthropic.Anthropic")
def test_rate_limit_retry_success(mock_anthropic_cls: MagicMock, mock_sleep: MagicMock) -> None:
    """Rate limit error on first attempt, success on retry."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx.Response(status_code=429, request=req)
    rate_limit_err = anthropic.RateLimitError(message="Rate Limit", response=resp, body=None)

    mock_instance.messages.create.side_effect = [
        rate_limit_err,
        MockMessageResponse(text="Success", input_tokens=10, output_tokens=20),
    ]

    client = LLMClient(api_key="fake-key")
    request = _build_request()

    response = client.complete(request)
    assert response.content == "Success"
    assert mock_sleep.call_count == 1


@patch("time.sleep")
@patch("agent.llm.client.anthropic.Anthropic")
def test_rate_limit_max_retries_exhausted(
    mock_anthropic_cls: MagicMock, mock_sleep: MagicMock
) -> None:
    """Rate limit errors on all attempts raises LLMRateLimitError."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx.Response(status_code=429, request=req)
    rate_limit_err = anthropic.RateLimitError(message="Rate Limit", response=resp, body=None)

    mock_instance.messages.create.side_effect = [rate_limit_err] * 5

    client = LLMClient(api_key="fake-key", max_retries=3)
    request = _build_request()

    with pytest.raises(LLMRateLimitError):
        client.complete(request)

    assert mock_sleep.call_count == 3


@patch("agent.llm.client.anthropic.Anthropic")
def test_timeout_raises_timeout_error(
    mock_anthropic_cls: MagicMock,
) -> None:
    """API request timeout raises LLMTimeoutError without retry."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    timeout_err = anthropic.APITimeoutError(request=req)

    mock_instance.messages.create.side_effect = timeout_err

    client = LLMClient(api_key="fake-key")
    request = _build_request()

    with pytest.raises(LLMTimeoutError):
        client.complete(request)

    # API create is called exactly once (no retries for timeout)
    assert mock_instance.messages.create.call_count == 1


@patch("agent.llm.client.anthropic.Anthropic")
def test_empty_content_blocks_raises_error(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Response containing no text blocks raises LLMError."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance

    # Mock response with empty list of content blocks
    response = MockMessageResponse(text="")
    response.content = []
    mock_instance.messages.create.return_value = response

    client = LLMClient(api_key="fake-key")
    request = _build_request()

    with pytest.raises(LLMError, match="response contained no text content"):
        client.complete(request)


@patch("agent.llm.client.anthropic.Anthropic")
def test_cost_calculation_known_models(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Correct cost calculation for all known models in _PRICING."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance

    client = LLMClient(api_key="fake-key")

    # claude-opus-4-7: input=15.0/1M, output=75.0/1M
    mock_instance.messages.create.return_value = MockMessageResponse(
        text="op", input_tokens=1000, output_tokens=1000
    )
    request = _build_request(model="claude-opus-4-7")
    resp = client.complete(request)
    assert abs(resp.cost_usd - 0.09) < 1e-9

    # claude-3-7-sonnet-20250219: input=3.0/1M, output=15.0/1M
    mock_instance.messages.create.return_value = MockMessageResponse(
        text="sonnet", input_tokens=1000, output_tokens=1000
    )
    request = _build_request(model="claude-3-7-sonnet-20250219")
    resp = client.complete(request)
    assert abs(resp.cost_usd - 0.018) < 1e-9


@patch("agent.llm.client.anthropic.Anthropic")
def test_cost_calculation_unknown_model_logs_warning(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Unknown model logs a warning and returns cost 0.0."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse(
        text="ok", input_tokens=10, output_tokens=20
    )

    client = LLMClient(api_key="fake-key")
    request = _build_request(model="unknown-hypothetical-model")

    with capture_logs() as logs:
        resp = client.complete(request)

    assert resp.cost_usd == 0.0
    # Confirm a warning log is recorded for the cost calculation
    warning_logs = [log for log in logs if log.get("event") == "unknown model for cost calculation"]
    assert len(warning_logs) == 1
    assert warning_logs[0].get("model") == "unknown-hypothetical-model"


@patch("agent.llm.client.get_settings")
@patch("agent.llm.client.anthropic.Anthropic")
def test_api_key_reads_from_settings(
    mock_anthropic_cls: MagicMock, mock_get_settings: MagicMock
) -> None:
    """If api_key is None, reads from agent.config.get_settings()."""
    mock_settings = MagicMock(spec=Settings)
    mock_settings.anthropic_api_key = "settings-api-key"
    mock_get_settings.return_value = mock_settings

    LLMClient(api_key=None)

    mock_anthropic_cls.assert_called_once_with(
        api_key="settings-api-key",
        timeout=60.0,
    )


@patch("agent.llm.client.anthropic.Anthropic")
def test_latency_ms_is_non_negative(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Latency_ms is populated and non-negative."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse("ok")

    client = LLMClient(api_key="fake-key")
    request = _build_request()

    response = client.complete(request)
    assert response.latency_ms >= 0


@patch("agent.llm.client.anthropic.Anthropic")
def test_system_prompt_json_augmentation(
    mock_anthropic_cls: MagicMock,
) -> None:
    """System prompt is augmented with JSON schema only when expected_schema is set."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse("ok")

    client = LLMClient(api_key="fake-key")

    # Call without schema
    request_no_schema = _build_request(system="custom system prompt", expected_schema=None)
    client.complete(request_no_schema)
    called_system_no_schema = mock_instance.messages.create.call_args[1]["system"]
    assert called_system_no_schema == "custom system prompt"

    # Call with schema
    mock_instance.messages.create.return_value = MockMessageResponse('{"name": "Alice", "age": 30}')
    request_with_schema = _build_request(system="custom system prompt", expected_schema=ToySchema)
    client.complete(request_with_schema)
    called_system_with_schema = mock_instance.messages.create.call_args[1]["system"]
    assert "custom system prompt" in called_system_with_schema
    assert "conforms to this schema" in called_system_with_schema
    assert "ToySchema" in called_system_with_schema


@patch("agent.llm.client.anthropic.Anthropic")
def test_debug_logging_lengths_only(
    mock_anthropic_cls: MagicMock,
) -> None:
    """DEBUG log line emits lengths only, not actual prompt/message content."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance
    mock_instance.messages.create.return_value = MockMessageResponse("ok")

    client = LLMClient(api_key="fake-key")

    sys_content = "SECRET_SYSTEM_INSTRUCTIONS"
    usr_content = "SECRET_USER_PROMPT_CONTENT"
    request = _build_request(system=sys_content, user_content=usr_content)

    with capture_logs() as logs:
        client.complete(request)

    # Filter logs to the start request event
    req_logs = [log for log in logs if log.get("event") == "sending LLM request"]
    assert len(req_logs) == 1
    log = req_logs[0]

    # Verify lengths are reported
    assert log.get("system_prompt_len") == len(sys_content)
    assert log.get("user_messages_len") == len(usr_content)

    # Verify secret content is not in the log values
    for val in log.values():
        if isinstance(val, str):
            assert sys_content not in val
            assert usr_content not in val


@patch("agent.llm.client.anthropic.Anthropic")
def test_any_other_api_error_raised_as_llm_error(
    mock_anthropic_cls: MagicMock,
) -> None:
    """Any other Anthropic APIError is re-raised as LLMError with original cause."""
    mock_instance = MagicMock()
    mock_anthropic_cls.return_value = mock_instance

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx.Response(status_code=400, request=req)
    api_err = anthropic.BadRequestError(message="Bad request description", response=resp, body=None)

    mock_instance.messages.create.side_effect = api_err

    client = LLMClient(api_key="fake-key")
    request = _build_request()

    with pytest.raises(LLMError) as exc_info:
        client.complete(request)

    assert exc_info.value.__cause__ is api_err
    assert "Anthropic API error" in exc_info.value.args[0]
