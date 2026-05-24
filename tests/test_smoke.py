"""Smoke test for the project skeleton.

This file's job is to guarantee the scaffold stays importable and the
`/health` endpoint works on a fresh checkout after `uv sync`. If a future
refactor breaks module imports, CI fails here before anywhere else.
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from agent.pipeline import run_review
from agent.schemas import (
    Category,
    Finding,
    ReviewResult,
    Severity,
    Source,
    SuggestedFix,
)
from api.main import app

_PUBLIC_MODULES = [
    "agent",
    "agent.config",
    "agent.logging",
    "agent.pipeline",
    "agent.schemas",
    "agent.schemas.finding",
    "api",
    "api.main",
]


@pytest.mark.parametrize("module_name", _PUBLIC_MODULES)
def test_module_imports(module_name: str) -> None:
    """Every public stub module must import without raising."""
    importlib.import_module(module_name)


def test_schema_reexports_are_present() -> None:
    """`agent.schemas` must re-export the names the rest of the codebase imports."""
    assert Category.BUG.value == "bug"
    assert Severity.CRITICAL.value == "critical"
    assert Source.LLM.value == "llm"
    assert Finding.__name__ == "Finding"
    assert ReviewResult.__name__ == "ReviewResult"
    assert SuggestedFix.__name__ == "SuggestedFix"


def test_health_endpoint_returns_ok() -> None:
    """GET /health returns 200 and the expected payload."""
    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_pipeline_stub_raises_not_implemented() -> None:
    """The pipeline entry point exists with the locked signature but is
    explicitly a stub until Phase 2.
    """
    with pytest.raises(NotImplementedError):
        run_review(diff="", languages=[], prompt_overrides={})
