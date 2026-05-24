# `/scripts` — One-off utilities

Small Python scripts: backfills, dev helpers, ad-hoc maintenance jobs.
Anything here should:

- Be runnable as `uv run python -m scripts.<name>` with no extra setup.
- Use the `logger` from `agent/logging.py` rather than `print()`.
- Read config via `agent/config.py:get_settings()`.

Long-lived or recurring work belongs in `/agent`, not here.
