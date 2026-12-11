"""Response schema for checking persisted simulated workflow state."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class VerificationStatus(str, Enum):
    VERIFIED = "verified"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"


class WorkflowVerification(BaseModel):
    """Result from inspecting a workflow execution after a recovery attempt."""

    incident_id: str
    workflow_execution_id: str | None
    status: VerificationStatus
    workflow_status: str | None
    attempt_count: int | None
    verified: bool
    reason: str
    checked_at: datetime
