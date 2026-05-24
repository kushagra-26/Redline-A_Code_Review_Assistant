"""
agent/schemas/finding.py

The strict schema every code-review finding must conform to, regardless of
whether it came from a static analyzer or the LLM pipeline.

Rules:
- LLM responses are parsed into `Finding` via Pydantic. Validation failures
  drop the finding silently — we do NOT try to "repair" malformed output.
- Every finding must reference a (file, line) that exists in the PR diff.
  The pipeline validates this AFTER schema parsing, in
  `agent.pipeline.validate_line_anchors`.
- `confidence` is on [0.0, 1.0]. The default posting threshold is 0.7,
  configurable per-repo in `.codereview.yml`.
- `suggested_fix` is optional but strongly preferred. A finding without a
  concrete suggestion is worth less to the reader.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


class Severity(str, Enum):
    """Severity ordering used for ranking and the per-PR comment cap.

    Order matters: when we exceed the comment cap, lower-severity findings
    are dropped first. `NIT` is opt-in via repo config and is never posted
    by default.
    """

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NIT = "nit"

    @property
    def rank(self) -> int:
        return {
            Severity.CRITICAL: 0,
            Severity.HIGH: 1,
            Severity.MEDIUM: 2,
            Severity.LOW: 3,
            Severity.NIT: 4,
        }[self]


class Category(str, Enum):
    """The four review dimensions in v1. Each has its own dedicated prompt
    in /prompts. Do not add categories without updating the prompt registry
    and the eval suite.
    """

    BUG = "bug"
    SECURITY = "security"
    PERFORMANCE = "performance"
    SMELL = "smell"


class Source(str, Enum):
    """Where the finding came from. Used for deduplication: when an LLM and
    a static analyzer flag the same line, we prefer the static analyzer
    (deterministic, cheaper to explain) and merge the LLM's explanation.
    """

    LLM = "llm"
    SEMGREP = "semgrep"
    RUFF = "ruff"
    ESLINT = "eslint"
    GITLEAKS = "gitleaks"
    TREE_SITTER = "tree_sitter"


class SuggestedFix(BaseModel):
    """A concrete code suggestion. Renders as a GitHub suggestion block
    when posted, which lets the developer apply it with one click.
    """

    replacement: str = Field(
        ...,
        description="The exact text to replace the lines [start_line, end_line] with.",
    )
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)

    @model_validator(mode="after")
    def _end_after_start(self) -> "SuggestedFix":
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line")
        return self


class Finding(BaseModel):
    """A single review comment, pre-posting.

    Findings flow:  analyzer/LLM -> Finding -> validate_line_anchors
                                 -> dedupe -> rank/threshold -> post

    The model is frozen after construction so downstream stages cannot
    silently mutate findings.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    id: UUID = Field(default_factory=uuid4)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # Anchoring -- where in the PR this comment belongs
    file: str = Field(..., min_length=1, description="Repo-relative path.")
    line: int = Field(..., ge=1, description="1-indexed line in the new file.")
    end_line: Optional[int] = Field(
        None,
        ge=1,
        description="For multi-line findings. If set, must be >= line.",
    )

    # Classification
    severity: Severity
    category: Category
    source: Source

    # Content
    title: str = Field(..., min_length=5, max_length=120)
    explanation: str = Field(..., min_length=20, max_length=2000)
    suggested_fix: Optional[SuggestedFix] = None

    # Trust signal
    confidence: float = Field(..., ge=0.0, le=1.0)

    # For static analyzers: the rule that fired. Lets us suppress noisy
    # rules per-repo without retraining anything.
    rule_id: Optional[str] = Field(None, max_length=200)

    @field_validator("file")
    @classmethod
    def _no_absolute_paths(cls, v: str) -> str:
        if v.startswith("/") or ":" in v[:3]:
            raise ValueError("file must be a repo-relative path")
        return v

    @model_validator(mode="after")
    def _end_line_consistency(self) -> "Finding":
        if self.end_line is not None and self.end_line < self.line:
            raise ValueError("end_line must be >= line")
        return self

    def is_postable(self, threshold: float, allow_nits: bool) -> bool:
        """Return True if this finding clears the configured bar for posting."""
        if self.confidence < threshold:
            return False
        if self.severity is Severity.NIT and not allow_nits:
            return False
        return True


class ReviewResult(BaseModel):
    """The aggregated output of one review run. This is what the worker
    hands to the VCS client for posting.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    pr_id: str = Field(..., description="External PR identifier (e.g. 'owner/repo#123').")
    commit_sha: str = Field(..., min_length=7, max_length=64)
    findings: list[Finding]
    summary: str = Field(
        ...,
        description="One-paragraph human summary posted as the top-level review body.",
    )

    def by_severity(self) -> dict[Severity, int]:
        counts: dict[Severity, int] = {s: 0 for s in Severity}
        for f in self.findings:
            counts[f.severity] += 1
        return counts
