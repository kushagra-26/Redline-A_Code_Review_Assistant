"""Tests for :mod:`agent.analyzers.semgrep`.

All tests mock ``subprocess.run`` so the real ``semgrep`` binary is NOT
required.  Canned JSON fixtures live in ``tests/analyzers/fixtures/``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from agent.analyzers.base import AnalyzerError
from agent.analyzers.semgrep import SemgrepAnalyzer
from agent.schemas import Category, Finding, Severity, Source, SuggestedFix

FIXTURES = Path(__file__).parent / "fixtures"


def _make_completed_process(
    fixture_name: str,
    returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    """Build a mock ``CompletedProcess`` from a fixture file.

    Args:
        fixture_name: Name of the JSON file in the fixtures directory.
        returncode: Simulated exit code.

    Returns:
        A ``CompletedProcess`` with stdout set to the fixture content.
    """
    raw = (FIXTURES / fixture_name).read_text(encoding="utf-8")
    return subprocess.CompletedProcess(
        args=["semgrep"],
        returncode=returncode,
        stdout=raw,
        stderr="",
    )


def _make_completed_process_from_dict(
    data: dict[str, Any],
    returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    """Build a mock ``CompletedProcess`` from an in-memory dict.

    Args:
        data: JSON-serialisable dict.
        returncode: Simulated exit code.

    Returns:
        A ``CompletedProcess`` with stdout set to the serialised JSON.
    """
    return subprocess.CompletedProcess(
        args=["semgrep"],
        returncode=returncode,
        stdout=json.dumps(data),
        stderr="",
    )


# ── Fixtures used by tests ──────────────────────────────────────────────────


@pytest.fixture()
def analyzer() -> SemgrepAnalyzer:
    """Default SemgrepAnalyzer with auto config."""
    return SemgrepAnalyzer()


# ── Happy-path tests ────────────────────────────────────────────────────────


@patch("agent.analyzers.semgrep.subprocess.run")
def test_one_finding_all_fields(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """A single Semgrep result produces one valid Finding with all fields."""
    mock_run.return_value = _make_completed_process("semgrep_one_finding.json")

    findings = analyzer.run({"app.py": "import subprocess\n"})

    assert len(findings) == 1
    f = findings[0]
    assert f.file == "app.py"
    assert f.line == 15
    assert f.end_line is None  # start.line == end.line
    assert f.severity == Severity.HIGH
    assert f.category == Category.SECURITY
    assert f.source == Source.SEMGREP
    assert f.confidence == 0.9
    assert f.rule_id == "python.lang.security.audit.dangerous-subprocess-use"
    assert f.title.startswith("Detected subprocess call")
    assert len(f.title) <= 120
    assert len(f.explanation) >= 20
    assert f.suggested_fix is not None
    assert f.suggested_fix.replacement == "subprocess.run(['ls', '-la'], check=True)"


@patch("agent.analyzers.semgrep.subprocess.run")
def test_multiple_files_multiple_findings(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """Multiple findings across two files are all returned with correct relative paths."""
    mock_run.return_value = _make_completed_process("semgrep_multiple_findings.json")

    files = {
        "src/app.py": "# code\n",
        "utils/helpers.py": "# helpers\n",
    }
    findings = analyzer.run(files)

    assert len(findings) == 3
    paths = {f.file for f in findings}
    assert "src/app.py" in paths
    assert "utils/helpers.py" in paths


@patch("agent.analyzers.semgrep.subprocess.run")
def test_empty_results(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """No findings from Semgrep returns an empty list."""
    mock_run.return_value = _make_completed_process("semgrep_empty.json")

    findings = analyzer.run({"clean.py": "x = 1\n"})
    assert findings == []


# ── Error handling ──────────────────────────────────────────────────────────


@patch("agent.analyzers.semgrep.subprocess.run")
def test_binary_not_found_raises_analyzer_error(
    mock_run: MagicMock, analyzer: SemgrepAnalyzer
) -> None:
    """Missing semgrep binary raises AnalyzerError, never silently returns []."""
    mock_run.side_effect = FileNotFoundError("semgrep not found")

    with pytest.raises(AnalyzerError, match="semgrep binary not found on PATH"):
        analyzer.run({"app.py": "x = 1\n"})


@patch("agent.analyzers.semgrep.subprocess.run")
def test_malformed_json_raises_analyzer_error(
    mock_run: MagicMock, analyzer: SemgrepAnalyzer
) -> None:
    """Malformed JSON from semgrep raises AnalyzerError."""
    mock_run.return_value = _make_completed_process("semgrep_malformed.json")

    with pytest.raises(AnalyzerError, match="malformed JSON"):
        analyzer.run({"app.py": "x = 1\n"})


@patch("agent.analyzers.semgrep.subprocess.run")
def test_exit_code_1_with_valid_json_returns_findings(
    mock_run: MagicMock, analyzer: SemgrepAnalyzer
) -> None:
    """Exit code 1 (issues found) is NOT an error — findings are returned."""
    mock_run.return_value = _make_completed_process("semgrep_one_finding.json", returncode=1)

    findings = analyzer.run({"app.py": "import subprocess\n"})
    assert len(findings) == 1


@patch("agent.analyzers.semgrep.subprocess.run")
def test_unexpected_exit_code_raises_analyzer_error(
    mock_run: MagicMock, analyzer: SemgrepAnalyzer
) -> None:
    """Exit code >= 2 is a crash and must raise AnalyzerError."""
    mock_run.return_value = subprocess.CompletedProcess(
        args=["semgrep"],
        returncode=2,
        stdout="",
        stderr="internal error",
    )

    with pytest.raises(AnalyzerError, match="exited with code 2"):
        analyzer.run({"app.py": "x = 1\n"})


# ── Severity mapping ───────────────────────────────────────────────────────


@patch("agent.analyzers.semgrep.subprocess.run")
def test_severity_mapping(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """Verify ERROR → HIGH, WARNING → MEDIUM, INFO → LOW."""
    mock_run.return_value = _make_completed_process("semgrep_multiple_findings.json")

    findings = analyzer.run({"src/app.py": "#\n", "utils/helpers.py": "#\n"})

    severity_by_rule: dict[str, Severity] = {f.rule_id: f.severity for f in findings if f.rule_id}
    assert severity_by_rule["python.lang.security.audit.dangerous-subprocess-use"] == Severity.HIGH
    assert severity_by_rule["python.lang.correctness.useless-comparison"] == Severity.MEDIUM
    assert severity_by_rule["python.lang.best-practice.open-never-closed"] == Severity.LOW


@patch("agent.analyzers.semgrep.subprocess.run")
def test_missing_severity_defaults_to_medium(
    mock_run: MagicMock, analyzer: SemgrepAnalyzer
) -> None:
    """When extra.severity is absent, default to MEDIUM."""
    data: dict[str, Any] = {
        "results": [
            {
                "check_id": "some.rule",
                "path": "foo.py",
                "start": {"line": 1, "col": 1, "offset": 0},
                "end": {"line": 1, "col": 10, "offset": 10},
                "extra": {
                    "message": "Something looks wrong here, please investigate this pattern.",
                },
            }
        ],
        "errors": [],
    }
    mock_run.return_value = _make_completed_process_from_dict(data)

    findings = analyzer.run({"foo.py": "x = 1\n"})
    assert findings[0].severity == Severity.MEDIUM


# ── Category inference ──────────────────────────────────────────────────────


@patch("agent.analyzers.semgrep.subprocess.run")
def test_category_security_inference(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """Rule ID containing 'security' infers Category.SECURITY."""
    mock_run.return_value = _make_completed_process("semgrep_one_finding.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert findings[0].category == Category.SECURITY


@patch("agent.analyzers.semgrep.subprocess.run")
def test_category_performance_inference(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """Rule ID containing 'performance' infers Category.PERFORMANCE."""
    mock_run.return_value = _make_completed_process("semgrep_performance.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert findings[0].category == Category.PERFORMANCE


@patch("agent.analyzers.semgrep.subprocess.run")
def test_category_bug_fallback(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """Rule ID without 'security' or 'performance' falls back to BUG."""
    data: dict[str, Any] = {
        "results": [
            {
                "check_id": "python.lang.correctness.useless-comparison",
                "path": "foo.py",
                "start": {"line": 1, "col": 1, "offset": 0},
                "end": {"line": 1, "col": 10, "offset": 10},
                "extra": {
                    "message": "This comparison is always True and is likely a bug.",
                    "severity": "WARNING",
                },
            }
        ],
        "errors": [],
    }
    mock_run.return_value = _make_completed_process_from_dict(data)

    findings = analyzer.run({"foo.py": "#\n"})
    assert findings[0].category == Category.BUG


# ── Suggested fix ───────────────────────────────────────────────────────────


@patch("agent.analyzers.semgrep.subprocess.run")
def test_suggested_fix_populated(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """When extra.fix is present, suggested_fix is a SuggestedFix."""
    mock_run.return_value = _make_completed_process("semgrep_one_finding.json")

    findings = analyzer.run({"app.py": "#\n"})
    fix = findings[0].suggested_fix
    assert fix is not None
    assert isinstance(fix, SuggestedFix)
    assert fix.start_line == 15
    assert fix.end_line == 15


@patch("agent.analyzers.semgrep.subprocess.run")
def test_no_fix_means_none(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """When extra.fix is absent, suggested_fix is None."""
    mock_run.return_value = _make_completed_process("semgrep_performance.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert findings[0].suggested_fix is None


# ── Edge cases ──────────────────────────────────────────────────────────────


@patch("agent.analyzers.semgrep.subprocess.run")
def test_short_message_padded(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """Messages under 20 chars are padded with the rule ID in explanation."""
    mock_run.return_value = _make_completed_process("semgrep_short_message.json")

    findings = analyzer.run({"app.py": "#\n"})
    f = findings[0]
    assert len(f.explanation) >= 20
    assert "rule:" in f.explanation


@patch("agent.analyzers.semgrep.subprocess.run")
def test_multiline_end_line_populated(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """When start.line != end.line, end_line is set."""
    mock_run.return_value = _make_completed_process("semgrep_multiple_findings.json")

    findings = analyzer.run({"src/app.py": "#\n", "utils/helpers.py": "#\n"})
    # The second finding (useless-comparison) spans lines 30-32
    multiline = [f for f in findings if f.rule_id == "python.lang.correctness.useless-comparison"]
    assert len(multiline) == 1
    assert multiline[0].end_line == 32
    assert multiline[0].line == 30


@patch("agent.analyzers.semgrep.subprocess.run")
def test_pydantic_validation_passes(mock_run: MagicMock, analyzer: SemgrepAnalyzer) -> None:
    """Every returned Finding passes Pydantic validation when round-tripped."""
    mock_run.return_value = _make_completed_process("semgrep_one_finding.json")

    findings = analyzer.run({"app.py": "#\n"})
    for f in findings:
        # Round-trip through model_dump / model_validate
        validated = Finding.model_validate(f.model_dump())
        assert validated.file == f.file
        assert validated.line == f.line


@patch("agent.analyzers.semgrep.subprocess.run")
def test_custom_config_passed_to_subprocess(mock_run: MagicMock) -> None:
    """Custom config value is forwarded to the semgrep CLI command."""
    mock_run.return_value = _make_completed_process("semgrep_empty.json")

    analyzer = SemgrepAnalyzer(config="p/security-audit")
    analyzer.run({"app.py": "#\n"})

    call_args = mock_run.call_args
    cmd = call_args[0][0] if call_args[0] else call_args[1].get("args", [])
    assert "p/security-audit" in cmd
