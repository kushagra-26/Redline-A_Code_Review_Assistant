"""Tests for `agent.reviewers.prompts` — load_prompt + caching."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.reviewers import PromptNotFoundError, load_prompt
from agent.reviewers.prompts import _find_prompts_dir


@pytest.fixture(autouse=True)
def _clear_prompt_cache() -> None:
    """Reset the load_prompt cache between tests so call counts are predictable."""
    load_prompt.cache_clear()


def test_loading_an_existing_prompt_returns_its_contents() -> None:
    # bugs.v1.md is shipped in the repo and asserted to exist.
    contents = load_prompt("bugs.v1.md")
    assert "Bug Review" in contents
    assert "Confidence" in contents


def test_loading_a_nonexistent_prompt_raises() -> None:
    with pytest.raises(PromptNotFoundError):
        load_prompt("does_not_exist.v9.md")


def test_load_prompt_is_cached_across_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second call must hit the cache, not the filesystem."""
    real_read_text = Path.read_text
    call_count = 0

    def counting_read_text(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal call_count
        call_count += 1
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", counting_read_text)

    first = load_prompt("bugs.v1.md")
    second = load_prompt("bugs.v1.md")

    assert first == second
    assert call_count == 1


def test_path_resolution_is_independent_of_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Switching to a different working directory must not break the loader."""
    # _find_prompts_dir is itself cached; clear it so the test exercises the lookup.
    _find_prompts_dir.cache_clear()
    monkeypatch.chdir(tmp_path)

    contents = load_prompt("bugs.v1.md")
    assert "Bug Review" in contents
