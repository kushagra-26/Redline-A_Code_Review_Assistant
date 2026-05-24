"""Unified-diff parser.

Turns the text emitted by `git diff` into structured `DiffFile`/`DiffHunk`
objects. This is the foundation for the entire review pipeline: every
downstream stage trusts the line numbers this module produces.

Scope and non-goals:
    - We parse what `git diff` produces. Other patch dialects (Mercurial,
      `diff -u` without `diff --git`) are out of scope.
    - We strip the `a/`/`b/` prefix and unwrap surrounding double quotes
      on quoted paths. Full C-escape decoding (`\\n`, `\\xNN`, etc.) is
      not implemented — such paths are vanishingly rare in production
      code and adding decoding here invites subtle bugs.
    - The `\\ No newline at end of file` marker is recognised and
      skipped silently. It is metadata, not content.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from fnmatch import fnmatch
from pathlib import PurePosixPath

from agent.diff.models import (
    DiffFile,
    DiffHunk,
    DiffLine,
    FileStatus,
    ParsedDiff,
)

_HUNK_HEADER_RE = re.compile(
    r"^@@ -(?P<old_start>\d+)(?:,(?P<old_count>\d+))?"
    r" \+(?P<new_start>\d+)(?:,(?P<new_count>\d+))? @@(?P<heading>.*)$"
)

_LANGUAGE_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".rb": "ruby",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".swift": "swift",
    ".php": "php",
    ".scala": "scala",
    ".sh": "bash",
    ".sql": "sql",
}


# ─── Public API ──────────────────────────────────────────────────────────────


def parse_diff(raw: str) -> ParsedDiff:
    """Parse unified-diff text into a structured `ParsedDiff`.

    Args:
        raw: The diff exactly as `git diff` produced it. Empty input
            returns an empty `ParsedDiff`.

    Returns:
        A `ParsedDiff` with one `DiffFile` per `diff --git ...` section.

    Notes:
        - Binary files yield a `DiffFile` with `is_binary=True` and
          no hunks; they do not raise.
        - Mode-only changes and 100%-similarity renames also have empty
          `hunks`, with the appropriate `status`.
        - Lines that do not begin a recognised section are skipped, so
          patch preambles or trailing junk are tolerated.
    """
    lines = raw.splitlines()
    files: list[DiffFile] = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("diff --git "):
            file, i = _parse_file_section(lines, i)
            files.append(file)
        else:
            i += 1
    return ParsedDiff(files=files, raw_size_bytes=len(raw.encode("utf-8")))


def iter_changed_lines(file: DiffFile) -> Iterator[tuple[int, str]]:
    """Yield `(new_line_no, content)` for every added line in `file`.

    The LLM pipeline uses this to decide which lines it is allowed to
    comment on. Context and removed lines are not yielded — only `+`
    lines are candidates for review.

    Args:
        file: A parsed file.

    Yields:
        Tuples of `(new_line_no, content)`. `new_line_no` is guaranteed
        non-None for added lines (enforced by `DiffLine` validation).
    """
    for hunk in file.hunks:
        for line in hunk.lines:
            if line.kind == "added":
                assert line.new_line_no is not None  # model invariant
                yield line.new_line_no, line.content


def is_reviewable(file: DiffFile, ignore_globs: list[str]) -> bool:
    """Return True if this file should be sent through the review pipeline.

    A file is *not* reviewable when:
        - It is binary (no source text to review).
        - It is deleted (nothing exists in the new tree to comment on).
        - Its new path matches any glob in `ignore_globs` (fnmatch).
        - Its language is unknown (no analyzer or prompt covers it).

    Args:
        file: A parsed file.
        ignore_globs: Patterns from `.codereview.yml` `paths.ignore`.
            Empty list means "ignore nothing".

    Returns:
        True iff the file is a candidate for review.
    """
    if file.is_binary:
        return False
    if file.status is FileStatus.DELETED:
        return False
    if file.new_path is None:
        return False
    if file.language is None:
        return False
    return not any(fnmatch(file.new_path, pat) for pat in ignore_globs)


def validate_line_anchor(file: DiffFile, line: int) -> bool:
    """Return True if `line` is a legal anchor for a finding on `file`.

    A line is legal iff it appears as the `new_line_no` of an added or
    context line in any hunk. Removed lines fail validation because they
    no longer exist in the new tree.

    This is the enforcement point for the "validate line numbers" rule
    from CLAUDE.md. LLMs hallucinate line numbers; findings whose anchor
    fails this check are dropped before posting.

    Args:
        file: A parsed file.
        line: A 1-indexed line number from a `Finding`.

    Returns:
        True iff `line` exists in the new file within a parsed hunk.
    """
    for hunk in file.hunks:
        for diff_line in hunk.lines:
            if diff_line.kind == "removed":
                continue
            if diff_line.new_line_no == line:
                return True
    return False


# ─── Internals ───────────────────────────────────────────────────────────────


def _parse_file_section(lines: list[str], start: int) -> tuple[DiffFile, int]:
    """Parse one `diff --git ...` section. Returns (file, index_after_section)."""
    a_raw, b_raw = _split_header_paths(lines[start][len("diff --git ") :])
    old_path: str | None = _strip_prefix(a_raw)
    new_path: str | None = _strip_prefix(b_raw)
    status = FileStatus.MODIFIED
    is_binary = False

    i = start + 1
    # Walk metadata lines until we hit a hunk, the next file, or EOF.
    while i < len(lines):
        line = lines[i]
        if line.startswith(("diff --git ", "@@")):
            break
        if line.startswith("new file mode"):
            status = FileStatus.ADDED
        elif line.startswith("deleted file mode"):
            status = FileStatus.DELETED
        elif line.startswith("rename from "):
            status = FileStatus.RENAMED
            old_path = _strip_prefix(line[len("rename from ") :])
        elif line.startswith("rename to "):
            status = FileStatus.RENAMED
            new_path = _strip_prefix(line[len("rename to ") :])
        elif line.startswith("copy from "):
            status = FileStatus.COPIED
            old_path = _strip_prefix(line[len("copy from ") :])
        elif line.startswith("copy to "):
            status = FileStatus.COPIED
            new_path = _strip_prefix(line[len("copy to ") :])
        elif line.startswith("Binary files "):
            is_binary = True
        elif line.startswith("--- "):
            path = line[4:]
            old_path = None if path == "/dev/null" else _strip_prefix(path)
        elif line.startswith("+++ "):
            path = line[4:]
            new_path = None if path == "/dev/null" else _strip_prefix(path)
        i += 1

    # /dev/null on one side may be the only signal that this is an
    # add/delete — promote the status if no explicit mode line set it.
    if status is FileStatus.MODIFIED:
        if old_path is None and new_path is not None:
            status = FileStatus.ADDED
        elif new_path is None and old_path is not None:
            status = FileStatus.DELETED

    hunks: list[DiffHunk] = []
    while i < len(lines) and lines[i].startswith("@@"):
        hunk, i = _parse_hunk(lines, i)
        hunks.append(hunk)

    return (
        DiffFile(
            old_path=old_path,
            new_path=new_path,
            status=status,
            hunks=hunks,
            is_binary=is_binary,
            language=_detect_language(new_path),
        ),
        i,
    )


def _parse_hunk(lines: list[str], start: int) -> tuple[DiffHunk, int]:
    """Parse one hunk starting at `lines[start]`. Returns (hunk, next_index)."""
    match = _HUNK_HEADER_RE.match(lines[start])
    if match is None:
        raise ValueError(f"malformed hunk header: {lines[start]!r}")

    old_start = int(match.group("old_start"))
    new_start = int(match.group("new_start"))
    old_count = _count(match.group("old_count"))
    new_count = _count(match.group("new_count"))
    heading_raw = match.group("heading") or ""
    heading_stripped = heading_raw.strip()
    section_heading = heading_stripped or None

    hunk_lines: list[DiffLine] = []
    cur_old, cur_new = old_start, new_start

    i = start + 1
    while i < len(lines):
        line = lines[i]
        if line.startswith(("@@", "diff --git ")):
            break
        if line.startswith("\\"):
            # "\ No newline at end of file" — metadata, not content.
            i += 1
            continue
        if line.startswith("+"):
            hunk_lines.append(
                DiffLine(
                    kind="added",
                    content=line[1:],
                    old_line_no=None,
                    new_line_no=cur_new,
                )
            )
            cur_new += 1
        elif line.startswith("-"):
            hunk_lines.append(
                DiffLine(
                    kind="removed",
                    content=line[1:],
                    old_line_no=cur_old,
                    new_line_no=None,
                )
            )
            cur_old += 1
        elif line.startswith(" "):
            hunk_lines.append(
                DiffLine(
                    kind="context",
                    content=line[1:],
                    old_line_no=cur_old,
                    new_line_no=cur_new,
                )
            )
            cur_old += 1
            cur_new += 1
        else:
            # An unprefixed line in a hunk is malformed. Bail to the
            # outer loop rather than crash; downstream code can still
            # work with the lines we have.
            break
        i += 1

    return (
        DiffHunk(
            old_start=old_start,
            old_count=old_count,
            new_start=new_start,
            new_count=new_count,
            lines=hunk_lines,
            section_heading=section_heading,
        ),
        i,
    )


def _count(group: str | None) -> int:
    """Decode an optional hunk count. Missing means 1; explicit 0 stays 0."""
    return int(group) if group is not None else 1


def _split_header_paths(rest: str) -> tuple[str, str]:
    """Extract the two paths from a `diff --git <a> <b>` header.

    Git's heuristic: when no rename, both paths are equal, so split at
    the midpoint. For renames or unusual paths git uses C-style quoting:
    `diff --git "a/x" "b/y"`. We handle both. Paths with embedded spaces
    *and* different lengths cannot be unambiguously split here; for
    those the `rename from`/`rename to` lines carry the real truth.
    """
    if rest.startswith('"') and '" "' in rest:
        a, b = rest.split('" "', 1)
        return a + '"', '"' + b
    n = len(rest)
    if n >= 1 and n % 2 == 1 and rest[n // 2] == " ":
        return rest[: n // 2], rest[n // 2 + 1 :]
    idx = rest.find(" b/")
    if idx >= 0:
        return rest[:idx], rest[idx + 1 :]
    a, _, b = rest.rpartition(" ")
    return a, b


def _strip_prefix(path: str) -> str:
    """Strip git's `a/`/`b/` prefix and unwrap surrounding double quotes."""
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path


def _detect_language(path: str | None) -> str | None:
    if path is None:
        return None
    return _LANGUAGE_BY_EXT.get(PurePosixPath(path).suffix)
