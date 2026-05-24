"""Top-level entry point for the review pipeline.

This is a stub. The real implementation lands in Phase 2 — diff parsing,
static analyzers, the LLM pipeline, dedup, ranking, and threshold filtering
all hang off this single function.

The signature is intentionally fixed now so the worker, the eval harness,
and the API can wire against it without churn.
"""

from __future__ import annotations

from agent.schemas import ReviewResult


def run_review(
    diff: str,
    languages: list[str],
    prompt_overrides: dict[str, str],
) -> ReviewResult:
    """Run the full review pipeline against a unified diff.

    Args:
        diff: The unified diff text to review. Whole files must not be
            passed — see the "diffs only" rule in CLAUDE.md.
        languages: Language hints derived from the changed files'
            extensions. Used to pick which static analyzers to run.
        prompt_overrides: Optional category→prompt-version overrides used
            by the eval harness to A/B prompts (e.g. {"bugs": "bugs.v3"}).
            Empty dict in production.

    Returns:
        A `ReviewResult` containing all findings that cleared dedup,
        line-anchor validation, and the configured confidence threshold.

    Raises:
        NotImplementedError: Until Phase 2 lands.
    """
    raise NotImplementedError("Phase 2 — review pipeline not yet implemented.")
