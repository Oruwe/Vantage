"""Retry utilities for LLM calls and other transient operations.

Provides exponential backoff with jitter, configurable retry policies,
and circuit breaker pattern for failing services.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Default retry configuration
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BASE_DELAY = 1.0  # seconds
DEFAULT_MAX_DELAY = 30.0  # seconds
DEFAULT_JITTER = 0.2  # ±20%
DEFAULT_RETRY_EXCEPTIONS = (
    ConnectionError,
    TimeoutError,
    IOError,
)


@dataclass
class RetryPolicy:
    """Configuration for retry behavior."""
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    base_delay: float = DEFAULT_BASE_DELAY
    max_delay: float = DEFAULT_MAX_DELAY
    jitter: float = DEFAULT_JITTER
    retry_exceptions: tuple[type[Exception], ...] = DEFAULT_RETRY_EXCEPTIONS
    should_retry: Optional[Callable[[Exception], bool]] = None

    def calculate_delay(self, attempt: int) -> float:
        """Calculate delay for the given attempt number (0-indexed)."""
        delay = min(self.base_delay * (2 ** attempt), self.max_delay)
        # Add jitter
        jitter_range = delay * self.jitter
        return delay + random.uniform(-jitter_range, jitter_range)

    def is_retryable(self, exc: Exception) -> bool:
        """Check if an exception should trigger a retry."""
        if self.should_retry:
            return self.should_retry(exc)
        return isinstance(exc, self.retry_exceptions)


class CircuitBreaker:
    """Circuit breaker to prevent cascading failures.

    States:
      - CLOSED: Normal operation, requests pass through
      - OPEN: Too many failures, requests fail fast
      - HALF_OPEN: Testing if service recovered
    """
    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        half_open_max_calls: int = 3,
    ):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls

        self._failure_count = 0
        self._last_failure_time: Optional[float] = None
        self._state = "closed"
        self._half_open_calls = 0

    @property
    def state(self) -> str:
        if self._state == "open":
            # Check if recovery timeout has passed
            if self._last_failure_time and \
               time.monotonic() - self._last_failure_time >= self.recovery_timeout:
                self._state = "half_open"
                self._half_open_calls = 0
                logger.info("Circuit breaker entering HALF_OPEN state")
        return self._state

    def record_success(self) -> None:
        if self._state == "half_open":
            self._half_open_calls += 1
            if self._half_open_calls >= self.half_open_max_calls:
                self._state = "closed"
                self._failure_count = 0
                logger.info("Circuit breaker CLOSED after successful recovery")
        elif self._state == "closed":
            self._failure_count = 0

    def record_failure(self) -> None:
        self._failure_count += 1
        self._last_failure_time = time.monotonic()
        if self._state == "half_open":
            self._state = "open"
            logger.warning("Circuit breaker re-OPENED after half-open failure")
        elif self._state == "closed" and self._failure_count >= self.failure_threshold:
            self._state = "open"
            logger.warning("Circuit breaker OPENED after %d failures", self.failure_threshold)

    def allow_request(self) -> bool:
        return self.state != "open"


async def with_retry(
    func: Callable[..., Awaitable[T]],
    *args,
    policy: Optional[RetryPolicy] = None,
    circuit_breaker: Optional[CircuitBreaker] = None,
    on_retry: Optional[Callable[[Exception, int], None]] = None,
    **kwargs,
) -> T:
    """Execute an async function with retry logic and optional circuit breaker.

    Args:
        func: Async function to execute
        *args: Positional arguments for func
        policy: RetryPolicy configuration (uses defaults if None)
        circuit_breaker: Optional CircuitBreaker instance
        on_retry: Optional callback called on each retry (exception, attempt)
        **kwargs: Keyword arguments for func

    Returns:
        Result of func on success

    Raises:
        The last exception if all retries exhausted
    """
    policy = policy or RetryPolicy()
    last_exc: Optional[Exception] = None

    for attempt in range(policy.max_attempts):
        # Check circuit breaker
        if circuit_breaker and not circuit_breaker.allow_request():
            raise CircuitBreakerOpenError("Circuit breaker is open")

        try:
            result = await func(*args, **kwargs)
            if circuit_breaker:
                circuit_breaker.record_success()
            return result
        except Exception as exc:
            last_exc = exc
            if circuit_breaker:
                circuit_breaker.record_failure()

            # Check if we should retry
            if attempt < policy.max_attempts - 1 and policy.is_retryable(exc):
                delay = policy.calculate_delay(attempt)
                logger.warning(
                    "Attempt %d/%d failed: %s. Retrying in %.2fs...",
                    attempt + 1, policy.max_attempts, exc, delay,
                )
                if on_retry:
                    on_retry(exc, attempt)
                await asyncio.sleep(delay)
                continue
            # Not retryable or no more attempts
            raise

    # Should not reach here, but just in case
    raise last_exc from None


class CircuitBreakerOpenError(Exception):
    """Raised when circuit breaker is open and request is rejected."""
    pass


def retryable(
    policy: Optional[RetryPolicy] = None,
    circuit_breaker: Optional[CircuitBreaker] = None,
    on_retry: Optional[Callable[[Exception, int], None]] = None,
):
    """Decorator to add retry logic to an async function.

    Usage:
        @retryable(policy=RetryPolicy(max_attempts=3))
        async def my_llm_call(...):
            ...
    """
    def decorator(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        async def wrapper(*args, **kwargs) -> T:
            return await with_retry(
                func, *args,
                policy=policy,
                circuit_breaker=circuit_breaker,
                on_retry=on_retry,
                **kwargs,
            )
        return wrapper
    return decorator