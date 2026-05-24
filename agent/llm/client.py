"""Anthropic LLM client implementation with retries, cost tracking, and logging."""

from __future__ import annotations

import json
import re
import secrets
import time
from typing import Optional

import anthropic
from pydantic import BaseModel, ValidationError

from agent.config import get_settings
from agent.llm.types import (
    LLMError,
    LLMRateLimitError,
    LLMRequest,
    LLMResponse,
    LLMSchemaError,
    LLMTimeoutError,
)
from agent.logging import logger

# Model pricing per 1 million tokens: (input_price_per_million, output_price_per_million)
# Kept in sync with Anthropic's published pricing:
# https://www.anthropic.com/pricing
_PRICING: dict[str, tuple[float, float]] = {
    "claude-sonnet-4-5": (3.0, 15.0),
    "claude-opus-4-7": (15.0, 75.0),
    "claude-3-5-sonnet-20241022": (3.0, 15.0),
    "claude-3-7-sonnet-20250219": (3.0, 15.0),
}


def _compute_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Compute the USD cost of a request based on input and output token counts.

    If the model is not found in _PRICING, logs a warning and returns 0.0.
    """
    pricing = _PRICING.get(model)
    if not pricing:
        logger.warning("unknown model for cost calculation", model=model)
        return 0.0

    input_price, output_price = pricing
    cost = (input_tokens * input_price / 1_000_000.0) + (output_tokens * output_price / 1_000_000.0)
    return cost


class LLMClient:
    """A thread-safe wrapper around the Anthropic Claude API client.

    Handles retries for rate limits, times requests, validates JSON outputs against
    Pydantic schemas, and tracks token costs.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        timeout_seconds: float = 60.0,
        max_retries: int = 3,
    ) -> None:
        """Initialize the LLM client.

        Args:
            api_key: The Anthropic API key. If not provided, reads from settings.
            timeout_seconds: Timeout for requests in seconds.
            max_retries: Maximum number of rate limit retries.
        """
        self._api_key = api_key or get_settings().anthropic_api_key
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._client = anthropic.Anthropic(
            api_key=self._api_key,
            timeout=timeout_seconds,
        )

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Send a completion request to the Anthropic API.

        Args:
            request: The LLMRequest containing the prompt, model parameters,
                and optional expected schema.

        Returns:
            The LLMResponse containing the text output and metadata.

        Raises:
            LLMRateLimitError: If retries are exhausted on HTTP 429.
            LLMTimeoutError: If the request times out.
            LLMSchemaError: If parsing against expected_schema fails.
            LLMError: For other API or invocation errors.
        """
        system_prompt = request.system
        if request.expected_schema:
            schema_json = json.dumps(request.expected_schema.model_json_schema())
            system_prompt += (
                f"\n\nRespond with a single JSON object that conforms to this schema:\n"
                f"{schema_json}\n"
                f"Make sure to output ONLY valid JSON. Do not include extra prose outside the JSON."
            )

        user_message_len = sum(len(m.content) for m in request.messages)

        logger.debug(
            "sending LLM request",
            model=request.model,
            max_tokens=request.max_tokens,
            temperature=request.temperature,
            system_prompt_len=len(system_prompt),
            user_messages_len=user_message_len,
        )

        attempt = 0
        start_time = time.monotonic()

        while True:
            try:
                # Convert our Message models to the dict structure expected by the Anthropic SDK
                messages_payload = [
                    {"role": m.role, "content": m.content} for m in request.messages
                ]

                response = self._client.messages.create(
                    model=request.model,
                    max_tokens=request.max_tokens,
                    temperature=request.temperature,
                    system=system_prompt,
                    messages=messages_payload,  # type: ignore[arg-type]
                )
                break
            except anthropic.RateLimitError as err:
                attempt += 1
                if attempt > self._max_retries:
                    raise LLMRateLimitError(
                        f"Rate limit exceeded after {self._max_retries} attempts"
                    ) from err

                jitter = secrets.SystemRandom().uniform(0.0, 1.0)
                sleep_duration = (2**attempt) + jitter
                logger.warning(
                    "rate limit encountered, retrying with backoff",
                    attempt=attempt,
                    sleep_duration=sleep_duration,
                )
                time.sleep(sleep_duration)
            except anthropic.APITimeoutError as err:
                raise LLMTimeoutError(f"Request timed out: {err}") from err
            except anthropic.APIError as err:
                raise LLMError(f"Anthropic API error: {err}") from err

        latency_ms = int((time.monotonic() - start_time) * 1000)

        # Extract text content from the blocks
        text_blocks = [block.text for block in response.content if block.type == "text"]
        if not text_blocks:
            raise LLMError("response contained no text content")

        raw_text = "".join(text_blocks)

        parsed_object: Optional[BaseModel] = None
        schema_status = "not_requested"

        if request.expected_schema:
            try:
                extracted_json = self._extract_json_block(raw_text)
                parsed_data = json.loads(extracted_json)
                parsed_object = request.expected_schema.model_validate(parsed_data)
                schema_status = "success"
            except (ValueError, ValidationError, json.JSONDecodeError) as exc:
                schema_status = "failed"
                # Truncate error message and raw response to ~500 chars to avoid oversized logs
                err_msg = f"Schema validation failed: {exc}"
                truncated_raw = raw_text[:500] + ("..." if len(raw_text) > 500 else "")
                logger.warning(
                    "schema validation failed",
                    error=err_msg,
                    raw_response=truncated_raw,
                )
                raise LLMSchemaError(
                    f"Response failed schema validation: {err_msg}",
                    raw_response=raw_text,
                ) from exc

        # Calculate cost
        input_tokens = response.usage.input_tokens
        output_tokens = response.usage.output_tokens
        cost_usd = _compute_cost(request.model, input_tokens, output_tokens)

        logger.info(
            "LLM request completed",
            model=request.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            schema_validation_status=schema_status,
        )

        return LLMResponse(
            content=raw_text,
            parsed=parsed_object,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            model=request.model,
            latency_ms=latency_ms,
        )

    @staticmethod
    def _extract_json_block(text: str) -> str:
        """Find the first balanced JSON object {...} within the text using a regex-guided search.

        Raises:
            ValueError: If no balanced curly brace block can be identified.
        """
        match = re.search(r"\{", text)
        if not match:
            raise ValueError("No JSON object '{' found in response")

        start_idx = match.start()
        depth = 0
        in_string = False
        escape = False

        for idx in range(start_idx, len(text)):
            char = text[idx]

            if escape:
                escape = False
                continue

            if char == "\\":
                escape = True
                continue

            if char == '"':
                in_string = not in_string
                continue

            if not in_string:
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        return text[start_idx : idx + 1]

        raise ValueError("Unbalanced curly braces in response JSON block")
