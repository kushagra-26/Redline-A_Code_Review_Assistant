"""The bug reviewer.

One concern per prompt (CLAUDE.md). This reviewer finds bugs: code that
is incorrect, will fail at runtime, or behaves differently than the
author intended. Other reviewers handle security, performance, and
smells — and the schema below enforces that by pinning every payload
to `category=Category.BUG` via `Literal`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from agent.reviewers.base import Reviewer
from agent.reviewers.types import LLMFindingPayload
from agent.schemas import Category


class BugLLMFindingPayload(LLMFindingPayload):
    """A bug finding as the LLM produces it.

    Narrows `category` to `Category.BUG` so the schema rejects any
    finding the LLM tags with another category — that catches the
    common drift where a "bug" reviewer surfaces a security issue.
    """

    category: Literal[Category.BUG] = Field(
        Category.BUG,
        description="Must be the literal string 'bug'.",
    )


class BugLLMFindingBatch(BaseModel):
    """LLM response wrapper for the bug reviewer.

    A dict root is required by the LLM client's JSON extractor, so this
    wraps the list under a single `findings` key.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    findings: list[BugLLMFindingPayload] = Field(
        default_factory=list,
        description="List of bug findings. Empty means no bugs were detected.",
    )


class BugReviewer(Reviewer):
    """LLM reviewer for the `bug` category.

    Pins Sonnet 4.6 — the right cost/quality tier for per-file diff
    review. Override at construction time only if A/B testing.
    """

    category = Category.BUG
    prompt_path = "bugs.v1.md"
    payload_batch_type = BugLLMFindingBatch
    model = "claude-sonnet-4-6"
