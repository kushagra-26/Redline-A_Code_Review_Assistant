"""Tests for `agent.reviewers.bug.BugReviewer`.

The LLM client is never invoked for real here — every test wires in a
`_FakeClient` that captures the request and returns a canned response
(or raises a canned exception).
"""

from __future__ import annotations

from typing import cast

import pytest

from agent.diff import parse_diff
from agent.llm import (
    LLMClient,
    LLMRateLimitError,
    LLMRequest,
    LLMResponse,
    LLMSchemaError,
    LLMTimeoutError,
)
from agent.reviewers import BugLLMFindingBatch, BugLLMFindingPayload, BugReviewer
from agent.schemas import Category, Finding, Severity, Source

# ─── Fixtures ────────────────────────────────────────────────────────────────

# Standard diff used across most tests. Adds three lines (10, 11, 12);
# removes the original line 11. Context at 9 and 13.
SAMPLE_DIFF = """\
diff --git a/src/foo.py b/src/foo.py
index 1234567..89abcde 100644
--- a/src/foo.py
+++ b/src/foo.py
@@ -9,4 +9,6 @@ def my_function():
     keep_above
-    drop_me
+    added_a
+    added_b
+    added_c
     keep_below
"""


class _FakeClient(LLMClient):
    """Test double for `LLMClient`.

    Skips the parent `__init__` (which constructs an `anthropic.Anthropic`
    client and reads env vars). Tests set `canned_response` or
    `canned_exception` and inspect `last_request` after the call.
    """

    def __init__(self) -> None:
        # Intentionally skip super().__init__() — the real client wants env
        # vars we don't have in tests, and we only need `complete` here.
        self.canned_response: LLMResponse | None = None
        self.canned_exception: Exception | None = None
        self.last_request: LLMRequest | None = None

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.last_request = request
        if self.canned_exception is not None:
            raise self.canned_exception
        assert self.canned_response is not None, "test must set canned_response"
        return self.canned_response


def _response_with(batch: BugLLMFindingBatch) -> LLMResponse:
    return LLMResponse(
        content="<canned>",
        parsed=batch,
        input_tokens=100,
        output_tokens=50,
        cost_usd=0.001,
        model="claude-sonnet-4-6",
        latency_ms=42,
    )


def _payload(
    line: int,
    *,
    title: str = "Bug on a line",
    severity: Severity = Severity.MEDIUM,
) -> BugLLMFindingPayload:
    return BugLLMFindingPayload(
        file="src/foo.py",
        line=line,
        severity=severity,
        title=title,
        explanation="A clear, specific explanation longer than twenty characters.",
        confidence=0.85,
    )


def _make_reviewer(client: _FakeClient) -> BugReviewer:
    return BugReviewer(client=cast(LLMClient, client))


# ─── Happy paths ─────────────────────────────────────────────────────────────


def test_single_valid_finding_is_returned_and_stamped() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[_payload(line=10)]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    [finding] = reviewer.review(file, analyzer_findings=[])

    assert isinstance(finding, Finding)
    assert finding.file == "src/foo.py"
    assert finding.line == 10
    assert finding.category is Category.BUG
    assert finding.source is Source.LLM
    assert finding.rule_id is None


def test_empty_findings_returns_empty_list() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    assert reviewer.review(file, analyzer_findings=[]) == []


def test_multiple_valid_findings_are_all_returned() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(
        BugLLMFindingBatch(
            findings=[
                _payload(line=10, title="First bug, definitely real"),
                _payload(line=11, title="Second bug, also real"),
                _payload(line=12, title="Third bug, also real"),
            ]
        )
    )
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    findings = reviewer.review(file, analyzer_findings=[])

    assert [f.line for f in findings] == [10, 11, 12]
    assert all(f.source is Source.LLM for f in findings)
    assert all(f.category is Category.BUG for f in findings)


# ─── Line-anchor validation ──────────────────────────────────────────────────


def test_finding_with_line_not_in_diff_is_dropped() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(
        BugLLMFindingBatch(
            findings=[
                _payload(line=10, title="Valid bug on real line"),
                _payload(line=9999, title="Hallucinated line, must drop"),
            ]
        )
    )
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    findings = reviewer.review(file, analyzer_findings=[])

    assert [f.line for f in findings] == [10]


