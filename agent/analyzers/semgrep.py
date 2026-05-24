"""Semgrep static-analysis runner.

Shells out to the ``semgrep`` CLI, parses its JSON output, and returns
:class:`~agent.schemas.Finding` objects.

Severity mapping (Semgrep → Finding):
    ERROR   → HIGH
    WARNING → MEDIUM
    INFO    → LOW
    missing → MEDIUM

Category inference (heuristic, refined later):
    ``"security"`` in ``check_id`` → SECURITY
    ``"performance"`` in ``check_id`` → PERFORMANCE
    everything else                → BUG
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

_SEVERITY_MAP: dict[str, Severity] = {
    "ERROR": Severity.HIGH,
    "WARNING": Severity.MEDIUM,
    "INFO": Severity.LOW,
}


class SemgrepAnalyzer:
    """Run `Semgrep <https://semgrep.dev>`_ and convert results to Findings.

    Args:
        config: Semgrep ``--config`` value.  Defaults to ``"auto"``
            which lets Semgrep pick rules by language.  Pass a specific
            ruleset (e.g. ``"p/security-audit"``) to narrow scope.
    """

    def __init__(self, config: str = "auto") -> None:
        self._config = config

    # ------------------------------------------------------------------
    # Public API (satisfies Analyzer protocol)
    # ------------------------------------------------------------------

    def run(self, files: dict[str, str]) -> list[Finding]:
        """Analyze *files* with Semgrep and return findings.

        Args:
            files: Mapping from repo-relative path to file content.

        Returns:
            List of :class:`Finding` objects.  Empty if Semgrep found
            nothing.

        Raises:
            AnalyzerError: If the ``semgrep`` binary is missing, exits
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

    def _invoke(self, tmpdir: Path) -> dict[str, Any]:
        """Shell out to semgrep and return the parsed JSON output.

        Args:
            tmpdir: Directory containing the files to scan.

        Returns:
            Parsed JSON dict from Semgrep's stdout.

        Raises:
            AnalyzerError: On binary-not-found, unexpected exit code, or
                malformed JSON.
        """
        cmd = [
            "semgrep",
            "--json",
            "--config",
            self._config,
            "--quiet",
            str(tmpdir),
        ]
        logger.debug("invoking semgrep", cmd=cmd)
        try:
            result = subprocess.run(  # noqa: S603
                cmd,
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError as err:
            raise AnalyzerError("semgrep binary not found on PATH") from err

        # Exit 0 = clean, 1 = findings found.  Anything else is a crash.
        if result.returncode not in (0, 1):
            raise AnalyzerError(
                f"semgrep exited with code {result.returncode}: {result.stderr[:500]}"
            )

        try:
            data: dict[str, Any] = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise AnalyzerError(f"semgrep produced malformed JSON: {exc}") from exc

        return data

    def _parse(self, data: dict[str, Any], tmpdir: Path) -> list[Finding]:
        """Convert Semgrep JSON results into Finding objects.

        Args:
            data: Parsed JSON from Semgrep.
            tmpdir: The temp directory root (stripped from paths).

        Returns:
            List of validated Findings.
        """
        findings: list[Finding] = []
        tmpdir_str = str(tmpdir).replace("\\", "/")
        if not tmpdir_str.endswith("/"):
            tmpdir_str += "/"

        for result in data.get("results", []):
            raw_path: str = result["path"].replace("\\", "/")
            if raw_path.startswith(tmpdir_str):
                rel_path = raw_path[len(tmpdir_str) :]
            else:
                rel_path = raw_path

            start_line: int = result["start"]["line"]
            end_line_raw: int = result["end"]["line"]
            end_line = end_line_raw if end_line_raw != start_line else None

            extra: dict[str, Any] = result.get("extra", {})
            check_id: str = result["check_id"]

            severity = self._map_severity(extra.get("severity"))
            category = self._infer_category(check_id)

            full_message: str = extra.get("message", "")
            title = self._make_title(full_message)
            explanation = self._make_explanation(full_message, check_id)

            suggested_fix = self._make_fix(extra.get("fix"), start_line, end_line or start_line)

            finding = Finding(
                file=rel_path,
                line=start_line,
                end_line=end_line,
                severity=severity,
                category=category,
                source=Source.SEMGREP,
                title=title,
                explanation=explanation,
                suggested_fix=suggested_fix,
                confidence=0.9,
                rule_id=check_id,
            )
            findings.append(finding)

        return findings

    # ------------------------------------------------------------------
    # Mapping helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _map_severity(raw: str | None) -> Severity:
        """Map Semgrep severity string to :class:`Severity`.

        Args:
            raw: Semgrep severity (``"ERROR"``, ``"WARNING"``, ``"INFO"``).

        Returns:
            Corresponding Severity enum value, defaulting to MEDIUM.
        """
        if raw is None:
            return Severity.MEDIUM
        return _SEVERITY_MAP.get(raw.upper(), Severity.MEDIUM)

    @staticmethod
    def _infer_category(check_id: str) -> Category:
        """Infer the review category from the Semgrep rule ID.

        Heuristic: if the rule path contains ``"security"`` →
        :attr:`Category.SECURITY`; ``"performance"`` →
        :attr:`Category.PERFORMANCE`; otherwise :attr:`Category.BUG`.

        This is an educated guess and will be refined as we see real
        rule output.

        Args:
            check_id: Semgrep ``check_id`` (e.g.
                ``"python.lang.security.audit.dangerous-subprocess-use"``).

        Returns:
            Inferred category.
        """
        lower = check_id.lower()
        if "security" in lower:
            return Category.SECURITY
        if "performance" in lower:
            return Category.PERFORMANCE
        return Category.BUG

    @staticmethod
    def _make_title(message: str) -> str:
        """Extract a title from the Semgrep message.

        Takes the first line and truncates to 120 characters.

        Args:
            message: Full Semgrep message.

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
    def _make_explanation(message: str, check_id: str) -> str:
        """Build the explanation field, padding short messages.

        If the full message is under 20 characters, appends the rule ID
        so the explanation passes schema validation (``min_length=20``).

        Args:
            message: Full Semgrep message.
            check_id: Rule identifier for padding.

        Returns:
            Explanation string guaranteed to be ≥ 20 characters.
        """
        explanation = message.strip()
        if len(explanation) < 20:
            explanation = f"{explanation} (rule: {check_id})"
        return explanation

    @staticmethod
    def _make_fix(raw_fix: str | None, start_line: int, end_line: int) -> SuggestedFix | None:
        """Build a SuggestedFix from Semgrep's ``extra.fix`` field.

        Args:
            raw_fix: The replacement text from Semgrep, or None.
            start_line: Start line of the finding.
            end_line: End line of the finding.

        Returns:
            A :class:`SuggestedFix` if a fix was provided, else None.
        """
        if raw_fix is None:
            return None
        return SuggestedFix(
            replacement=raw_fix,
            start_line=start_line,
            end_line=end_line,
        )
