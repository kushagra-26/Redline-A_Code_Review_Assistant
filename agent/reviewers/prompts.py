"""Loader for prompt files under `/prompts/`.

Each prompt is a Markdown file checked into the repo; reviewers reference
them by name (e.g. `"bugs.v1.md"`).

Results are cached per-process. Prompts are static text shipped in the
repository — they never change at runtime, and the worker calls the
loader once per file reviewed, so re-reading from disk every time is
wasteful. Tests that need a clean cache call `load_prompt.cache_clear()`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path


class PromptNotFoundError(Exception):
    """Raised when a prompt name does not resolve to an existing file."""


@lru_cache(maxsize=1)
def _find_prompts_dir() -> Path:
    """Walk up from this module to the repo root, then enter `prompts/`.

    The repo root is identified by the presence of `pyproject.toml`. This
    keeps the loader working regardless of the caller's current working
    directory (tests, the worker, scripts, etc.).

    Cached because the answer never changes within a process.
    """
    here = Path(__file__).resolve()
    for parent in (here, *here.parents):
        if (parent / "pyproject.toml").is_file():
            return parent / "prompts"
    raise PromptNotFoundError(
        "could not locate the prompts/ directory (no pyproject.toml ancestor)"
    )


@lru_cache(maxsize=None)
def load_prompt(name: str) -> str:
    """Load a prompt file from `prompts/` by name.

    Args:
        name: File name relative to `prompts/`, e.g. `"bugs.v1.md"`.

    Returns:
        The file contents as text.

    Raises:
        PromptNotFoundError: If the file does not exist.

    Notes:
        Results are cached for the lifetime of the process. Call
        `load_prompt.cache_clear()` in tests that need to observe a
        re-read.
    """
    path = _find_prompts_dir() / name
    if not path.is_file():
        raise PromptNotFoundError(f"prompt not found: {name}")
    return path.read_text(encoding="utf-8")
