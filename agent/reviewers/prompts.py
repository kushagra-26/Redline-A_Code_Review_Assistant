"""Loader for prompt files under `/prompts/`.

Each prompt is a Markdown file checked into the repo; reviewers reference
them by name (e.g. `"bugs.v1.md"`).

This module is intentionally small: prompts are static text, and the
loader's only jobs are finding the right directory and producing a clear
error when a name is missing.

Caching is added in the next commit.
"""

from __future__ import annotations

from pathlib import Path


class PromptNotFoundError(Exception):
    """Raised when a prompt name does not resolve to an existing file."""


def _find_prompts_dir() -> Path:
    """Walk up from this module to the repo root, then enter `prompts/`.

    The repo root is identified by the presence of `pyproject.toml`. This
    keeps the loader working regardless of the caller's current working
    directory (tests, the worker, scripts, etc.).
    """
    here = Path(__file__).resolve()
    for parent in (here, *here.parents):
        if (parent / "pyproject.toml").is_file():
            return parent / "prompts"
    raise PromptNotFoundError(
        "could not locate the prompts/ directory (no pyproject.toml ancestor)"
    )


def load_prompt(name: str) -> str:
    """Load a prompt file from `prompts/` by name.

    Args:
        name: File name relative to `prompts/`, e.g. `"bugs.v1.md"`.

    Returns:
        The file contents as text.

    Raises:
        PromptNotFoundError: If the file does not exist.
    """
    path = _find_prompts_dir() / name
    if not path.is_file():
        raise PromptNotFoundError(f"prompt not found: {name}")
    return path.read_text(encoding="utf-8")
