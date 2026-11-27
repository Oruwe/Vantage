"""Structured logging for Vantage.

Provides:
- JSON log formatter with trace_id, span_id, and standard fields
- Configurable via environment variables
- Automatic trace_id injection via RequestIdLogFilter
- Optional Loki log aggregation (set LOKI_URL)
- Works for both ghost-daemon and shadow-replica

Environment variables:
- VANTAGE_LOG_FORMAT: "json" or "text" (default: "text")
- VANTAGE_LOG_LEVEL: DEBUG/INFO/WARNING/ERROR (default: INFO)
- VANTAGE_LOG_FILE: path to log file (optional, enables file rotation)
- VANTAGE_LOG_MAX_BYTES: max file size before rotation (default: 10MB)
- VANTAGE_LOG_BACKUP_COUNT: number of rotated files to keep (default: 5)
- LOKI_URL: Loki push endpoint (e.g., http://loki:3100/loki/api/v1/push)
- LOKI_LABELS: comma-separated key=value labels (e.g., "service=vantage,env=prod")
- LOKI_BATCH_SIZE: max log lines per batch (default: 100)
- LOKI_TIMEOUT: request timeout seconds (default: 10)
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
DEFAULT_TEXT_FORMAT_FALLBACK = "%(asctime)s %(levelname)-8s %(name)s %(message)s"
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
        # Use fallback format by default; trace_id will be added by filter if present
        super().__init__(fmt=DEFAULT_TEXT_FORMAT_FALLBACK, datefmt=datefmt)

    def format(self, record: logging.LogRecord) -> str:
        # If trace_id is present and not default, use the full format
        if hasattr(record, "trace_id") and record.trace_id != "-":
            old_fmt = self._style._fmt
            self._style._fmt = DEFAULT_TEXT_FORMAT
            try:
                return super().format(record)
            finally:
                self._style._fmt = old_fmt
        return super().format(record)


def _parse_log_level(level: str) -> int:
    """Parse log level string, case-insensitive."""
    return getattr(logging, level.upper(), logging.INFO)


def _get_formatter(fmt: str, datefmt: str = DEFAULT_DATE_FORMAT) -> logging.Formatter:
    """Get formatter based on format type."""
    if fmt.lower() == "json":
        return JsonFormatter()
    # Use default text format when "text" or any non-json value
    return TextFormatter(fmt=DEFAULT_TEXT_FORMAT, datefmt=datefmt)


def _create_loki_handler(formatter: logging.Formatter) -> Optional[logging.Handler]:
    """Create a Loki handler if LOKI_URL is configured.

    Uses a lightweight HTTP-based handler (no external deps).
    """
    import threading
    import queue
    import requests

    loki_url = os.environ.get("LOKI_URL", "").strip()
    if not loki_url:
        return None

    # Parse static labels
    static_labels = {}
    loki_labels = os.environ.get("LOKI_LABELS", "").strip()
    if loki_labels:
        for pair in loki_labels.split(","):
            pair = pair.strip()
            if "=" in pair:
                k, v = pair.split("=", 1)
                static_labels[k.strip()] = v.strip()

    # Default service label
    static_labels.setdefault("service", "vantage")

    batch_size = int(os.environ.get("LOKI_BATCH_SIZE", "100"))
    timeout = int(os.environ.get("LOKI_TIMEOUT", "10"))

    class LokiHandler(logging.Handler):
        """Minimal Loki HTTP handler with batching."""

        def __init__(self):
            super().__init__()
            self._queue: queue.Queue[logging.LogRecord] = queue.Queue(maxsize=10000)
            self._batch_size = batch_size
            self._timeout = timeout
            self._url = loki_url
            self._static_labels = static_labels
            self._session = requests.Session()
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()

        def emit(self, record: logging.LogRecord) -> None:
            try:
                self._queue.put_nowait(record)
            except queue.Full:
                pass  # Drop if queue full (non-blocking)

        def _run(self) -> None:
            batch = []
            while True:
                try:
                    # Wait for first record
                    record = self._queue.get(timeout=1.0)
                    batch.append(record)
                    # Drain up to batch_size
                    while len(batch) < self._batch_size:
                        try:
                            batch.append(self._queue.get_nowait())
                        except queue.Empty:
                            break
                    self._flush(batch)
                    batch.clear()
                except queue.Empty:
                    continue
                except Exception:
                    pass  # Never crash the worker

        def _flush(self, records: list[logging.LogRecord]) -> None:
            if not records:
                return
            # Build Loki push payload
            streams = {}
            for record in records:
                # Format the log message
                msg = self.format(record)
                # Extract labels from record + static labels
                labels = dict(self._static_labels)
                labels["level"] = record.levelname
                labels["logger"] = record.name
                trace_id = getattr(record, "trace_id", "-")
                if trace_id != "-":
                    labels["trace_id"] = trace_id
                # Add extra fields as labels if they're simple strings
                for key, value in record.__dict__.items():
                    if key not in {
                        "name", "msg", "args", "created", "filename", "funcName",
                        "levelname", "levelno", "lineno", "module", "msecs",
                        "message", "pathname", "process", "processName",
                        "relativeCreated", "thread", "threadName",
                        "exc_info", "exc_text", "stack_info", "trace_id",
                        "taskName",
                    }:
                        if isinstance(value, (str, int, float, bool)):
                            labels[key] = str(value)
                # Create stream key from labels
                stream_key = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
                if stream_key not in streams:
                    streams[stream_key] = {"stream": labels, "values": []}
                # Loki expects nanosecond timestamps
                ts_ns = str(int(record.created * 1_000_000_000))
                streams[stream_key]["values"].append([ts_ns, msg])

            payload = {"streams": list(streams.values())}
            try:
                self._session.post(
                    self._url,
                    json=payload,
                    timeout=self._timeout,
                    headers={"Content-Type": "application/json"},
                )
            except Exception:
                pass  # Silently drop on network error

        def close(self) -> None:
            # Flush remaining
            records = []
            while True:
                try:
                    records.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            if records:
                self._flush(records)
            super().close()

    handler = LokiHandler()
    handler.setFormatter(formatter)
    return handler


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

    # Loki handler (if configured)
    loki_handler = _create_loki_handler(formatter)
    if loki_handler:
        root.addHandler(loki_handler)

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