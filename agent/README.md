# `/agent` — Review worker

The brain. Everything that turns a diff into findings lives here:

- `pipeline.py` — top-level `run_review()`. Stub today; Phase 2.
- `config.py` — `Settings` loaded from env vars. All env access goes through this.
- `logging.py` — `structlog` configuration. Import `logger` from here, never use `print()`.
- `schemas/` — Pydantic models that every finding and review result must conform to.

Worker side rules live in [`/CLAUDE.md`](../CLAUDE.md), in particular the
"LLM Pipeline: Rules That Matter" section. Read it before changing anything
in this directory.
