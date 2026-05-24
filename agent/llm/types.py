"""Types and schemas for the LLM client.

All models conform to the project convention: frozen, Pydantic v2,
and forbidding extra fields.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Message(BaseModel):
    """A single message in the conversation.

    System prompts are defined separately on the request.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    role: Literal["user", "assistant"] = Field(
        ...,
        description="The role of the message sender.",
    )
    content: str = Field(
        ...,
        description="The text content of the message.",
    )


class LLMRequest(BaseModel):
    """A request to be sent to the LLM client."""

    model_config = {
        "frozen": True,
        "extra": "forbid",
        "arbitrary_types_allowed": True,
    }

    system: str = Field(
        ...,
        description="The system prompt containing instructions and context.",
    )
    messages: list[Message] = Field(
        ...,
        description="The list of conversation messages (typically a single user message in v1).",
    )
    model: str = Field(
        "claude-sonnet-4-5",
        description="The model name to invoke.",
    )
    max_tokens: int = Field(
        4096,
        description="The maximum number of tokens to generate.",
    )
    temperature: float = Field(
        0.0,
        description="The temperature for generation (0.0 for deterministic).",
    )
    expected_schema: Optional[type[BaseModel]] = Field(
        None,
        description="If set, the client parses the response against this Pydantic schema.",
    )


class LLMResponse(BaseModel):
    """The outcome of a successful LLM invocation."""

    model_config = {"frozen": True, "extra": "forbid"}

    content: str = Field(
        ...,
        description="The raw text response from the model.",
    )
    parsed: Optional[BaseModel] = Field(
        None,
        description="Parsed Pydantic object if schema validation succeeded.",
    )
    input_tokens: int = Field(
        ...,
        description="Number of input tokens consumed.",
    )
    output_tokens: int = Field(
        ...,
        description="Number of output tokens generated.",
    )
    cost_usd: float = Field(
        ...,
        description="The calculated USD cost of the request.",
    )
    model: str = Field(
        ...,
        description="The exact model name used to satisfy the request.",
    )
    latency_ms: int = Field(
        ...,
        description="The round-trip latency in milliseconds.",
    )


class LLMError(Exception):
    """Base exception for all LLM client failures."""


class LLMRateLimitError(LLMError):
    """Raised when request retries are exhausted due to rate limits (HTTP 429)."""


class LLMTimeoutError(LLMError):
    """Raised when an API request times out."""


class LLMSchemaError(LLMError):
    """Raised when JSON parsing or schema validation fails.

    Includes raw content and validation details.
    """

    def __init__(self, message: str, raw_response: str) -> None:
        super().__init__(message)
        self.raw_response = raw_response
