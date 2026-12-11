"""Deterministic workflow failures and SQLite incident/audit persistence."""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.models.workflow_execution import WorkflowExecution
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


@dataclass(frozen=True)
class RecoveryRunResult:
    """Outcome of one bounded workflow execution after recovery."""

    attempted: bool
    workflow_execution_id: str | None
    previous_status: str | None
    workflow_status: str | None
    attempt_count: int | None
    resolved: bool
    reason: str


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
            last_error = "Simulated inventory service timeout."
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
            last_error = "The simulated input failed Pydantic validation."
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
            last_error = "The simulated workflow failed on all attempts."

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
            self.session.add(
                WorkflowExecution(
                    id=workflow_id,
                    incident_id=incident_row.id,
                    name=request.workflow_name,
                    scenario=request.scenario.value,
                    status=WorkflowStatus.FAILED.value,
                    attempt_count=attempt_count,
                    last_error=last_error,
                    started_at=started_at,
                    completed_at=completed_at,
                )
            )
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

    def run_after_recovery(self, incident_id: str, action_type: str) -> RecoveryRunResult:
        """Run one local workflow attempt and persist its actual simulated state.

        Only a retry following the one-time inventory timeout has a modeled
        successful outcome. The repeated-failure scenario remains failed. Other
        recovery actions do not alter workflow state because Phase 5 only previews
        those effects.
        """
        execution = self.session.scalars(
            select(WorkflowExecution)
            .where(WorkflowExecution.incident_id == incident_id)
            .order_by(WorkflowExecution.completed_at.desc(), WorkflowExecution.id.desc())
            .limit(1)
        ).first()
        if execution is None:
            return RecoveryRunResult(
                attempted=False,
                workflow_execution_id=None,
                previous_status=None,
                workflow_status=None,
                attempt_count=None,
                resolved=False,
                reason="No persisted workflow run is available to execute.",
            )

        previous_status = execution.status
        if execution.status.casefold() == WorkflowStatus.SUCCEEDED.value:
            return RecoveryRunResult(
                attempted=False,
                workflow_execution_id=execution.id,
                previous_status=previous_status,
                workflow_status=execution.status,
                attempt_count=execution.attempt_count,
                resolved=not bool((execution.last_error or "").strip()),
                reason="The persisted workflow is already complete; no second run was started.",
            )

        if execution.recovery_attempt_count >= 1:
            return RecoveryRunResult(
                attempted=False,
                workflow_execution_id=execution.id,
                previous_status=previous_status,
                workflow_status=execution.status,
                attempt_count=execution.attempt_count,
                resolved=False,
                reason="The bounded post-recovery workflow attempt has already been used.",
            )

        if action_type.strip().upper() != "RETRY_WORKFLOW":
            return RecoveryRunResult(
                attempted=False,
                workflow_execution_id=execution.id,
                previous_status=previous_status,
                workflow_status=execution.status,
                attempt_count=execution.attempt_count,
                resolved=False,
                reason="No workflow rerun is modeled for this recovery action.",
            )

        if execution.status.casefold() != WorkflowStatus.FAILED.value:
            return RecoveryRunResult(
                attempted=False,
                workflow_execution_id=execution.id,
                previous_status=previous_status,
                workflow_status=execution.status,
                attempt_count=execution.attempt_count,
                resolved=False,
                reason="Workflow state is not eligible for a retry.",
            )

        now = datetime.now(timezone.utc)
        execution.attempt_count += 1
        execution.recovery_attempt_count += 1
        execution.completed_at = now
        execution.updated_at = now
        if execution.scenario == FailureScenario.INVENTORY_TIMEOUT.value:
            execution.status = WorkflowStatus.SUCCEEDED.value
            execution.last_error = None
            resolved = True
            reason = "The simulated inventory timeout cleared on the bounded retry."
        else:
            execution.status = WorkflowStatus.FAILED.value
            resolved = False
            reason = "The simulated workflow remained failed after the bounded retry."

        self.session.add(
            AuditEntryRow(
                incident_id=incident_id,
                event_type="workflow.recovery_attempt",
                actor="simulator",
                details=reason,
                event_data={
                    "workflow_execution_id": execution.id,
                    "scenario": execution.scenario,
                    "action_type": action_type.strip().upper(),
                    "previous_status": previous_status,
                    "new_status": execution.status,
                    "attempt_count": execution.attempt_count,
                    "resolved": resolved,
                    "simulated": True,
                },
                created_at=now,
            )
        )
        try:
            self.session.commit()
            self.session.refresh(execution)
        except Exception:
            self.session.rollback()
            raise

        return RecoveryRunResult(
            attempted=True,
            workflow_execution_id=execution.id,
            previous_status=previous_status,
            workflow_status=execution.status,
            attempt_count=execution.attempt_count,
            resolved=resolved,
            reason=reason,
        )
