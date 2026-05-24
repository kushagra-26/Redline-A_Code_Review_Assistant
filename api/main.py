"""FastAPI application entry point.

In Phase 1 this module exposes only the `/health` endpoint used by the
deployment platform's liveness probe and by the smoke test. Webhook routes
and dashboard endpoints land in later phases.
"""

from __future__ import annotations

from fastapi import FastAPI

from agent.logging import logger

app = FastAPI(title="AI Code Review Assistant", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe.

    Must remain dependency-free — no DB, no Redis, no outbound calls.
    The platform pings this several times a minute; coupling it to
    downstream health would cause cascading restarts during incidents.
    """
    logger.debug("health_check")
    return {"status": "ok"}
