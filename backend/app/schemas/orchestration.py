"""Contracts for the Detect -> Diagnose -> Recover -> Verify workflow."""

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.diagnosis import IncidentDiagnosis
from app.schemas.entities import AuditEntry, Incident, IncidentStatus, WorkflowRun
from app.schemas.verification import WorkflowVerification
from app.schemas.workflows import WorkflowSimulationRequest


class WorkflowOrchestrationRequest(WorkflowSimulationRequest):
    """Simulation input plus optional context for recovery previews."""

    input_data: dict[str, Any] | None = None
    workflow_state: dict[str, Any] | None = None


class VerificationStatus(str, Enum):
    VERIFIED = "VERIFIED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    FAILED = "FAILED"


class VerificationResult(BaseModel):
    status: VerificationStatus
    verified: bool
    reason: str
    recovery_action_id: str | None = None
    recovery_action_status: str | None = None
    audit_confirmed: bool
    workflow_status: str
    workflow_state_confirmed: bool
    incident_status: str


class WorkflowOrchestrationResponse(BaseModel):
    workflow: WorkflowRun
    incident: Incident
    diagnosis: IncidentDiagnosis
    recovery: dict[str, Any]
    verification: VerificationResult
    audit_entries: list[AuditEntry]


class OrchestrationStatus(str, Enum):
    PENDING = "PENDING"
    DETECTED = "DETECTED"
    DIAGNOSED = "DIAGNOSED"
    RECOVERING = "RECOVERING"
    VERIFYING = "VERIFYING"
    RESOLVED = "RESOLVED"
    FAILED = "FAILED"
    ESCALATED = "ESCALATED"


class OrchestrationStage(str, Enum):
    DETECT = "DETECT"
    DIAGNOSE = "DIAGNOSE"
    RECOVER = "RECOVER"
    VERIFY = "VERIFY"


class DetectionResult(BaseModel):
    detected: bool
    eligible: bool
    reason: str = Field(min_length=1, max_length=1000)
    event_id: str | None = None
    workflow_execution_id: str | None = None


class EscalationInfo(BaseModel):
    required: bool
    reason: str | None = None
    approval_id: str | None = None


class OrchestrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    incident_id: str
    execution_id: str
    status: OrchestrationStatus
    detection_result: DetectionResult | None = None
    diagnosis_result: IncidentDiagnosis | None = None
    selected_recovery_action: str | None = None
    recovery_execution_result: dict[str, Any] | None = None
    verification_result: WorkflowVerification | None = None
    final_incident_status: IncidentStatus | None = None
    escalation: EscalationInfo | None = None


class OrchestrationHistoryResponse(BaseModel):
    incident_id: str
    execution_id: str
    items: list[dict[str, Any]]
    total: int = Field(ge=0)
