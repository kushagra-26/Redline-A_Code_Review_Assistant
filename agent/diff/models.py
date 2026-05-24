"""Structured data model for a parsed unified diff.

These models are the contract between the diff parser and every downstream
stage (file router, analyzers, LLM pipeline, finding validator). They are
frozen so a hunk cannot be mutated mid-pipeline, and they reject unknown
keys so a malformed parse fails loudly rather than silently.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class FileStatus(str, Enum):
    """How a file is changed in this diff.

    `modified` covers pure content changes and mode-only changes. `renamed`
    and `copied` always carry both `old_path` and `new_path`; `added` has
    no `old_path` and `deleted` has no `new_path`.
    """

    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"
    COPIED = "copied"


class DiffLine(BaseModel):
    """One line of a hunk.

    Invariants enforced by validation:
        - `added` lines carry only `new_line_no`.
        - `removed` lines carry only `old_line_no`.
        - `context` lines carry both.

    The `content` is the line text with the leading `+`/`-`/` ` prefix
    stripped. It never includes a trailing newline.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    kind: Literal["added", "removed", "context"]
    content: str
    old_line_no: int | None = Field(None, ge=1)
    new_line_no: int | None = Field(None, ge=1)

    @model_validator(mode="after")
    def _line_numbers_match_kind(self) -> DiffLine:
        if self.kind == "added":
            if self.old_line_no is not None or self.new_line_no is None:
                raise ValueError("added lines have new_line_no only")
        elif self.kind == "removed":
            if self.new_line_no is not None or self.old_line_no is None:
                raise ValueError("removed lines have old_line_no only")
        else:
            if self.old_line_no is None or self.new_line_no is None:
                raise ValueError("context lines have both line numbers")
        return self


class DiffHunk(BaseModel):
    """One `@@ ... @@` block.

    `old_count` / `new_count` may be 0 — that is how unified diff encodes
    "this side is empty", which appears for added files (`-0,0`) and
    deleted files (`+0,0`).
    """

    model_config = {"frozen": True, "extra": "forbid"}

    old_start: int = Field(..., ge=0)
    old_count: int = Field(..., ge=0)
    new_start: int = Field(..., ge=0)
    new_count: int = Field(..., ge=0)
    lines: list[DiffLine]
    section_heading: str | None = None


class DiffFile(BaseModel):
    """One file's worth of changes.

    Binary files set `is_binary=True` and carry an empty `hunks` list.
    Mode-only changes and 100%-similarity renames likewise have no hunks.
    `language` is filled in by a small extension lookup; unknown
    extensions yield `None`.
    """

    model_config = {"frozen": True, "extra": "forbid"}

    old_path: str | None
    new_path: str | None
    status: FileStatus
    hunks: list[DiffHunk]
    is_binary: bool = False
    language: str | None = None

    @model_validator(mode="after")
    def _paths_match_status(self) -> DiffFile:
        if self.old_path is None and self.new_path is None:
            raise ValueError("at least one of old_path/new_path must be set")
        if self.status is FileStatus.ADDED and self.old_path is not None:
            raise ValueError("added files have no old_path")
        if self.status is FileStatus.DELETED and self.new_path is not None:
            raise ValueError("deleted files have no new_path")
        return self


class ParsedDiff(BaseModel):
    """The top-level result of `parse_diff`."""

    model_config = {"frozen": True, "extra": "forbid"}

    files: list[DiffFile]
    raw_size_bytes: int = Field(..., ge=0)
