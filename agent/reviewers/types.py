"""Payload schemas the LLM produces.

These mirror `agent.schemas.Finding`'s shape *minus* the fields the LLM
has no business setting: `id`, `created_at`, and `source`. The reviewer
stamps `source=Source.LLM` (and the reviewer's own `Category`) when it
converts a payload into a real `Finding`.

The wrapper class `LLMFindingBatch` exists because the LLM client's
JSON extractor finds the first balanced `{...}` block — a dict root.
A bare list response cannot be parsed cleanly, so every batch is a
single-key dict carrying the list.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from agent.schemas import Category, Severity


class LLMSuggestedFix(BaseModel):
    """A concrete code suggestion produced by the LLM.

    Mirrors `agent.schemas.SuggestedFix`. Independent so changes to the
    internal schema do not silently rewrite the LLM contract.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    replacement: str = Field(
        ...,
        description="The exact text to replace lines [start_line, end_line] with.",
    )
    start_line: int = Field(..., ge=1, description="1-indexed start line.")
    end_line: int = Field(..., ge=1, description="1-indexed end line, >= start_line.")


class LLMFindingPayload(BaseModel):
    """One finding as the LLM produces it.

    Subclasses narrow `category` via `Literal[Category.X]` so the schema
    rejects findings tagged with the wrong category — this catches LLM
    drift between concern prompts.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    file: str = Field(..., min_length=1, description="Repo-relative path.")
    line: int = Field(..., ge=1, description="1-indexed line in the new file.")
    end_line: int | None = Field(
        None,
        ge=1,
        description="For multi-line findings. If set, must be >= line.",
    )
    severity: Severity = Field(..., description="One of critical/high/medium/low/nit.")
    category: Category = Field(..., description="Review category. Stamped by the reviewer.")
    title: str = Field(
        ...,
        min_length=5,
        max_length=120,
        description="Short headline shown as the GitHub comment subject.",
    )
    explanation: str = Field(
        ...,
        min_length=20,
        max_length=2000,
        description="Why this is a problem and what should change.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Subjective LLM confidence. Findings below 0.7 are dropped downstream.",
    )
    suggested_fix: LLMSuggestedFix | None = Field(
        None,
        description="Optional concrete code suggestion.",
    )


class LLMFindingBatch(BaseModel):
    """The default LLM response wrapper: a list of generic findings.

    Per-reviewer batches subclass this *pattern* (not this class — Pydantic
    list-narrowing across inheritance is awkward) with the same shape but a
    payload type narrowed via `Literal[Category.X]`.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    findings: list[LLMFindingPayload] = Field(
        default_factory=list,
        description="List of findings. Empty means no problems were detected.",
    )
