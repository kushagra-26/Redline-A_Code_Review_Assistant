"""Base class for per-category LLM reviewers.

A reviewer takes one parsed file plus that file's static-analyzer findings
and produces a list of `Finding` objects. It calls the LLM exactly once,
validates the response against a per-reviewer schema, drops any finding
whose line number does not exist in the diff, and stamps every survivor
with `source=Source.LLM` and the reviewer's own `category`.

The base does the orchestration; subclasses supply category, prompt path,
payload-batch schema, and (optionally) model.
"""

from __future__ import annotations

from abc import ABC
from typing import ClassVar

from pydantic import BaseModel

from agent.diff import DiffFile, DiffLine, validate_line_anchor
from agent.llm import LLMClient, LLMError, LLMRequest, Message
from agent.logging import logger
from agent.reviewers.prompts import load_prompt
from agent.reviewers.types import LLMFindingPayload
from agent.schemas import Category, Finding, Source, SuggestedFix


class Reviewer(ABC):
    """Abstract base for one-category LLM reviewers.

    Subclasses MUST set:
        - `category`            — which `Category` this reviewer handles.
        - `prompt_path`         — file name under `prompts/`.
        - `payload_batch_type`  — the Pydantic wrapper schema for the LLM
                                  response. Must carry a `findings` field
                                  that is a list of `LLMFindingPayload`
                                  subclasses.

    Subclasses MAY override `model` to pin a different Claude version.
    """

    category: ClassVar[Category]
    prompt_path: ClassVar[str]
    payload_batch_type: ClassVar[type[BaseModel]]
    model: ClassVar[str] = "claude-sonnet-4-6"

    def __init__(self, client: LLMClient) -> None:
        """Inject the LLM client. Tests pass a fake; the worker passes a real one."""
        self._client = client

    # ─── Public entrypoint ──────────────────────────────────────────────────

    def review(self, file: DiffFile, analyzer_findings: list[Finding]) -> list[Finding]:
        """Run the reviewer on a single file.

        Args:
            file: A parsed file with its hunks. Must not be skipped — the
                router is responsible for upstream filtering.
            analyzer_findings: Static-analyzer findings already attached to
                this file. Rendered into the user message so the LLM does
                not duplicate them.

        Returns:
            A list of `Finding` objects, every one with line anchors that
            exist in the new file. May be empty (no LLM-detected issues,
            or the LLM call failed and was swallowed).

        Notes:
            - On `LLMError` (including `LLMSchemaError`, `LLMRateLimitError`,
              `LLMTimeoutError`), returns `[]` and logs a warning. The
              pipeline keeps moving; one reviewer's silence is not fatal.
            - Findings whose `line` does not validate against the diff are
              dropped and logged at INFO. This is the enforcement point for
              CLAUDE.md's "validate line numbers" rule.
            - Confidence-threshold filtering is NOT done here — that lives
              in the aggregator (Phase 2.6).
        """
        user_message = self._render_user_message(file, analyzer_findings)
        request = LLMRequest(
            system=load_prompt(self.prompt_path),
            messages=[Message(role="user", content=user_message)],
            model=self.model,
            expected_schema=self.payload_batch_type,
        )

        try:
            response = self._client.complete(request)
        except LLMError as exc:
            logger.warning(
                "reviewer LLM call failed",
                reviewer=type(self).__name__,
                file=file.new_path,
                error_class=type(exc).__name__,
            )
            return []

        payloads = self._extract_payloads(response.parsed)
        if not payloads:
            return []

        kept: list[Finding] = []
        for payload in payloads:
            if not validate_line_anchor(file, payload.line):
                logger.info(
                    "dropped LLM finding with invalid line anchor",
                    reviewer=type(self).__name__,
                    file=file.new_path,
                    line=payload.line,
                )
                continue
            kept.append(self._payload_to_finding(payload))
        return kept

    # ─── Helpers (overridable but rarely needed) ────────────────────────────

    def _render_user_message(self, file: DiffFile, analyzer_findings: list[Finding]) -> str:
        """Render the user message: file header, diff with line numbers, analyzer findings.

        Format (documented in the prompts so the LLM knows how to read it):

            File: <path>
            Language: <lang>

            Diff to review:

            @@ +<new_start>,<new_count> @@ <optional heading>
            [<N>]  <context line>
            [<N>]+ <added line>
            [--]-  <removed line — never reference these>
            ...

            Static analyzer findings:
            - [<source>:<rule_id>] line <N>: <title>
        """
        parts: list[str] = []
        parts.append(f"File: {file.new_path}")
        parts.append(f"Language: {file.language or 'unknown'}")
        parts.append("")
        parts.append("Diff to review:")
        parts.append("")

        for hunk in file.hunks:
            heading_suffix = f" {hunk.section_heading}" if hunk.section_heading else ""
            parts.append(f"@@ +{hunk.new_start},{hunk.new_count} @@{heading_suffix}")
            for diff_line in hunk.lines:
                parts.append(self._format_diff_line(diff_line))
            parts.append("")

        analyzer_section = self._render_analyzer_findings(analyzer_findings)
        if analyzer_section:
            parts.append(analyzer_section)

        # Trim trailing blank lines but keep a single newline at the end.
        rendered = "\n".join(parts).rstrip()
        return rendered + "\n"

    @staticmethod
    def _format_diff_line(line: DiffLine) -> str:
        """Render one diff line in the format the prompt describes."""
        if line.kind == "added":
            return f"[{line.new_line_no}]+ {line.content}"
        if line.kind == "removed":
            return f"[--]-  {line.content}"
        return f"[{line.new_line_no}]  {line.content}"

    @staticmethod
    def _render_analyzer_findings(findings: list[Finding]) -> str:
        """Render the analyzer-findings section, or empty string if none.

        The header is omitted entirely when the list is empty so the
        user message does not carry a dangling label.
        """
        if not findings:
            return ""
        rendered = ["Static analyzer findings:"]
        for finding in findings:
            tag = (
                f"{finding.source.value}:{finding.rule_id}"
                if finding.rule_id
                else finding.source.value
            )
            rendered.append(f"- [{tag}] line {finding.line}: {finding.title}")
        return "\n".join(rendered)

    # ─── Internals ──────────────────────────────────────────────────────────

    @staticmethod
    def _extract_payloads(parsed: BaseModel | None) -> list[LLMFindingPayload]:
        """Pull `findings` out of a validated batch.

        Every per-reviewer `payload_batch_type` carries a `findings` field
        that is a list of `LLMFindingPayload` subclasses. We access it
        defensively because the class-level binding is dynamic; if the
        client somehow returns an unexpected shape we'd rather log and
        skip than crash.
        """
        if parsed is None:
            return []
        findings_attr = getattr(parsed, "findings", None)
        if not isinstance(findings_attr, list):
            return []
        return [item for item in findings_attr if isinstance(item, LLMFindingPayload)]

    def _payload_to_finding(self, payload: LLMFindingPayload) -> Finding:
        """Convert an LLM payload into a real `Finding`.

        The reviewer's own `category` is stamped here — we trust the
        schema-level `Literal[Category.X]` to have caught wrong-category
        responses already, but stamping makes the data flow unambiguous.
        """
        suggested_fix: SuggestedFix | None = None
        if payload.suggested_fix is not None:
            suggested_fix = SuggestedFix(
                replacement=payload.suggested_fix.replacement,
                start_line=payload.suggested_fix.start_line,
                end_line=payload.suggested_fix.end_line,
            )
        return Finding(
            file=payload.file,
            line=payload.line,
            end_line=payload.end_line,
            severity=payload.severity,
            category=self.category,
            source=Source.LLM,
            title=payload.title,
            explanation=payload.explanation,
            suggested_fix=suggested_fix,
            confidence=payload.confidence,
            rule_id=None,
        )
