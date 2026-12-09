
"""Simulated recovery for operations that encounter timeouts."""

import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class TimeoutRecoveryResult:
    success: bool
    attempts: int
    result: str
    failure_reason: str | None = None


class ServiceTimeoutTool:
    """Waits for a configurable delay and retries a simulated operation."""

    def __init__(
        self,
        delay_seconds: float = 2.0,
        sleep_function: Callable[[float], None] = time.sleep,
    ):
        if delay_seconds < 0:
            raise ValueError("Delay cannot be negative.")

        self.delay_seconds = delay_seconds
        self.sleep_function = sleep_function

    def execute(
        self,
        operation: Callable[[], str],
    ) -> TimeoutRecoveryResult:
        """Attempt the operation after the configured recovery delay."""

        self.sleep_function(self.delay_seconds)

        try:
            result = operation()

            return TimeoutRecoveryResult(
                success=True,
                attempts=1,
                result=str(result),
            )

        except TimeoutError as error:
            return TimeoutRecoveryResult(
                success=False,
                attempts=1,
                result="Service timeout recovery failed.",
                failure_reason=str(error) or "Operation timed out again.",
            )

        except Exception as error:
            return TimeoutRecoveryResult(
                success=False,
                attempts=1,
                result="Service timeout recovery failed.",
                failure_reason=str(error) or "Unexpected operation failure.",
            )
