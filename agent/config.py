"""Application settings, loaded from environment variables.

All env access in the codebase goes through `get_settings()`. Do not read
`os.environ` directly — it defeats validation and makes secrets harder to
audit.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized configuration object.

    Reads from `.env` (if present) and the process environment. Unknown
    keys are ignored so a richer system env does not break startup.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ─── Anthropic ───────────────────────────────────────────────────────────
    anthropic_api_key: str = Field(
        ...,
        description="API key for the Anthropic Claude API.",
    )

    # ─── Datastores ──────────────────────────────────────────────────────────
    postgres_url: str = Field(
        ...,
        description="SQLAlchemy URL for the primary Postgres database.",
    )
    redis_url: str = Field(
        ...,
        description="Redis URL backing the RQ work queue.",
    )

    # ─── GitHub App ──────────────────────────────────────────────────────────
    github_app_id: str = Field(
        ...,
        description="Numeric ID of the installed GitHub App.",
    )
    github_app_private_key_path: str = Field(
        ...,
        description="Filesystem path to the GitHub App's PEM private key.",
    )
    github_webhook_secret: str = Field(
        ...,
        description="Shared secret used to verify webhook HMAC signatures.",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide `Settings` singleton, lazily constructed.

    Cached so import-time wiring does not pay the env-parsing cost more than
    once. Tests that need a fresh instance should call `get_settings.cache_clear()`.
    """
    return Settings()
