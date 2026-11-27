"""Structured logging for Vantage.

Provides:
- JSON log formatter with trace_id, span_id, and standard fields
- Configurable via environment variables
- Automatic trace_id injection via RequestIdLogFilter
- Works for both ghost-daemon and shadow-replica

Environment variables:
- VANTAGE_LOG_FORMAT: "json" or "text" (default: "text")
- VANTAGE_LOG_LEVEL: DEBUG/INFO/WARNING/ERROR (default: INFO)
- VANTAGE_LOG_FILE: path to log file (optional, enables file rotation)
- VANTAGE_LOG_MAX_BYTES: max file size before rotation (default: 10MB)
- VANTAGE_LOG_BACKUP_COUNT: number of rotated files to keep (default: 5)
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional


# Default log format for text mode
DEFAULT_TEXT_FORMAT = "%(asctime)s %(levelname)-8s %(name)s [trace=%(trace_id)s] %(message)s"
DEFAULT_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"


class JsonFormatter(logging.Formatter):
    """JSON log formatter with trace_id and standard fields."""

    def __init__(self, include_extra: bool = True):
        super().__init__()
        self.include_extra = include_extra

    def format(self, record: logging.LogRecord) -> str:
        # Base fields
        log_data: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "-"),
        }

        # Add exception info if present
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        # Add stack info if present
        if record.stack_info:
            log_data["stack_info"] = self.formatStack(record.stack_info)

        # Add extra fields (custom attributes on the record)
        if self.include_extra:
            extra_fields = {}
            for key, value in record.__dict__.items():
                if key not in {
                    "name", "msg", "args", "created", "filename", "funcName",
                    "levelname", "levelno", "lineno", "module", "msecs",
                    "message", "module", "name", "pathname", "process",
                    "processName", "relativeCreated", "thread", "threadName",
                    "exc_info", "exc_text", "stack_info", "trace_id",
                    "taskName",  # asyncio internal field
                }:
                    try:
                        json.dumps(value)  # test serializability
                        extra_fields[key] = value
                    except (TypeError, ValueError):
                        extra_fields[key] = str(value)
            if extra_fields:
                log_data["extra"] = extra_fields

        return json.dumps(log_data, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """Text log formatter with trace_id support."""

    def __init__(self, fmt: str = DEFAULT_TEXT_FORMAT, datefmt: str = DEFAULT_DATE_FORMAT):
        super().__init__(fmt=fmt, datefmt=datefmt)


def _parse_log_level(level: str) -> int:
    """Parse log level string, case-insensitive."""
    return getattr(logging, level.upper(), logging.INFO)


def _get_formatter(fmt: str, datefmt: str = DEFAULT_DATE_FORMAT) -> logging.Formatter:
    """Get formatter based on format type."""
    if fmt.lower() == "json":
        return JsonFormatter()
    # Use default text format when "text" or any non-json value
    return TextFormatter(fmt=DEFAULT_TEXT_FORMAT, datefmt=datefmt)


def setup_logging(
    *,
    log_format: Optional[str] = None,
    log_level: Optional[str] = None,
    log_file: Optional[Path] = None,
    log_max_bytes: int = 10 * 1024 * 1024,
    log_backup_count: int = 5,
    stream: bool = True,
    extra_handlers: Optional[list[logging.Handler]] = None,
    trace_id_filter_cls: Optional[type] = None,
) -> None:
    """Configure root logger with structured logging.

    Args:
        log_format: "json" or "text" (default: from VANTAGE_LOG_FORMAT or "text")
        log_level: DEBUG/INFO/WARNING/ERROR (default: from VANTAGE_LOG_LEVEL or INFO)
        log_file: Path to log file (default: from VANTAGE_LOG_FILE or None)
        log_max_bytes: Max file size before rotation (default: from env or 10MB)
        log_backup_count: Number of rotated files to keep (default: from env or 5)
        stream: Whether to add stderr handler (default: True)
        extra_handlers: Additional handlers to attach
        trace_id_filter_cls: Custom trace ID filter class (default: shadow_replica's)
    """
    # Resolve config from environment with sensible defaults
    log_format = (log_format or os.environ.get("VANTAGE_LOG_FORMAT", "text")).lower()
    log_level = _parse_log_level(log_level or os.environ.get("VANTAGE_LOG_LEVEL", "INFO"))
    log_file = log_file or (Path(os.environ["VANTAGE_LOG_FILE"]) if "VANTAGE_LOG_FILE" in os.environ else None)
    log_max_bytes = int(os.environ.get("VANTAGE_LOG_MAX_BYTES", str(log_max_bytes)))
    log_backup_count = int(os.environ.get("VANTAGE_LOG_BACKUP_COUNT", str(log_backup_count)))

    formatter = _get_formatter(log_format)

    root = logging.getLogger()
    root.setLevel(log_level)

    # Clear existing handlers to avoid duplicates
    for handler in root.handlers[:]:
        root.removeHandler(handler)

    # Add trace_id filter if not already present
    filter_cls = trace_id_filter_cls
    if filter_cls is None:
        from shadow_replica.observability import RequestIdLogFilter as filter_cls
    if not any(isinstance(f, filter_cls) for f in root.filters):
        root.addFilter(filter_cls())

    # Stream handler (stderr)
    if stream:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)

    # File handler with rotation
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=log_max_bytes,
            backupCount=log_backup_count,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

    # Extra handlers
    if extra_handlers:
        for h in extra_handlers:
            h.setFormatter(formatter)
            root.addHandler(h)

    # Suppress noisy third-party loggers
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("qdrant_client").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)
    logging.getLogger("anthropic").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Get a logger instance (convenience wrapper)."""
    return logging.getLogger(name)


# Context manager for adding contextual fields to all log records in a scope
class LogContext:
    """Context manager to add extra fields to all log records within the block.

    Usage:
        with LogContext(request_id="abc123", user_id="user_456"):
            logger.info("Processing request")
            # All logs inside will have request_id and user_id in extra fields
    """

    def __init__(self, **fields: Any):
        self.fields = fields
        self._old_factory = logging.getLogRecordFactory()

    def _record_factory(self, *args, **kwargs):
        record = self._old_factory(*args, **kwargs)
        for key, value in self.fields.items():
            setattr(record, key, value)
        return record

    def __enter__(self):
        logging.setLogRecordFactory(self._record_factory)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        logging.setLogRecordFactory(self._old_factory)


# Helper for logging structured events
def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    **fields: Any,
) -> None:
    """Log a structured event with extra fields.

    Usage:
        log_event(logger, logging.INFO, "user_login", user_id="123", ip="1.2.3.4")
    """
    extra = {"event": event, **fields}
    logger.log(level, event, extra=extra)