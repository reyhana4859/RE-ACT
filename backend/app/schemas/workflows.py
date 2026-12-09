"""Request and response schemas for workflow simulation."""

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.entities import AuditEntry, Diagnosis, FailureScenario, Incident, WorkflowRun


class WorkflowSimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: FailureScenario
    workflow_name: str = Field(default="inventory-sync", min_length=1, max_length=200)


class WorkflowSimulationResponse(BaseModel):
    workflow: WorkflowRun
    incident: Incident
    diagnosis: Diagnosis
    audit_entries: list[AuditEntry]
