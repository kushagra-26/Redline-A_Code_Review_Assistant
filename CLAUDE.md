# CLAUDE.md

This file gives Claude Code (and other AI assistants) the context needed to work effectively in this repository. Read it before making changes.

---

## Project: AI-Powered Code Review Assistant

An AI agent that integrates with GitHub and GitLab, reviews pull requests in real time, and posts actionable line-level comments covering bugs, security vulnerabilities, code smells, and performance issues.

**Status:** Active development. v1 scope is locked — do not expand it without explicit approval.

---

## Architecture at a Glance

```
GitHub/GitLab webhook
        │
        ▼
  /api  (FastAPI)  ──── verifies HMAC, enqueues job ──► Redis queue
                                                              │
                                                              ▼
                                                        /agent (worker)
                                                              │
                              ┌───────────────────────────────┼───────────────────────────────┐
                              ▼                               ▼                               ▼
                       Static analyzers              LLM review pipeline             VCS client
                   (Semgrep, Ruff, ESLint,           (Claude via Anthropic API)      (posts review)
                    gitleaks, tree-sitter)
                              │                               │
                              └──────────► Findings aggregator ◄─────────┘
                                                    │
                                                    ▼
                                          Dedup + rank + threshold
                                                    │
                                                    ▼
                                            Post single review
                                            (line-level comments)
```

State lives in Postgres. Queue is Redis. LLM is Claude (Anthropic API). Worker is a separate process from the API.

---

## Repo Layout

```
/agent          # Review worker: diff parsing, static analysis, LLM pipeline, ranking
/api            # FastAPI webhook receiver and dashboard endpoints
/github-app     # GitHub App config, installation handling, GitHub API client
/gitlab         # GitLab equivalent (Phase 5 — stub only for now)
/web            # Dashboard UI (Next.js)
/prompts        # Versioned LLM prompts. NEVER edit without a corresponding eval run.
/evals          # Test PRs + scoring harness. Run before any prompt or pipeline change.
/migrations     # Alembic migrations for Postgres
/scripts        # One-off utilities (backfills, local dev, etc.)
```

---

## Stack & Tooling

- **Language:** Python 3.12 (backend), TypeScript (web)
- **Backend framework:** FastAPI
- **DB:** PostgreSQL 16 via SQLAlchemy 2.x + Alembic
- **Queue:** Redis + RQ (not Celery — keep it simple)
- **LLM:** Claude via the Anthropic Python SDK
- **Static analysis:** Semgrep, Ruff, ESLint, gitleaks, tree-sitter
- **Lint/format:** Ruff (Python), Biome (TS). Both run in pre-commit and CI.
- **Tests:** pytest with `pytest-asyncio`; coverage via `coverage.py`
- **Package manager:** `uv` for Python, `pnpm` for the web app

---

## What Claude Should Do Differently Here

This is a code-review tool. We hold ourselves to the standard we sell. A few things matter more than usual:

1. **No new dependencies without justification.** If a stdlib or existing dep solves it, use that. Note added deps in the PR description.
2. **Type everything.** `mypy --strict` runs in CI. No `Any` without a comment explaining why.
3. **Every public function has a docstring** describing inputs, outputs, and side effects.
4. **Tests come with the change**, not in a follow-up. Coverage threshold is 80%; CI blocks below that.
5. **No `print()` in committed code.** Use the `structlog` logger configured in `agent/logging.py`.
6. **Secrets never live in code.** Read from env vars via `agent/config.py`. The repo is scanned by our own product on every PR.

---

## The LLM Pipeline: Rules That Matter

The review quality is the product. These rules are not negotiable without an eval run showing improvement.

