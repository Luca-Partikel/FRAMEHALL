"""Structured logging with structlog.

Application code logs with ``structlog.get_logger()``. Standard-library
loggers (Uvicorn, SQLAlchemy, Alembic) are routed through the same processors
so every line has the same format. Values under sensitive keys are masked
before rendering.

The HTTP client loggers stay at WARNING whatever the log level: httpx logs
every request with its full URL inside the message, where the masking cannot
see it, and URLs can carry API keys or signed download tokens.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog
from structlog.typing import EventDict, Processor, WrappedLogger

from framehall.config import Settings

REDACTED = "[redacted]"
_SENSITIVE_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "passphrase",
    "api_key",
    "apikey",
    "credential",
    "netrc",
)
# Loggers that write request URLs into their messages; held at WARNING.
URL_LOGGERS = ("httpx", "httpcore")


def _is_key_name(lowered: str) -> bool:
    # "key", "private_key", "signing-key", "license.key"; not "keyword" or "monkey".
    return lowered == "key" or lowered.endswith(("_key", "-key", ".key"))


def is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered == "pin" or lowered.endswith("_pin") or lowered.startswith("pin_"):
        return True
    if _is_key_name(lowered):
        return True
    return any(part in lowered for part in _SENSITIVE_PARTS)


def redact_value(value: Any) -> Any:
    """Copy of ``value`` with values under sensitive keys masked, recursively."""
    if isinstance(value, Mapping):
        return {
            key: REDACTED if is_sensitive_key(str(key)) else redact_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact_value(item) for item in value]
    return value


def redact_sensitive(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """structlog processor that masks values stored under sensitive keys."""
    for key in list(event_dict):
        if key == "event":
            continue
        event_dict[key] = REDACTED if is_sensitive_key(key) else redact_value(event_dict[key])
    return event_dict


def _shared_processors() -> list[Processor]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_sensitive,
    ]


def configure_logging(settings: Settings) -> None:
    """Configure structlog and the standard-library root logger."""
    renderer: Processor
    if settings.log_format == "json":
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())

    shared = _shared_processors()
    structlog.configure(
        processors=[
            *shared,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    for name in URL_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def bind_request_context(context: MutableMapping[str, Any]) -> None:
    """Bind per-request values (such as the request id) to every log line."""
    structlog.contextvars.bind_contextvars(**context)
