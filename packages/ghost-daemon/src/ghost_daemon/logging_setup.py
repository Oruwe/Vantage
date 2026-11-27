import os
from pathlib import Path

from vantage.logging import setup_logging as _setup_logging
from ghost_daemon.observability import RequestIdLogFilter


def setup_logging(log_dir: Path, level: str = "INFO", *, daemon_mode: bool = False) -> None:
    """Configure structured logging for the ghost daemon."""
    # Use the shared structured logging module with our own filter class
    _setup_logging(
        log_format=os.environ.get("VANTAGE_LOG_FORMAT", "text"),
        log_level=level,
        log_file=log_dir / "ghost.log",
        stream=not daemon_mode,
        trace_id_filter_cls=RequestIdLogFilter,
    )