- **Diffs only, never whole files.** Send the changed hunk plus ~20 lines of surrounding context. Whole files inflate cost, latency, and hallucination rate.
- **Run static analyzers first.** Their findings go into the LLM prompt as structured context. The LLM's job is to add judgment, not to redo work the linters already did.
- **One concern per prompt.** Separate prompts for bugs, security, performance, and smells. Quality drops sharply when you ask one prompt to do everything.
- **Strict JSON output.** Use the schema in `agent/schemas/finding.py`. Validate every response. Drop anything that fails schema validation — do not try to "fix" malformed output.
- **Validate line numbers.** LLMs hallucinate them. Every `(file, line)` in a finding must map to a line that actually exists in the diff. If it doesn't, drop the finding.
- **Confidence threshold.** Default cutoff is `confidence >= 0.7`. Tunable per repo via `.codereview.yml`.
- **Cap comments per PR.** Hard limit of 15 in v1. Rank by severity, then confidence. Noise kills adoption.

---

## Prompt Changes

Prompts in `/prompts` are versioned. To change one:

1. Copy the existing prompt to a new versioned file (`bugs.v3.md`).
2. Run `python -m evals.run --prompt bugs.v3` against the eval set.
3. Compare precision and recall to the current production prompt.
4. Only merge if precision does not drop. Recall improvements alone are not enough — false positives are the dominant failure mode.
5. Update `agent/prompts/registry.py` to point to the new version.

Never edit a prompt in place. We need to be able to roll back.

---

## Webhooks & GitHub API

- Verify the HMAC signature on every webhook. Reject with 401 if it fails. The check lives in `api/security.py` — use it, don't reimplement.
- Respond to webhooks within 10 seconds. Always enqueue and return immediately.
- Skip PRs that are: drafts, authored by bots (Dependabot, Renovate, our own bot), or labeled `skip-review`.
- Post a single review with multiple line comments, not multiple individual comments. The latter spams notifications.
- Track every comment we post in the `posted_comments` table so we can resolve stale ones on PR updates.

---

## Database Conventions

- Migrations are Alembic. Generate with `alembic revision --autogenerate -m "..."` but **always read the generated migration** — autogenerate misses things.
- All tables have `id` (uuid), `created_at`, `updated_at`. Use the `TimestampedBase` in `agent/db/base.py`.
- Foreign keys are explicit. No implicit relationships.
- No destructive migrations on main without a backup step in the same PR.

---

## Running Things Locally

```bash
# First time
uv sync
pnpm install --dir web
docker compose up -d postgres redis
uv run alembic upgrade head

# Day-to-day
uv run uvicorn api.main:app --reload      # API
uv run rq worker reviews                  # Worker
pnpm --dir web dev                        # Dashboard

# Tests
uv run pytest
uv run pytest --cov                       # With coverage
uv run python -m evals.run                # Eval suite against real PRs
```

`.env.example` lists every required env var. Copy it to `.env` and fill in your own keys.

---

## Definition of Done

A change is done when:

- Code is typed, formatted, and passes `ruff check` and `mypy --strict`.
- Tests are written and `pytest --cov` stays above 80%.
- If the change touches the review pipeline or a prompt, the eval suite ran and precision did not regress.
- The PR description explains *what* changed and *why* — not just what.
- Our own bot has reviewed the PR (dogfooding is mandatory).

---

## Things to Avoid

- Do **not** review entire files. Diffs only.
- Do **not** post more than 15 comments per PR in v1.
- Do **not** add a comment unless static analysis or the LLM produced a finding with `confidence >= threshold`.
- Do **not** post nitpicks (severity `nit`) by default — they're opt-in via repo config.
- Do **not** call the LLM from inside the webhook handler. Always go through the queue.
- Do **not** log full prompts or PR contents at INFO level — they may contain customer code. Use DEBUG.
- Do **not** introduce a second LLM provider abstraction "just in case." Wait until we actually need one.

---

## Open Questions / TODOs

These are tracked in GitHub Issues but worth noting here:

- Multi-file reasoning: current pipeline reviews files independently. Cross-file bugs are missed. (Issue #42)
- Cost tracking per customer: rough numbers exist; we need per-PR cost attribution. (Issue #58)
- GitLab parity: webhook handler is stubbed, API client is not. (Issue #61)

---

If something here is wrong or out of date, fix it in the same PR as the code change. Stale docs are worse than no docs.
