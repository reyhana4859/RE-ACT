
"""Safely reset a simulated workflow without altering incident history."""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any


@dataclass
class WorkflowResetResult:
    success: bool
    previous_state: dict[str, Any] | None
    reset_state: dict[str, Any] | None
    message: str


class WorkflowResetTool:
    """Reset simulated workflow state while preserving the original data."""

    def execute(self, workflow_state: dict[str, Any]) -> WorkflowResetResult:
        if not isinstance(workflow_state, dict):
            return WorkflowResetResult(
                success=False,
                previous_state=None,
                reset_state=None,
                message="Workflow state must be a dictionary.",
            )

        previous = deepcopy(workflow_state)
        reset = deepcopy(workflow_state)

        reset["status"] = "pending"
        reset["attempt_count"] = 0
        reset["last_error"] = None

        return WorkflowResetResult(
            success=True,
            previous_state=previous,
            reset_state=reset,
            message=(
                "Simulated workflow reset successfully. "
                "Original incident and audit history were not modified."
            ),
        )
