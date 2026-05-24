"""
evals/run.py

Eval harness for the code review pipeline.

What it does
------------
1. Loads a set of historical PRs from `evals/fixtures/`. Each fixture is a
   directory containing:
     - `diff.patch`         the unified diff that was reviewed
     - `meta.yml`           PR metadata (repo, sha, languages, etc.)
     - `expected.yml`       human-labeled ground truth: real issues that
                            should have been caught, with (file, line) and
                            category. Lines NOT in this file are assumed
                            to NOT have issues.
2. Runs the review pipeline against each fixture.
3. Scores precision and recall, broken down by category and severity.
4. Writes a JSON report to `evals/runs/<timestamp>.json` and prints a
   summary table.

How we score
------------
A produced finding F is a TRUE POSITIVE if:
  - There exists a labeled issue L in the same file,
  - within ±2 lines of F.line (to allow for off-by-one anchoring),
  - and L.category == F.category.

Otherwise F is a FALSE POSITIVE.

A labeled issue L is a FALSE NEGATIVE if no produced finding matched it.

precision = TP / (TP + FP)
recall    = TP / (TP + FN)

Why these rules
---------------
- Line tolerance of ±2 because LLMs and even static tools occasionally
  anchor to the call site vs the offending line.
- Category match is required so we don't reward a bug-category finding
  for catching a security issue (or vice versa) — they have different
  remediation paths.
- We do not score severity exactness, only its rank distance, surfaced
  in the report for tuning rather than gating.

Regression rules (enforced by CI)
---------------------------------
- Overall precision MUST NOT drop more than 2 percentage points vs the
  previous run on `main`. Precision regressions block the PR.
- Recall regressions are reported but do not block. We prefer missing
  issues to wrong ones.

Usage
-----
    uv run python -m evals.run                 # run full suite
    uv run python -m evals.run --prompt bugs.v3   # override one prompt
    uv run python -m evals.run --filter security  # only fixtures tagged 'security'
    uv run python -m evals.run --compare main     # diff against main's baseline
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml

# These imports assume the package layout described in CLAUDE.md.
# The eval harness is intentionally a thin wrapper around the real pipeline
# so we test what we ship.
from agent.pipeline import run_review
from agent.schemas.finding import Category, Finding, Severity

FIXTURES_DIR = Path(__file__).parent / "fixtures"
RUNS_DIR = Path(__file__).parent / "runs"
LINE_TOLERANCE = 2
PRECISION_REGRESSION_LIMIT = 0.02  # 2 percentage points


# ─── Data models ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LabeledIssue:
    """One human-labeled real issue in a fixture's expected.yml."""

    file: str
    line: int
    category: Category
    severity: Severity
    note: str = ""


@dataclass
class FixtureResult:
    fixture: str
    tp: list[tuple[Finding, LabeledIssue]] = field(default_factory=list)
    fp: list[Finding] = field(default_factory=list)
    fn: list[LabeledIssue] = field(default_factory=list)
    duration_seconds: float = 0.0
    llm_cost_usd: float = 0.0

    @property
    def precision(self) -> Optional[float]:
        denom = len(self.tp) + len(self.fp)
        return len(self.tp) / denom if denom else None

    @property
    def recall(self) -> Optional[float]:
        denom = len(self.tp) + len(self.fn)
        return len(self.tp) / denom if denom else None


