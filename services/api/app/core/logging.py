"""Structured JSON logging.

Cloud Logging picks up `severity` and `message` automatically, so every line is queryable in the console.
Two rules: every line carries the `request_id` (and `organization_id` once the principal is resolved), and
**no line ever contains a token, header, or secret** — see `03-COMPLIANCE-AND-GUARDRAILS.md`.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
organization_id_var: ContextVar[str | None] = ContextVar("organization_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)

REQUEST_ID_HEADER = "X-Request-ID"

_RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}

# Belt-and-braces: even if someone passes one of these as a log field, it never reaches the log sink.
_REDACT_KEYS = frozenset(
    {"authorization", "token", "access_token", "refresh_token", "password", "secret", "api_key"}
)

# NOTE: `logging` refuses to build a record whose `extra` collides with a LogRecord attribute, and it
# raises a KeyError at the call site rather than dropping the field. The names to avoid are:
#   args, created, exc_info, exc_text, filename, funcName, levelname, levelno, lineno, message,
#   module, msecs, msg, name, pathname, process, processName, relativeCreated, stack_info, thread,
#   threadName, taskName
# Prefer specific names anyway — `records_created` says more than `created`.


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }

        for key, value in record.__dict__.items():
            if key in _RESERVED or key.startswith("_"):
                continue
            payload[key] = "[redacted]" if key.lower() in _REDACT_KEYS else value

        for key, var in (
            ("request_id", request_id_var),
            ("organization_id", organization_id_var),
            ("user_id", user_id_var),
        ):
            value = var.get()
            if value is not None:
                payload.setdefault(key, value)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)

        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())

    # Uvicorn ships its own handlers; route them through ours so every line is JSON.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "gunicorn.error", "gunicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns/propagates a request id and logs one structured line per request."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or str(uuid.uuid4())
        request_id_var.set(request_id)
        organization_id_var.set(None)
        user_id_var.set(None)
        request.state.request_id = request_id

        logger = logging.getLogger("app.request")
        started = datetime.now(tz=UTC)
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "request_failed",
                extra={"method": request.method, "path": request.url.path},
            )
            raise

        elapsed_ms = int((datetime.now(tz=UTC) - started).total_seconds() * 1000)
        response.headers[REQUEST_ID_HEADER] = request_id
        logger.info(
            "request_completed",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "latency_ms": elapsed_ms,
            },
        )
        return response
