"""Logging that never carries invoice contents or secrets.

Rules: log ids, statuses, counts, timings and token usage, never field values, file names or
document text. As a second line of defence a filter masks anything shaped like a key or token,
tracebacks leave out the errors' messages (a database error quotes the row it refused), and HTTP
client libraries are kept at WARNING (at DEBUG they would log request bodies).
"""

from __future__ import annotations

import logging
import re
import traceback

SECRET_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|password|secret)\s*[=:]\s*)[^\s,;]+"),
    re.compile(r"(?i)(postgres(?:ql)?(?:\+\w+)?://[^:/\s]+:)[^@\s]+(@)"),
)
SERVER_LOGGERS = ("uvicorn", "uvicorn.access")
QUIET_LOGGERS = ("httpx", "httpcore", "anthropic", "urllib3", "multipart", "PIL", "rq.worker")


def mask(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        if pattern.groups == 0:
            text = pattern.sub("[redacted]", text)
        elif pattern.groups == 1:
            text = pattern.sub(lambda m: f"{m.group(1)}[redacted]", text)
        else:
            text = pattern.sub(lambda m: f"{m.group(1)}[redacted]{m.group(2)}", text)
    return text


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        masked = mask(message)
        if masked != message:
            record.msg, record.args = masked, None
        return True


class SafeFormatter(logging.Formatter):
    """Tracebacks with the error types and the lines of code, but not the errors' messages."""

    def formatException(self, ei) -> str:
        parts: list[str] = []
        seen: set[int] = set()
        error: BaseException | None = ei[1]
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            stack = "".join(traceback.format_tb(error.__traceback__))
            parts.append(f"{stack}{type(error).__name__} (message left out)")
            error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        return "Traceback (most recent call last):\n" + "\nwhich led to:\n".join(reversed(parts))


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if not any(isinstance(f, RedactSecrets) for h in root.handlers for f in h.filters):
        handler = logging.StreamHandler()
        handler.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler.addFilter(RedactSecrets())
        root.handlers = [handler]
    root.setLevel(level.upper())
    for name in SERVER_LOGGERS:  # through the handler above, not uvicorn's own
        server = logging.getLogger(name)
        server.handlers, server.propagate = [], True
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.WARNING, root.level))
