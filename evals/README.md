# `/evals` — Test PRs and scoring harness

The eval suite is how we keep prompt and pipeline changes honest. See the
docstring at the top of [`run.py`](./run.py) for the scoring rules and the
precision-regression gate.

## Layout

- `run.py` — harness CLI.
- `fixtures/` — one directory per labeled PR. Each contains
  `diff.patch`, `meta.yml`, and `expected.yml`.
- `runs/` — JSON output from harness runs. Local runs are gitignored; CI
  publishes baselines under `runs/baseline-<ref>.json`.

## Running

```bash
uv run python -m evals.run                      # full suite
uv run python -m evals.run --filter security    # one tag
uv run python -m evals.run --prompt bugs=bugs.v3  # A/B a prompt
uv run python -m evals.run --compare main       # gate vs main's baseline
```

## Adding a fixture

1. Create `fixtures/<descriptive-slug>/`.
2. Drop the unified diff in `diff.patch` and PR metadata in `meta.yml`.
3. Write `expected.yml` listing every real issue with its file, line,
   category, and severity. Anything you do not list is treated as
   "no issue here" — be exhaustive.
