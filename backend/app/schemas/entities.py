"""Structured Pydantic models used by the RE:ACT API."""

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class IncidentStatus(str, Enum):
    """Lifecycle states available to an incident."""

    OPEN = "open"
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"
    CLOSED = "closed"


class IncidentSeverity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class FailureScenario(str, Enum):
    """Deterministic failures the local simulator can produce."""

    INVENTORY_TIMEOUT = "inventory_timeout"
    INVALID_INPUT = "invalid_input"
    REPEATED_FAILURE = "repeated_failure"


class WorkflowStatus(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RecoveryActionStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class DiagnosisCategory(str, Enum):
    SERVICE_TIMEOUT = "service_timeout"
    INVALID_INPUT = "invalid_input"
    REPEATED_FAILURE = "repeated_failure"


class EntityModel(BaseModel):
    """Base response model that can be built from a SQLAlchemy row."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: datetime


class Diagnosis(BaseModel):
    """Rule-based explanation produced by a simulated workflow failure."""

    category: DiagnosisCategory
    summary: str = Field(min_length=1, max_length=500)
    root_cause: str = Field(min_length=1, max_length=500)
    evidence: list[str] = Field(min_length=1, max_length=10)
    recommended_action: str = Field(min_length=1, max_length=500)
    confidence: float = Field(ge=0, le=1)
    simulated: Literal[True] = True


class IncidentCreate(BaseModel):
    """Validated fields for creating an incident."""

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    severity: IncidentSeverity = IncidentSeverity.MEDIUM
    scenario: FailureScenario


class Incident(EntityModel):
    title: str
    description: str
    severity: IncidentSeverity
    status: IncidentStatus
    scenario: str
    diagnosis: Diagnosis | None = None


class Workflow(EntityModel):
    name: str = Field(min_length=1, max_length=200)
    description: str
    trigger_type: str
    enabled: bool


class WorkflowRun(BaseModel):
    """Summary of one in-memory simulated workflow execution."""

    id: str
    name: str
    status: WorkflowStatus
    attempt_count: int = Field(ge=1)
    started_at: datetime
    completed_at: datetime
    simulated: Literal[True] = True


class AuditEntry(EntityModel):
    incident_id: str | None = None
    event_type: str
    actor: str
    details: str
    event_data: dict[str, Any] = Field(default_factory=dict)


class RecoveryAction(EntityModel):
    incident_id: str
    action_type: str
    status: RecoveryActionStatus
    result: str


class IncidentListResponse(BaseModel):
    items: list[Incident]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)


class IncidentDetailResponse(Incident):
    audit_entries: list[AuditEntry] = Field(default_factory=list)


# Keep the Phase 1 schema names available to existing imports.
IncidentModel = Incident
WorkflowModel = Workflow
AuditEntryModel = AuditEntry
RecoveryActionModel = RecoveryAction
