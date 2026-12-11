"""Run the complete simulated workflow recovery pipeline."""

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.models.workflow_execution import WorkflowExecution
from app.schemas.diagnosis import DiagnosisResponse
from app.schemas.entities import (
    AuditEntry,
    Incident,
    IncidentStatus,
    RecoveryActionStatus,
    WorkflowStatus,
)
from app.schemas.orchestration import (
    VerificationResult,
    VerificationStatus,
    WorkflowOrchestrationRequest,
    WorkflowOrchestrationResponse,
)
from app.services.gemini_diagnosis import GeminiDiagnosisService
from app.services.incident_investigator import IncidentInvestigator
from app.services.recovery_manager import RecoveryManager
from app.services.safety_policy import RecoveryLimits
from app.services.workflow_simulator import WorkflowSimulator
from app.services.workflow_verifier import WorkflowVerifier


class WorkflowOrchestrator:
    """Coordinate detection, diagnosis, recovery, and persisted verification."""

    def __init__(
        self,
        session: Session,
        *,
        diagnosis_service: GeminiDiagnosisService,
        recovery_limits: RecoveryLimits,
    ) -> None:
        self.session = session
        self.diagnosis_service = diagnosis_service
        self.recovery_limits = recovery_limits

    def run(
        self,
        request: WorkflowOrchestrationRequest,
    ) -> WorkflowOrchestrationResponse:
        # Detect: the existing simulator creates a failure, incident, and source audit trail.
        simulation = WorkflowSimulator(self.session).simulate(request)
        incident_id = simulation.incident.id
        self._audit_stage(
            incident_id,
            "orchestration.detected",
            "orchestrator",
            "The simulated workflow failure was detected.",
            {
                "scenario": request.scenario.value,
                "workflow_id": simulation.workflow.id,
                "workflow_name": simulation.workflow.name,
                "simulated": True,
            },
        )

        # Diagnose: reuse the configured Gemini/rule-based Phase 4 investigator.
        diagnosis_response: DiagnosisResponse = IncidentInvestigator(
            self.diagnosis_service,
            recovery_limits=self.recovery_limits,
        ).investigate(self.session, incident_id)
        diagnosis = diagnosis_response.diagnosis
        safety_evaluation = diagnosis_response.recommendation_safety
        self._audit_stage(
            incident_id,
            "orchestration.diagnosed",
            "orchestrator",
            "The incident diagnosis and recovery recommendation were recorded.",
            {
                "failure_category": diagnosis.failure_category.value,
                "provider": diagnosis.provider.value,
                "confidence_score": diagnosis.confidence_score,
                "recovery_action_id": safety_evaluation.recovery_action.id,
                "simulated": True,
            },
        )

        incident_row = self.session.get(IncidentRow, incident_id)
        if incident_row is None:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")

        # Recover: pass Phase 4's existing policy result so the same recovery
        # proposal is not counted or safety-checked twice.
        workflow_state = (
            request.workflow_state
            if request.workflow_state is not None
            else simulation.workflow.model_dump(mode="json")
        )
        recovery = RecoveryManager(
            self.session,
            limits=self.recovery_limits,
        ).recover(
            incident_row,
            input_data=request.input_data,
            workflow_state=workflow_state,
            evaluation=safety_evaluation,
        )
        recovery_action_id = safety_evaluation.recovery_action.id
        self._audit_stage(
            incident_id,
            "orchestration.recovery_finished",
            "orchestrator",
            "The recovery step finished or was left for human review.",
            {
                "recovery_action_id": recovery_action_id,
                "status": recovery.get("status"),
                "decision": recovery.get("decision"),
                "simulated": True,
            },
        )

        # Verify: only resolve an incident after the action row and execution
        # audit record both confirm success.
        workflow = simulation.workflow
        if recovery.get("status") == RecoveryActionStatus.SUCCEEDED.value:
            WorkflowSimulator(self.session).run_after_recovery(
                incident_id,
                recovery.get("action_type") or "",
            )
            workflow_execution = self.session.get(WorkflowExecution, workflow.id)
            if workflow_execution is not None:
                workflow = workflow.model_copy(
                    update={
                        "status": WorkflowStatus(workflow_execution.status),
                        "attempt_count": workflow_execution.attempt_count,
                        "completed_at": workflow_execution.completed_at,
                    }
                )
        verification = self._verify(incident_id, recovery_action_id)
        incident_row = self.session.get(IncidentRow, incident_id)
        if incident_row is None:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")

        audit_rows = self.session.scalars(
            select(AuditEntryRow)
            .where(AuditEntryRow.incident_id == incident_id)
            .order_by(AuditEntryRow.created_at, AuditEntryRow.id)
        ).all()
        return WorkflowOrchestrationResponse(
            workflow=workflow,
            incident=Incident.model_validate(incident_row),
            diagnosis=diagnosis,
            recovery=recovery,
            verification=verification,
            audit_entries=[AuditEntry.model_validate(row) for row in audit_rows],
        )

    def _verify(self, incident_id: str, action_id: str) -> VerificationResult:
        return WorkflowVerifier().verify_recovery(
            self.session,
            incident_id,
            action_id,
        )

    def _audit_stage(
        self,
        incident_id: str,
        event_type: str,
        actor: str,
        details: str,
        event_data: dict[str, Any],
    ) -> None:
        self.session.add(
            AuditEntryRow(
                incident_id=incident_id,
                event_type=event_type,
                actor=actor,
                details=details,
                event_data=event_data,
                created_at=datetime.now(timezone.utc),
            )
        )
        self.session.commit()
