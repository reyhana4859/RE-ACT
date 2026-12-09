"""Deterministic workflow failures and SQLite incident/audit persistence."""

from datetime import datetime, timezone
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.schemas.entities import (
    AuditEntry,
    Diagnosis,
    DiagnosisCategory,
    FailureScenario,
    Incident,
    IncidentSeverity,
    IncidentStatus,
    WorkflowRun,
    WorkflowStatus,
)
from app.schemas.workflows import WorkflowSimulationRequest, WorkflowSimulationResponse

MAX_REPEATED_ATTEMPTS = 3


class SimulatedInventoryPayload(BaseModel):
    """Example input schema used only to demonstrate local validation failure."""

    sku: str = Field(min_length=1)
    quantity: int = Field(gt=0)


class WorkflowSimulator:
    """Runs only local, deterministic scenarios; it never calls real services."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def simulate(self, request: WorkflowSimulationRequest) -> WorkflowSimulationResponse:
        started_at = datetime.now(timezone.utc)
        workflow_id = str(uuid4())
        audit_rows: list[AuditEntryRow] = []

        def add_audit(event_type: str, details: str, event_data: dict) -> None:
            audit_rows.append(
                AuditEntryRow(
                    incident_id=None,
                    event_type=event_type,
                    actor="simulator",
                    details=details,
                    event_data=event_data,
                )
            )

        add_audit(
            "workflow.started",
            f"Started simulated workflow '{request.workflow_name}'.",
            {"scenario": request.scenario.value, "simulated": True},
        )

        if request.scenario is FailureScenario.INVENTORY_TIMEOUT:
            attempt_count = 1
            severity = IncidentSeverity.HIGH
            title = "Inventory service timeout"
            diagnosis = Diagnosis(
                category=DiagnosisCategory.SERVICE_TIMEOUT,
                summary="The simulated inventory workflow timed out while waiting for its service.",
                root_cause="The local simulator raised an inventory timeout without making a network call.",
                evidence=["Simulated inventory service exceeded its configured timeout."],
                recommended_action="Inspect timeout settings and retry policy before a future retry.",
                confidence=0.98,
            )
            add_audit(
                "workflow.attempt_failed",
                "Simulated inventory service timeout.",
                {"attempt": 1, "error_type": "SimulatedTimeoutError"},
            )
        elif request.scenario is FailureScenario.INVALID_INPUT:
            attempt_count = 1
            severity = IncidentSeverity.MEDIUM
            title = "Invalid input data"
            try:
                SimulatedInventoryPayload.model_validate({"sku": "SKU-DEMO", "quantity": 0})
            except ValidationError as exc:
                validation_messages = [
                    f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                    for error in exc.errors(include_input=False)
                ]
            else:  # pragma: no cover - the deliberately invalid sample must fail validation
                validation_messages = ["The simulated payload unexpectedly passed validation."]
            diagnosis = Diagnosis(
                category=DiagnosisCategory.INVALID_INPUT,
                summary="The simulated workflow rejected an invalid inventory payload.",
                root_cause="The supplied quantity did not satisfy the positive-integer input rule.",
                evidence=validation_messages,
                recommended_action="Validate inventory data before starting the workflow.",
                confidence=0.99,
            )
            add_audit(
                "workflow.input_invalid",
                "The simulated input failed Pydantic validation.",
                {"errors": validation_messages},
            )
        else:
            attempt_count = MAX_REPEATED_ATTEMPTS
            severity = IncidentSeverity.CRITICAL
            title = "Repeated workflow failure"
            diagnosis = Diagnosis(
                category=DiagnosisCategory.REPEATED_FAILURE,
                summary=f"The workflow failed {MAX_REPEATED_ATTEMPTS} consecutive simulated attempts.",
                root_cause="The deterministic simulator repeated the same failure on every attempt.",
                evidence=[
                    f"Simulated attempt {attempt} of {MAX_REPEATED_ATTEMPTS} failed."
                    for attempt in range(1, MAX_REPEATED_ATTEMPTS + 1)
                ],
                recommended_action="Stop automatic retries and review the workflow configuration.",
                confidence=0.96,
            )
            for attempt in range(1, MAX_REPEATED_ATTEMPTS + 1):
                add_audit(
                    "workflow.attempt_failed",
                    "Simulated workflow attempt failed.",
                    {"attempt": attempt, "error_type": "SimulatedWorkflowError"},
                )

        completed_at = datetime.now(timezone.utc)
        incident_row = IncidentRow(
            title=title,
            description=diagnosis.summary,
            severity=severity.value,
            status=IncidentStatus.OPEN.value,
            scenario=request.scenario.value,
            diagnosis=diagnosis.model_dump(mode="json"),
        )

        try:
            self.session.add(incident_row)
            self.session.flush()
            for audit_row in audit_rows:
                audit_row.incident_id = incident_row.id
            audit_rows.extend(
                [
                    AuditEntryRow(
                        incident_id=incident_row.id,
                        event_type="workflow.failed",
                        actor="simulator",
                        details="The simulated workflow ended in failure.",
                        event_data={
                            "scenario": request.scenario.value,
                            "attempt_count": attempt_count,
                        },
                    ),
                    AuditEntryRow(
                        incident_id=incident_row.id,
                        event_type="incident.created",
                        actor="simulator",
                        details="Created an open incident for the simulated failure.",
                        event_data={"severity": severity.value},
                    ),
                ]
            )
            self.session.add_all(audit_rows)
            self.session.commit()
            self.session.refresh(incident_row)
            for audit_row in audit_rows:
                self.session.refresh(audit_row)
        except Exception:
            self.session.rollback()
            raise

        return WorkflowSimulationResponse(
            workflow=WorkflowRun(
                id=workflow_id,
                name=request.workflow_name,
                status=WorkflowStatus.FAILED,
                attempt_count=attempt_count,
                started_at=started_at,
                completed_at=completed_at,
            ),
            incident=Incident.model_validate(incident_row),
            diagnosis=diagnosis,
            audit_entries=[AuditEntry.model_validate(row) for row in audit_rows],
        )
