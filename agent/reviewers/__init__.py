"""Per-category LLM reviewers.

Public API:

- Payload types:    `LLMFindingPayload`, `LLMFindingBatch`, `LLMSuggestedFix`.
- Base class:       `Reviewer`.
- Concrete:         `BugReviewer` (with `BugLLMFindingPayload`,
                    `BugLLMFindingBatch`).
- Prompts:          `load_prompt`, `PromptNotFoundError`.

The base `Reviewer` class is abstract; concrete reviewers set their
category, prompt path, and payload-batch schema as class variables.
"""

from agent.reviewers.base import Reviewer
from agent.reviewers.bug import (
    BugLLMFindingBatch,
    BugLLMFindingPayload,
    BugReviewer,
)
from agent.reviewers.prompts import PromptNotFoundError, load_prompt
from agent.reviewers.types import (
    LLMFindingBatch,
    LLMFindingPayload,
    LLMSuggestedFix,
)

__all__ = [
    "BugLLMFindingBatch",
    "BugLLMFindingPayload",
    "BugReviewer",
    "LLMFindingBatch",
    "LLMFindingPayload",
    "LLMSuggestedFix",
    "PromptNotFoundError",
    "Reviewer",
    "load_prompt",
]
