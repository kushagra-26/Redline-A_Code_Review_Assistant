"""Tests for :mod:`agent.analyzers.ruff`.

All tests mock ``subprocess.run`` so the real ``ruff`` binary is NOT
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
from agent.analyzers.ruff import RuffAnalyzer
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
        args=["ruff"],
        returncode=returncode,
        stdout=raw,
        stderr="",
    )


def _make_completed_process_from_dict(
    data: list[dict[str, Any]],
    returncode: int = 0,
) -> subprocess.CompletedProcess[str]:
    """Build a mock ``CompletedProcess`` from an in-memory list.

    Args:
        data: JSON-serialisable list of Ruff diagnostic dicts.
        returncode: Simulated exit code.

    Returns:
        A ``CompletedProcess`` with stdout set to the serialised JSON.
    """
    return subprocess.CompletedProcess(
        args=["ruff"],
        returncode=returncode,
        stdout=json.dumps(data),
        stderr="",
    )


# ── Fixtures used by tests ──────────────────────────────────────────────────


@pytest.fixture()
def analyzer() -> RuffAnalyzer:
    """Default RuffAnalyzer with no rule selection."""
    return RuffAnalyzer()


# ── Happy-path tests ────────────────────────────────────────────────────────


@patch("agent.analyzers.ruff.subprocess.run")
def test_one_finding_all_fields(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """A single Ruff result produces one valid Finding with all fields."""
    mock_run.return_value = _make_completed_process("ruff_one_finding.json")

    findings = analyzer.run({"app.py": "x = 1\nresult = 2\n"})

    assert len(findings) == 1
    f = findings[0]
    assert f.file == "app.py"
    assert f.line == 10
    assert f.end_line is None  # start.row == end.row
    assert f.severity == Severity.MEDIUM  # F prefix
    assert f.category == Category.SMELL
    assert f.source == Source.RUFF
    assert f.confidence == 0.95
    assert f.rule_id == "F841"
    assert "result" in f.title
    assert len(f.title) <= 120
    assert len(f.explanation) >= 20
    assert "rule: F841" in f.explanation
    assert f.suggested_fix is not None
    assert isinstance(f.suggested_fix, SuggestedFix)


@patch("agent.analyzers.ruff.subprocess.run")
def test_multiple_files_multiple_findings(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """Multiple findings across two files are all returned with correct relative paths."""
    mock_run.return_value = _make_completed_process("ruff_multiple_findings.json")

    files = {
        "src/app.py": "# code\n",
        "utils/helpers.py": "import os\n",
    }
    findings = analyzer.run(files)

    assert len(findings) == 3
    paths = {f.file for f in findings}
    assert "src/app.py" in paths
    assert "utils/helpers.py" in paths


@patch("agent.analyzers.ruff.subprocess.run")
def test_empty_results(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """No findings from Ruff returns an empty list."""
    mock_run.return_value = _make_completed_process("ruff_empty.json")

    findings = analyzer.run({"clean.py": "x = 1\n"})
    assert findings == []


# ── Error handling ──────────────────────────────────────────────────────────


@patch("agent.analyzers.ruff.subprocess.run")
def test_binary_not_found_raises_analyzer_error(
    mock_run: MagicMock, analyzer: RuffAnalyzer
) -> None:
    """Missing ruff binary raises AnalyzerError, never silently returns []."""
    mock_run.side_effect = FileNotFoundError("ruff not found")

    with pytest.raises(AnalyzerError, match="ruff binary not found on PATH"):
        analyzer.run({"app.py": "x = 1\n"})


@patch("agent.analyzers.ruff.subprocess.run")
def test_malformed_json_raises_analyzer_error(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """Malformed JSON from ruff raises AnalyzerError."""
    mock_run.return_value = _make_completed_process("ruff_malformed.json")

    with pytest.raises(AnalyzerError, match="malformed JSON"):
        analyzer.run({"app.py": "x = 1\n"})


@patch("agent.analyzers.ruff.subprocess.run")
def test_exit_code_1_with_valid_json_returns_findings(
    mock_run: MagicMock, analyzer: RuffAnalyzer
) -> None:
    """Exit code 1 (issues found) is NOT an error — findings are returned."""
    mock_run.return_value = _make_completed_process("ruff_one_finding.json", returncode=1)

    findings = analyzer.run({"app.py": "x = 1\n"})
    assert len(findings) == 1


@patch("agent.analyzers.ruff.subprocess.run")
def test_unexpected_exit_code_raises_analyzer_error(
    mock_run: MagicMock, analyzer: RuffAnalyzer
) -> None:
    """Exit code >= 2 is a crash and must raise AnalyzerError."""
    mock_run.return_value = subprocess.CompletedProcess(
        args=["ruff"],
        returncode=2,
        stdout="",
        stderr="internal error",
    )

    with pytest.raises(AnalyzerError, match="exited with code 2"):
        analyzer.run({"app.py": "x = 1\n"})


# ── Severity mapping ───────────────────────────────────────────────────────


@patch("agent.analyzers.ruff.subprocess.run")
def test_severity_s_prefix_is_high(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """S-prefixed rules (bandit/security) map to HIGH severity."""
    mock_run.return_value = _make_completed_process("ruff_security_finding.json")

    findings = analyzer.run({"config.py": "#\n"})
    assert findings[0].severity == Severity.HIGH


@patch("agent.analyzers.ruff.subprocess.run")
def test_severity_e_prefix_is_medium(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """E-prefixed rules (pycodestyle) map to MEDIUM severity."""
    mock_run.return_value = _make_completed_process("ruff_multiple_findings.json")

    findings = analyzer.run({"src/app.py": "#\n", "utils/helpers.py": "#\n"})
    e_findings = [f for f in findings if f.rule_id and f.rule_id.startswith("E")]
    assert len(e_findings) >= 1
    for f in e_findings:
        assert f.severity == Severity.MEDIUM


@patch("agent.analyzers.ruff.subprocess.run")
def test_severity_f_prefix_is_medium(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """F-prefixed rules (pyflakes) map to MEDIUM severity."""
    mock_run.return_value = _make_completed_process("ruff_one_finding.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert findings[0].rule_id == "F841"
    assert findings[0].severity == Severity.MEDIUM


@patch("agent.analyzers.ruff.subprocess.run")
def test_severity_other_prefix_is_low(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """Other rule prefixes (e.g. I for isort) map to LOW severity."""
    mock_run.return_value = _make_completed_process("ruff_multiline.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert findings[0].rule_id == "I001"
    assert findings[0].severity == Severity.LOW


# ── Category inference ──────────────────────────────────────────────────────


@patch("agent.analyzers.ruff.subprocess.run")
def test_category_security_for_s_prefix(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """S-prefixed rules infer Category.SECURITY."""
    mock_run.return_value = _make_completed_process("ruff_security_finding.json")

    findings = analyzer.run({"config.py": "#\n"})
    assert findings[0].category == Category.SECURITY


@patch("agent.analyzers.ruff.subprocess.run")
def test_category_smell_for_non_security(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """Non-S-prefixed rules infer Category.SMELL."""
    mock_run.return_value = _make_completed_process("ruff_one_finding.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert findings[0].category == Category.SMELL


# ── Suggested fix ───────────────────────────────────────────────────────────


@patch("agent.analyzers.ruff.subprocess.run")
def test_suggested_fix_populated_from_edits(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """When fix.edits is present, suggested_fix is a SuggestedFix."""
    mock_run.return_value = _make_completed_process("ruff_one_finding.json")

    findings = analyzer.run({"app.py": "#\n"})
    fix = findings[0].suggested_fix
    assert fix is not None
    assert isinstance(fix, SuggestedFix)
    assert fix.replacement == ""  # The first edit removes the line
    assert fix.start_line == 10
    assert fix.end_line == 10


@patch("agent.analyzers.ruff.subprocess.run")
def test_no_fix_means_none(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """When fix is null, suggested_fix is None."""
    mock_run.return_value = _make_completed_process("ruff_security_finding.json")

    findings = analyzer.run({"config.py": "#\n"})
    assert findings[0].suggested_fix is None


# ── Edge cases ──────────────────────────────────────────────────────────────


@patch("agent.analyzers.ruff.subprocess.run")
def test_multiline_end_line_populated(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """When start row != end row, end_line is set."""
    mock_run.return_value = _make_completed_process("ruff_multiline.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert findings[0].line == 1
    assert findings[0].end_line == 4


@patch("agent.analyzers.ruff.subprocess.run")
def test_pydantic_validation_passes(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """Every returned Finding passes Pydantic validation when round-tripped."""
    mock_run.return_value = _make_completed_process("ruff_multiple_findings.json")

    findings = analyzer.run({"src/app.py": "#\n", "utils/helpers.py": "#\n"})
    assert len(findings) > 0
    for f in findings:
        # Round-trip through model_dump / model_validate
        validated = Finding.model_validate(f.model_dump())
        assert validated.file == f.file
        assert validated.line == f.line
        assert validated.severity == f.severity


@patch("agent.analyzers.ruff.subprocess.run")
def test_select_option_passed_to_subprocess(mock_run: MagicMock) -> None:
    """Custom select values are forwarded to the ruff CLI command."""
    mock_run.return_value = _make_completed_process("ruff_empty.json")

    analyzer = RuffAnalyzer(select=["E", "F"])
    analyzer.run({"app.py": "#\n"})

    call_args = mock_run.call_args
    cmd: list[str] = call_args[0][0] if call_args[0] else call_args[1].get("args", [])
    assert "--select" in cmd
    select_idx = cmd.index("--select")
    assert cmd[select_idx + 1] == "E,F"


@patch("agent.analyzers.ruff.subprocess.run")
def test_no_select_omits_flag(mock_run: MagicMock) -> None:
    """When select is None, --select is NOT in the command."""
    mock_run.return_value = _make_completed_process("ruff_empty.json")

    analyzer = RuffAnalyzer()
    analyzer.run({"app.py": "#\n"})

    call_args = mock_run.call_args
    cmd: list[str] = call_args[0][0] if call_args[0] else call_args[1].get("args", [])
    assert "--select" not in cmd


@patch("agent.analyzers.ruff.subprocess.run")
def test_explanation_always_has_rule_code(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """The explanation always contains the rule code for context."""
    mock_run.return_value = _make_completed_process("ruff_one_finding.json")

    findings = analyzer.run({"app.py": "#\n"})
    assert "rule: F841" in findings[0].explanation


@patch("agent.analyzers.ruff.subprocess.run")
def test_confidence_is_0_95(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """Ruff findings always have confidence=0.95."""
    mock_run.return_value = _make_completed_process("ruff_multiple_findings.json")

    findings = analyzer.run({"src/app.py": "#\n", "utils/helpers.py": "#\n"})
    for f in findings:
        assert f.confidence == 0.95


@patch("agent.analyzers.ruff.subprocess.run")
def test_source_is_ruff(mock_run: MagicMock, analyzer: RuffAnalyzer) -> None:
    """All findings have source == Source.RUFF."""
    mock_run.return_value = _make_completed_process("ruff_multiple_findings.json")

    findings = analyzer.run({"src/app.py": "#\n", "utils/helpers.py": "#\n"})
    for f in findings:
        assert f.source == Source.RUFF
