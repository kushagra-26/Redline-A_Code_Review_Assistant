# AI-Powered Code Review Assistant

An AI agent that integrates with GitHub and GitLab, reviews pull requests in
real time, and posts actionable line-level comments covering bugs, security
vulnerabilities, code smells, and performance issues. The agent combines
deterministic static analysis (Semgrep, Ruff, ESLint, gitleaks, tree-sitter)
with the Claude API, dedupes overlapping findings, ranks by severity and
confidence, and posts a single review per PR — never more than 15 comments.

> **Project status:** Phase 1 — scaffolding. The skeleton compiles, CI is
> green, and no review logic is implemented yet. The core review engine
> lands in Phase 2.

Read [`CLAUDE.md`](./CLAUDE.md) before contributing. It defines the
architecture, the non-negotiable pipeline rules, and the definition of done.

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

`.env.example` lists every required env var. Copy it to `.env` and fill in
your own keys.

---

## Repository layout

| Path             | Purpose                                                                 |
|------------------|-------------------------------------------------------------------------|
| [`/agent`](./agent/)             | Review worker: pipeline, schemas, config, logging.       |
| [`/api`](./api/)                 | FastAPI webhook receiver and dashboard endpoints.        |
| [`/github-app`](./github-app/)   | GitHub App configuration and API client (Phase 3).       |
| [`/web`](./web/)                 | Next.js dashboard (Phase 4).                             |
| [`/prompts`](./prompts/)         | Versioned LLM prompts. Do not edit in place.             |
| [`/evals`](./evals/)             | Fixtures + scoring harness for prompt/pipeline changes.  |
| [`/migrations`](./migrations/)   | Alembic migrations for the Postgres schema.              |
| [`/scripts`](./scripts/)         | One-off utilities (backfills, dev helpers).              |
| [`/tests`](./tests/)             | pytest suite. The smoke test guards the skeleton.        |
