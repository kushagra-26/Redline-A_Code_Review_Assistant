# `/migrations` — Alembic migrations

Alembic-managed schema migrations for the Postgres database. The
`versions/` directory is populated as migrations are generated.

## Conventions (from [`/CLAUDE.md`](../CLAUDE.md))

- Generate with `alembic revision --autogenerate -m "..."` and **always
  read the generated migration** — autogenerate misses things.
- Every table uses `TimestampedBase` from `agent/db/base.py` (added in
  Phase 2). Tables carry `id` (uuid), `created_at`, `updated_at`.
- Foreign keys are explicit. No implicit relationships.
- Destructive migrations must include a backup step in the same PR.

## Running

```bash
uv run alembic upgrade head      # apply all
uv run alembic revision --autogenerate -m "add posted_comments"
uv run alembic downgrade -1      # roll back one
```

`alembic.ini` and `env.py` land alongside the first migration in Phase 2.