@dataclass
class SuiteResult:
    started_at: datetime
    fixtures: list[FixtureResult] = field(default_factory=list)

    def aggregate(self) -> dict[str, float]:
        tp = sum(len(f.tp) for f in self.fixtures)
        fp = sum(len(f.fp) for f in self.fixtures)
        fn = sum(len(f.fn) for f in self.fixtures)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        return {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": precision,
            "recall": recall,
            "total_cost_usd": sum(f.llm_cost_usd for f in self.fixtures),
            "total_duration_seconds": sum(f.duration_seconds for f in self.fixtures),
        }

    def by_category(self) -> dict[str, dict[str, float]]:
        """Per-category precision/recall. Useful for spotting which prompt
        is regressing when overall numbers move."""
        cats: dict[Category, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
        for fx in self.fixtures:
            for finding, _ in fx.tp:
                cats[finding.category]["tp"] += 1
            for finding in fx.fp:
                cats[finding.category]["fp"] += 1
            for issue in fx.fn:
                cats[issue.category]["fn"] += 1

        out: dict[str, dict[str, float]] = {}
        for cat, c in cats.items():
            p_denom = c["tp"] + c["fp"]
            r_denom = c["tp"] + c["fn"]
            out[cat.value] = {
                "precision": c["tp"] / p_denom if p_denom else 0.0,
                "recall": c["tp"] / r_denom if r_denom else 0.0,
                **c,
            }
        return out


# ─── Loading fixtures ────────────────────────────────────────────────────────


def load_fixture(path: Path) -> tuple[str, list[LabeledIssue], dict]:
    """Load one fixture directory. Returns (diff_text, labeled_issues, meta)."""
    diff_text = (path / "diff.patch").read_text()
    meta = yaml.safe_load((path / "meta.yml").read_text())
    expected_raw = yaml.safe_load((path / "expected.yml").read_text()) or {}

    issues = [
        LabeledIssue(
            file=item["file"],
            line=int(item["line"]),
            category=Category(item["category"]),
            severity=Severity(item.get("severity", "medium")),
            note=item.get("note", ""),
        )
        for item in expected_raw.get("issues", [])
    ]
    return diff_text, issues, meta


def discover_fixtures(tag_filter: Optional[str]) -> list[Path]:
    fixtures = sorted(p for p in FIXTURES_DIR.iterdir() if p.is_dir())
    if not tag_filter:
        return fixtures
    kept = []
    for p in fixtures:
        meta = yaml.safe_load((p / "meta.yml").read_text())
        if tag_filter in meta.get("tags", []):
            kept.append(p)
    return kept


# ─── Matching ────────────────────────────────────────────────────────────────


def match_findings(
    findings: list[Finding], issues: list[LabeledIssue]
) -> tuple[list[tuple[Finding, LabeledIssue]], list[Finding], list[LabeledIssue]]:
    """Greedy 1-to-1 matching. Each labeled issue can absorb at most one
    finding, and each finding can match at most one issue. We iterate
    findings in (severity rank, -confidence) order so high-quality
    findings get first pick at ground truth.
    """
    tp: list[tuple[Finding, LabeledIssue]] = []
    unmatched_issues = list(issues)
    fp: list[Finding] = []

    ordered = sorted(findings, key=lambda f: (f.severity.rank, -f.confidence))
    for finding in ordered:
        match_idx = None
        for i, issue in enumerate(unmatched_issues):
            if issue.file != finding.file:
                continue
            if issue.category != finding.category:
                continue
            if abs(issue.line - finding.line) > LINE_TOLERANCE:
                continue
            match_idx = i
            break
        if match_idx is not None:
            tp.append((finding, unmatched_issues.pop(match_idx)))
        else:
            fp.append(finding)

    return tp, fp, unmatched_issues


# ─── Run loop ────────────────────────────────────────────────────────────────


def run_fixture(path: Path, prompt_overrides: dict[str, str]) -> FixtureResult:
    diff_text, issues, meta = load_fixture(path)

    start = datetime.now(timezone.utc)
    result = run_review(
        diff=diff_text,
        languages=meta.get("languages", []),
        prompt_overrides=prompt_overrides,
    )
    duration = (datetime.now(timezone.utc) - start).total_seconds()

    tp, fp, fn = match_findings(result.findings, issues)
    return FixtureResult(
        fixture=path.name,
        tp=tp,
        fp=fp,
        fn=fn,
        duration_seconds=duration,
        llm_cost_usd=getattr(result, "cost_usd", 0.0),
    )


def run_suite(tag_filter: Optional[str], prompt_overrides: dict[str, str]) -> SuiteResult:
    suite = SuiteResult(started_at=datetime.now(timezone.utc))
    for fixture_path in discover_fixtures(tag_filter):
        print(f"  running {fixture_path.name}...", flush=True)
        suite.fixtures.append(run_fixture(fixture_path, prompt_overrides))
    return suite


# ─── Reporting ───────────────────────────────────────────────────────────────


def print_report(suite: SuiteResult, baseline: Optional[dict]) -> int:
    """Print a human summary. Returns process exit code (0 ok, 1 regression)."""
    agg = suite.aggregate()
    cats = suite.by_category()

    print("\n" + "─" * 64)
    print(f"Suite results  ({len(suite.fixtures)} fixtures)")
    print("─" * 64)
    print(f"  TP: {agg['tp']:4d}   FP: {agg['fp']:4d}   FN: {agg['fn']:4d}")
    print(f"  Precision: {agg['precision']:.3f}")
    print(f"  Recall:    {agg['recall']:.3f}")
    print(f"  LLM cost:  ${agg['total_cost_usd']:.2f}")
    print(f"  Wall time: {agg['total_duration_seconds']:.1f}s")
    print()
    print("  Per category:")
    print(f"    {'category':<14}{'precision':>10}{'recall':>10}{'tp':>6}{'fp':>6}{'fn':>6}")
    for cat_name, c in sorted(cats.items()):
        print(
            f"    {cat_name:<14}{c['precision']:>10.3f}{c['recall']:>10.3f}"
            f"{int(c['tp']):>6}{int(c['fp']):>6}{int(c['fn']):>6}"
        )
    print("─" * 64)

    exit_code = 0
    if baseline is not None:
        delta_p = agg["precision"] - baseline["precision"]
        delta_r = agg["recall"] - baseline["recall"]
        print(f"\n  vs baseline:  precision {delta_p:+.3f}   recall {delta_r:+.3f}")
        if delta_p < -PRECISION_REGRESSION_LIMIT:
            print(
                f"\n  ✗ PRECISION REGRESSION: dropped {-delta_p:.3f} "
                f"(limit {PRECISION_REGRESSION_LIMIT:.2f}). Blocking."
            )
            exit_code = 1
        else:
            print("\n  ✓ No precision regression beyond limit.")
    print()
    return exit_code


def write_run(suite: SuiteResult) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = suite.started_at.strftime("%Y%m%dT%H%M%SZ")
    out = RUNS_DIR / f"{stamp}.json"
    out.write_text(
        json.dumps(
            {
                "started_at": suite.started_at.isoformat(),
                "aggregate": suite.aggregate(),
                "by_category": suite.by_category(),
                "fixtures": [
                    {
                        "fixture": f.fixture,
                        "tp": len(f.tp),
                        "fp": len(f.fp),
                        "fn": len(f.fn),
                        "precision": f.precision,
                        "recall": f.recall,
                        "duration_seconds": f.duration_seconds,
                        "llm_cost_usd": f.llm_cost_usd,
                    }
                    for f in suite.fixtures
                ],
            },
            indent=2,
            default=str,
        )
    )
    return out


def load_baseline(ref: str) -> Optional[dict]:
    """Load the most recent run from the given git ref. In CI this is
    typically 'main'. The CI job is responsible for checking out the
    baseline run file before invoking this harness; here we just read it
    from a well-known path.
    """
    baseline_path = RUNS_DIR / f"baseline-{ref}.json"
    if not baseline_path.exists():
        return None
    return json.loads(baseline_path.read_text())["aggregate"]


# ─── CLI ─────────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the code review eval suite.")
    parser.add_argument(
        "--prompt",
        action="append",
        default=[],
        metavar="CATEGORY=FILE",
        help="Override a prompt for one category, e.g. --prompt bugs=bugs.v3",
    )
    parser.add_argument(
        "--filter",
        default=None,
        help="Only run fixtures tagged with this string in meta.yml.",
    )
    parser.add_argument(
        "--compare",
        default=None,
        help="Compare against the baseline run for this git ref (e.g. 'main').",
    )
    args = parser.parse_args()

    overrides: dict[str, str] = {}
    for spec in args.prompt:
        if "=" not in spec:
            parser.error(f"--prompt expects CATEGORY=FILE, got {spec!r}")
        cat, file = spec.split("=", 1)
        overrides[cat] = file

    print(f"Running eval suite ({len(discover_fixtures(args.filter))} fixtures)...")
    suite = run_suite(args.filter, overrides)
    out = write_run(suite)
    print(f"  wrote {out}")

    baseline = load_baseline(args.compare) if args.compare else None
    return print_report(suite, baseline)


if __name__ == "__main__":
    sys.exit(main())