def test_finding_anchored_to_a_removed_lines_old_number_is_dropped() -> None:
    """The removed line was old line 11 — but in the new file, line 11 is
    one of the added replacements. We construct a diff where a removed
    line has an old_line_no that does NOT exist in the new file."""
    diff_text = """\
diff --git a/x.py b/x.py
index 1234567..89abcde 100644
--- a/x.py
+++ b/x.py
@@ -1,4 +1,2 @@
 keep
-drop1
-drop2
 tail
"""
    client = _FakeClient()
    client.canned_response = _response_with(
        BugLLMFindingBatch(
            findings=[
                _payload(line=3, title="Pointing at a gone line"),  # only exists in old
                _payload(line=2, title="Valid anchor on context"),  # exists in new
            ]
        )
    )
    reviewer = _make_reviewer(client)

    [file] = parse_diff(diff_text).files
    findings = reviewer.review(file, analyzer_findings=[])

    assert [f.line for f in findings] == [2]


# ─── Error swallowing ────────────────────────────────────────────────────────


def test_schema_error_returns_empty_list() -> None:
    client = _FakeClient()
    client.canned_exception = LLMSchemaError("malformed JSON", raw_response="not json")
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    assert reviewer.review(file, analyzer_findings=[]) == []


def test_rate_limit_error_returns_empty_list() -> None:
    client = _FakeClient()
    client.canned_exception = LLMRateLimitError("retries exhausted")
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    assert reviewer.review(file, analyzer_findings=[]) == []


def test_timeout_error_returns_empty_list() -> None:
    client = _FakeClient()
    client.canned_exception = LLMTimeoutError("timed out")
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    assert reviewer.review(file, analyzer_findings=[]) == []


# ─── Request construction ───────────────────────────────────────────────────


def test_reviewer_pins_sonnet_4_6() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    reviewer.review(file, analyzer_findings=[])

    assert client.last_request is not None
    assert client.last_request.model == "claude-sonnet-4-6"


def test_request_carries_the_bug_batch_schema() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    reviewer.review(file, analyzer_findings=[])

    assert client.last_request is not None
    assert client.last_request.expected_schema is BugLLMFindingBatch


def test_system_prompt_is_the_bugs_v1_file() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    reviewer.review(file, analyzer_findings=[])

    assert client.last_request is not None
    system = client.last_request.system
    assert "Bug Review" in system
    assert "What counts as a bug" in system


# ─── User message rendering ──────────────────────────────────────────────────


def test_user_message_includes_file_header_and_diff() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    reviewer.review(file, analyzer_findings=[])

    assert client.last_request is not None
    msg = client.last_request.messages[0].content
    assert "File: src/foo.py" in msg
    assert "Language: python" in msg
    # The new-line markers must be present for added lines.
    assert "[10]+" in msg
    assert "[11]+" in msg
    assert "[12]+" in msg
    # Removed lines render with the no-anchor marker.
    assert "[--]-" in msg


def test_user_message_renders_analyzer_findings_when_present() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[]))
    reviewer = _make_reviewer(client)

    analyzer_finding = Finding(
        file="src/foo.py",
        line=10,
        severity=Severity.LOW,
        category=Category.SMELL,
        source=Source.RUFF,
        title="line too long",
        explanation="ruff says this line exceeds the max length configured in pyproject.toml.",
        confidence=1.0,
        rule_id="E501",
    )

    [file] = parse_diff(SAMPLE_DIFF).files
    reviewer.review(file, analyzer_findings=[analyzer_finding])

    assert client.last_request is not None
    msg = client.last_request.messages[0].content
    assert "Static analyzer findings:" in msg
    assert "[ruff:E501] line 10: line too long" in msg


def test_user_message_omits_analyzer_section_when_list_is_empty() -> None:
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    reviewer.review(file, analyzer_findings=[])

    assert client.last_request is not None
    msg = client.last_request.messages[0].content
    # No empty heading hanging at the bottom.
    assert "Static analyzer findings:" not in msg


# ─── Source stamping ─────────────────────────────────────────────────────────


def test_source_is_always_llm_regardless_of_payload() -> None:
    """The payload type has no `source` field, but verify the reviewer's stamp."""
    client = _FakeClient()
    client.canned_response = _response_with(BugLLMFindingBatch(findings=[_payload(line=10)]))
    reviewer = _make_reviewer(client)

    [file] = parse_diff(SAMPLE_DIFF).files
    [finding] = reviewer.review(file, analyzer_findings=[])

    assert finding.source is Source.LLM


# ─── Schema enforcement at the payload boundary ──────────────────────────────


def test_bug_payload_rejects_wrong_category() -> None:
    """The Literal[Category.BUG] narrowing must trip on a non-bug category."""
    with pytest.raises(ValueError):
        BugLLMFindingPayload(
            file="x.py",
            line=1,
            severity=Severity.MEDIUM,
            category=Category.SECURITY,  # type: ignore[arg-type]
            title="Wrong category for bug reviewer",
            explanation="Should be rejected by the Literal narrowing.",
            confidence=0.9,
        )
