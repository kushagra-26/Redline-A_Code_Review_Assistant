"""Process-wide structlog configuration.

Every backend process (API, worker, scripts) imports `logger` from here so
that JSON output, timestamps, and context binding behave identically across
the system.

Per CLAUDE.md: never use `print()` in committed code. Use this logger.
Full prompts and PR contents must only be emitted at DEBUG, never INFO —
they may contain customer code.
"""

from __future__ import annotations

import logging
import sys

import structlog
from structlog.stdlib import BoundLogger

_configured = False


def configure(level: int = logging.INFO) -> None:
    """Configure structlog once per process. Subsequent calls are no-ops.

    Args:
        level: stdlib logging level used for the root logger.
    """
    global _configured
    if _configured:
        return

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    _configured = True


def get_logger(name: str | None = None) -> BoundLogger:
    """Return a configured structlog `BoundLogger`.

    Args:
        name: Optional logger name, typically `__name__` of the caller.

    Returns:
        A `BoundLogger` ready to use. Logging is configured on first call.
    """
    configure()
    log: BoundLogger = structlog.get_logger(name)
    return log


configure()
logger: BoundLogger = get_logger()
