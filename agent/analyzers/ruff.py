"""Ruff static-analysis runner.

Shells out to the ``ruff`` CLI, parses its JSON output, and returns
:class:`~agent.schemas.Finding` objects.

Severity mapping (Ruff rule code prefix → Finding):
    ``S``  (bandit/security) → HIGH
    ``E``  (pycodestyle errors) → MEDIUM
    ``F``  (pyflakes) → MEDIUM
    everything else → LOW

Category inference:
    ``S`` prefix → SECURITY
    everything else → SMELL

Suggested fix limitation:
    Only the first edit from ``fix.edits`` is used to build a
    :class:`SuggestedFix`.  Multi-edit fixes are rare in Ruff output;
    this is documented and will be revisited if needed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from agent.analyzers.base import AnalyzerError, write_temp_files
from agent.logging import get_logger
from agent.schemas import Category, Finding, Severity, Source, SuggestedFix

logger = get_logger(__name__)


class RuffAnalyzer:
    """Run `Ruff <https://docs.astral.sh/ruff/>`_ and convert results to Findings.

    Args:
        select: Optional list of rule selectors to pass via ``--select``.
            Defaults to ``None`` which uses Ruff's default rule set.
    """

    def __init__(self, select: list[str] | None = None) -> None:
        self._select = select

    # ------------------------------------------------------------------
    # Public API (satisfies Analyzer protocol)
    # ------------------------------------------------------------------

    def run(self, files: dict[str, str]) -> list[Finding]:
        """Analyze *files* with Ruff and return findings.

        Args:
            files: Mapping from repo-relative path to file content.

        Returns:
            List of :class:`Finding` objects.  Empty if Ruff found
            nothing.

        Raises:
            AnalyzerError: If the ``ruff`` binary is missing, exits
                with an unexpected error code, or emits unparseable
                output.
        """
        tmpdir = write_temp_files(files)
        try:
            raw = self._invoke(tmpdir)
            return self._parse(raw, tmpdir)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _invoke(self, tmpdir: Path) -> list[dict[str, Any]]:
        """Shell out to ruff and return the parsed JSON output.

        Args:
            tmpdir: Directory containing the files to scan.

        Returns:
            Parsed JSON list from Ruff's stdout.

        Raises:
            AnalyzerError: On binary-not-found, unexpected exit code, or
                malformed JSON.
        """
        cmd = [
            "ruff",
            "check",
            "--output-format=json",
            "--no-fix",
            str(tmpdir),
        ]
        if self._select:
            cmd.extend(["--select", ",".join(self._select)])

        logger.debug("invoking ruff", cmd=cmd)
        try:
            result = subprocess.run(  # noqa: S603
                cmd,
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError as err:
            raise AnalyzerError("ruff binary not found on PATH") from err

        # Exit 0 = clean, 1 = findings found.  Anything else is a crash.
        if result.returncode not in (0, 1):
            raise AnalyzerError(f"ruff exited with code {result.returncode}: {result.stderr[:500]}")

        try:
            data: list[dict[str, Any]] = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise AnalyzerError(f"ruff produced malformed JSON: {exc}") from exc

        return data

    def _parse(self, data: list[dict[str, Any]], tmpdir: Path) -> list[Finding]:
        """Convert Ruff JSON results into Finding objects.

        Args:
            data: Parsed JSON array from Ruff.
            tmpdir: The temp directory root (stripped from paths).

        Returns:
            List of validated Findings.
        """
        findings: list[Finding] = []
        tmpdir_str = str(tmpdir).replace("\\", "/")
        if not tmpdir_str.endswith("/"):
            tmpdir_str += "/"

        for item in data:
            raw_path: str = item["filename"].replace("\\", "/")
            if raw_path.startswith(tmpdir_str):
                rel_path = raw_path[len(tmpdir_str) :]
            else:
                rel_path = raw_path

            location: dict[str, int] = item["location"]
            end_location: dict[str, int] = item["end_location"]
            start_line: int = location["row"]
            end_line_raw: int = end_location["row"]
            end_line = end_line_raw if end_line_raw != start_line else None

            code: str = item["code"]
            message: str = item["message"]

            severity = self._map_severity(code)
            category = self._infer_category(code)

            title = self._make_title(message)
            explanation = self._make_explanation(message, code)

            suggested_fix = self._make_fix(item.get("fix"), start_line, end_line or start_line)

            finding = Finding(
                file=rel_path,
                line=start_line,
                end_line=end_line,
                severity=severity,
                category=category,
                source=Source.RUFF,
                title=title,
                explanation=explanation,
                suggested_fix=suggested_fix,
                confidence=0.95,
                rule_id=code,
            )
            findings.append(finding)

        return findings

    # ------------------------------------------------------------------
    # Mapping helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _map_severity(code: str) -> Severity:
        """Map a Ruff rule code to :class:`Severity`.

        Rules:
            - ``S`` prefix (bandit/security) → HIGH
            - ``E`` prefix (pycodestyle errors) or ``F`` (pyflakes) → MEDIUM
            - Everything else → LOW

        Args:
            code: Ruff rule code (e.g. ``"E501"``, ``"S101"``).

        Returns:
            Corresponding Severity enum value.
        """
        if code.startswith("S"):
            return Severity.HIGH
        if code.startswith(("E", "F")):
            return Severity.MEDIUM
        return Severity.LOW

    @staticmethod
    def _infer_category(code: str) -> Category:
        """Infer the review category from the Ruff rule code.

        Heuristic: ``S`` prefix → SECURITY, otherwise → SMELL.

        Args:
            code: Ruff rule code.

        Returns:
            Inferred category.
        """
        if code.startswith("S"):
            return Category.SECURITY
        return Category.SMELL

    @staticmethod
    def _make_title(message: str) -> str:
        """Extract a title from the Ruff message.

        Takes the first line and truncates to 120 characters.

        Args:
            message: Full Ruff message.

        Returns:
            Truncated first line suitable for a Finding title.
        """
        first_line = message.split("\n", 1)[0].strip()
        if len(first_line) > 120:
            return first_line[:117] + "..."
        # Pad very short titles to meet the 5-char minimum
        if len(first_line) < 5:
            first_line = first_line + " " * (5 - len(first_line))
        return first_line

    @staticmethod
    def _make_explanation(message: str, code: str) -> str:
        """Build the explanation field.

        Appends the rule code for context.  If the result is under 20
        characters, pads further so the explanation passes schema
        validation (``min_length=20``).

        Args:
            message: Full Ruff message.
            code: Rule code (e.g. ``"E501"``).

        Returns:
            Explanation string guaranteed to be ≥ 20 characters.
        """
        explanation = f"{message.strip()} (rule: {code})"
        if len(explanation) < 20:
            explanation = explanation + " " * (20 - len(explanation))
        return explanation

    @staticmethod
    def _make_fix(
        raw_fix: dict[str, Any] | None, start_line: int, end_line: int
    ) -> SuggestedFix | None:
        """Build a SuggestedFix from Ruff's ``fix`` field.

        Only the first edit in ``fix.edits`` is used.  Multi-edit fixes
        are rare in practice; this limitation is documented.

        Args:
            raw_fix: The ``fix`` dict from Ruff's JSON output, or None.
            start_line: Start line of the finding.
            end_line: End line of the finding.

        Returns:
            A :class:`SuggestedFix` if a fix was provided with edits,
            else None.
        """
        if raw_fix is None:
            return None
        edits: list[dict[str, Any]] = raw_fix.get("edits", [])
        if not edits:
            return None
        first_edit = edits[0]
        content: str = first_edit.get("content", "")
        return SuggestedFix(
            replacement=content,
            start_line=start_line,
            end_line=end_line,
        )
