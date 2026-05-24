# `/prompts` — Versioned LLM prompts

Each category (bugs, security, performance, smell) has its own prompt file.
Filenames carry a version suffix, e.g. `bugs.v2.md`. **Never edit a prompt
in place.**

The flow for changing a prompt is in [`/CLAUDE.md`](../CLAUDE.md) under
"Prompt Changes":

1. Copy to a new versioned file.
2. Run the eval suite against it.
3. Merge only if precision does not regress.
4. Bump the active version in `agent/prompts/registry.py`.

The registry and the v1 prompts land in Phase 2.
