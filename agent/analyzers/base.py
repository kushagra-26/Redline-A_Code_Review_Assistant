"""Base protocol and utilities for static-analysis tool wrappers.

Every analyzer in ``agent/analyzers/`` implements the :class:`Analyzer`
protocol.  The protocol has a single method — ``run`` — that accepts
source files as an in-memory dict and returns :class:`Finding` objects
conforming to ``agent/schemas/finding.py``.

Shared helpers live here so individual runners (Semgrep, Ruff, …) stay
focused on parsing tool output.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Protocol

from agent.schemas import Finding


class AnalyzerError(Exception):
    """Raised when an underlying analysis tool fails unexpectedly.

    This covers hard crashes only — the binary being absent, the tool
    emitting unparseable output, or an exit code that indicates an
    internal error (as opposed to "issues found").

    Callers should treat this as a fatal signal for the current analyzer
    run, **not** as a reason to skip analysis silently.
    """


class Analyzer(Protocol):
    """Structural typing protocol every analyzer must satisfy.

    Implementing classes need only provide a ``run`` method with the
    correct signature; they do **not** need to inherit from this class.
    """

    def run(self, files: dict[str, str]) -> list[Finding]:
        """Analyze *files* and return all findings produced.

        Args:
            files: Mapping from repo-relative path (e.g. ``"src/app.py"``)
                to the file's full text content.

        Returns:
            A list of :class:`Finding` objects.  An empty list is valid
            and means the analyzer found nothing noteworthy.

        Raises:
            AnalyzerError: If the underlying tool is missing or
                produces output that cannot be parsed.
        """
        ...  # pragma: no cover


def write_temp_files(files: dict[str, str]) -> Path:
    """Materialise an in-memory file dict to a temporary directory.

    Many static-analysis tools (Semgrep, Ruff, ESLint, …) require real
    files on disk.  This helper writes each entry in *files* into a
    fresh ``tempfile.mkdtemp()`` directory, preserving the relative
    directory structure.

    Args:
        files: Mapping from repo-relative path to file content.
            Nested paths (e.g. ``"src/utils/foo.py"``) are supported —
            intermediate directories are created automatically.

    Returns:
        A :class:`~pathlib.Path` pointing to the temporary directory
        root.  **The caller is responsible for cleaning it up** (e.g.
        via :func:`shutil.rmtree`).

    Example::

        tmp = write_temp_files({"app.py": "import os\\n"})
        try:
            run_tool(tmp)
        finally:
            shutil.rmtree(tmp)
    """
    tmpdir = Path(tempfile.mkdtemp(prefix="codereview_"))
    for relpath, content in files.items():
        dest = tmpdir / relpath
        os.makedirs(dest.parent, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
    return tmpdir
