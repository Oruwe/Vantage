#!/usr/bin/env python
"""Verify observability stack is working.

Usage:
    python scripts/verify_observability.py
    LOKI_URL=http://localhost:3100/loki/api/v1/push python scripts/verify_observability.py
"""
from __future__ import annotations

import os
import sys
import time
import logging

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vantage.logging import setup_logging, get_logger, log_event


def main():
    # Setup logging with Loki if configured
    loki_url = os.environ.get("LOKI_URL", "")
    loki_labels = os.environ.get("LOKI_LABELS", "service=vantage,env=test")

    print(f"LOKI_URL: {loki_url or 'NOT SET (local only)'}")
    print(f"LOKI_LABELS: {loki_labels}")

    setup_logging(
        log_format="json" if loki_url else "text",
        log_level="DEBUG",
        stream=True,
    )

    logger = get_logger("vantage.verify")

    # Test structured logging
    logger.info("Observability verification started", extra={"component": "verify", "phase": "start"})

    # Test log_event helper
    log_event(logger, logging.INFO, "test_event", user_id="test-user", action="verify")

    # Test trace_id context
    from vantage.logging import LogContext
    with LogContext(request_id="test-request-123", user_id="user-456"):
        logger.info("Inside LogContext - should have request_id and user_id in extra")
        log_event(logger, logging.WARNING, "warning_example", detail="this is a warning")

    # Test error logging
    try:
        raise ValueError("Test exception for observability")
    except ValueError as e:
        logger.exception("Caught test exception", extra={"error_type": "ValueError"})

    # Test structured fields
    logger.info(
        "Structured log with many fields",
        extra={
            "http_method": "POST",
            "http_path": "/v1/receive",
            "status_code": 201,
            "latency_ms": 42.5,
            "developer_id": "dev-123",
            "artifact_type": "commit_report",
        }
    )

    # If Loki is configured, wait for batch flush
    if loki_url:
        print("\nWaiting for Loki batch flush (2s)...")
        time.sleep(2)
        print("Check Loki at http://localhost:3100 for logs with labels:")
        print(f"  {loki_labels}")

    print("\n[OK] Verification complete!")
    print("If Loki is running, logs should appear in Grafana (Loki datasource)")
    return 0


if __name__ == "__main__":
    sys.exit(main())