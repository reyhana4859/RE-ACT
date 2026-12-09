
"""Bounded retry utility for simulated recovery operations."""

import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class RetryResult:
    success: bool
    attempts: int
    result: str
    failure_reason: str | None = None


class RetryTool:
    """Retries an operation with bounded exponential backoff."""

    def __init__(
        self,
        max_attempts: int = 3,
        delay_seconds: float = 1.0,
        max_delay_seconds: float = 10.0,
        sleep_function: Callable[[float], None] = time.sleep,
    ):
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")
        if delay_seconds < 0 or max_delay_seconds < 0:
            raise ValueError("Retry delays cannot be negative.")

        self.max_attempts = max_attempts
        self.delay_seconds = delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self.sleep_function = sleep_function

    def execute(self, operation: Callable[[], str]) -> RetryResult:
        """Execute an already-approved operation with a strict attempt limit."""

        last_error = None

        for attempt in range(1, self.max_attempts + 1):
            try:
                result = operation()

                return RetryResult(
                    success=True,
                    attempts=attempt,
                    result=str(result),
                )

            except Exception as error:
                last_error = str(error)

                if attempt == self.max_attempts:
                    break

                delay = min(
                    self.delay_seconds * (2 ** (attempt - 1)),
                    self.max_delay_seconds,
                )
                self.sleep_function(delay)

        return RetryResult(
            success=False,
            attempts=self.max_attempts,
            result="Retry limit reached.",
            failure_reason=last_error or "Unknown failure.",
        )
