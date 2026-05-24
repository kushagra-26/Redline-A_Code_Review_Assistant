"""Unified-diff parsing for the review pipeline.

Public API:

- Data model: `DiffLine`, `DiffHunk`, `DiffFile`, `FileStatus`, `ParsedDiff`.
- Parser: `parse_diff(raw)` returning `ParsedDiff`.
- Helpers: `iter_changed_lines`, `is_reviewable`, `validate_line_anchor`.

Downstream stages should import from this package, not from
`agent.diff.parser` or `agent.diff.models` directly.
"""

from agent.diff.models import (
    DiffFile,
    DiffHunk,
    DiffLine,
    FileStatus,
    ParsedDiff,
)
from agent.diff.parser import (
    is_reviewable,
    iter_changed_lines,
    parse_diff,
    validate_line_anchor,
)

__all__ = [
    "DiffFile",
    "DiffHunk",
    "DiffLine",
    "FileStatus",
    "ParsedDiff",
    "is_reviewable",
    "iter_changed_lines",
    "parse_diff",
    "validate_line_anchor",
]
