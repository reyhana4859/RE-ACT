"""Coordinate detection, diagnosis, safe recovery, and state verification."""

import logging
from dataclasses import asdict
from typing import Any, Callable
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.approval import Approval as ApprovalRow
from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.models.orchestration_execution import OrchestrationExecution
from app.models.recovery_action import RecoveryAction as RecoveryActionRow
from app.models.workflow_execution import WorkflowExecution
from app.schemas.diagnosis import IncidentDiagnosis
from app.schemas.entities import (
    ApprovalStatus,
    IncidentStatus,
    RecoveryActionStatus,
)
from app.schemas.orchestration import (
    DetectionResult,
    EscalationInfo,
    OrchestrationHistoryResponse,
    OrchestrationResponse,
    OrchestrationStage,
    OrchestrationStatus,
)
from app.schemas.recovery import RecoveryRequest
from app.schemas.verification import VerificationStatus, WorkflowVerification
from app.services.gemini_diagnosis import GeminiDiagnosisService
from app.services.incident_investigator import IncidentInvestigator
from app.services.log_sanitizer import sanitize_text
from app.services.orchestration_state import (
    InvalidOrchestrationTransition,
    transition,
)
from app.services.recovery_manager import RecoveryManager
from app.services.recovery_service import configured_limits
from app.services.safety_policy import RecoveryLimits
from app.services.workflow_simulator import RecoveryRunResult, WorkflowSimulator
from app.services.workflow_verifier import WorkflowVerifier

logger = logging.getLogger(__name__)


class IncidentOrchestrator:
    """Run one bounded lifecycle for an existing simulated incident."""

    def __init__(
        self,
        session: Session,
        *,
        gemini: GeminiDiagnosisService,
        recovery_limits: RecoveryLimits | None = None,
        investigator: IncidentInvestigator | None = None,
        recovery_manager_factory: Callable[..., RecoveryManager] = RecoveryManager,
        workflow_simulator_factory: Callable[[Session], WorkflowSimulator] = WorkflowSimulator,
        verifier: WorkflowVerifier | None = None,
    ) -> None:
        self.session = session
        self.recovery_limits = recovery_limits or configured_limits()
        self.investigator = investigator or IncidentInvestigator(
            gemini,
            recovery_limits=self.recovery_limits,
        )
        self.recovery_manager_factory = recovery_manager_factory
        self.workflow_simulator_factory = workflow_simulator_factory
        self.verifier = verifier or WorkflowVerifier()

    def execute(
        self,
        incident_id: str,
        request: RecoveryRequest | None = None,
    ) -> OrchestrationResponse:
        """Start an orchestration, or resume only an approved pending run."""
        self._validate_incident_id(incident_id)
        incident = self.session.get(IncidentRow, incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")

        existing = self.session.scalar(
            select(OrchestrationExecution).where(
                OrchestrationExecution.incident_id == incident_id
            )
        )
        if existing is not None:
            if existing.status == OrchestrationStatus.ESCALATED.value and existing.approval_id:
                return self._resume_after_approval(existing, incident)
            raise HTTPException(
                status_code=409,
                detail="An orchestration execution already exists for this incident.",
            )

        execution = OrchestrationExecution(
            incident_id=incident_id,
            status=OrchestrationStatus.PENDING.value,
        )
        self.session.add(execution)
        try:
            self.session.commit()
            self.session.refresh(execution)
        except IntegrityError:
            self.session.rollback()
            raise HTTPException(
                status_code=409,
                detail="An orchestration execution already exists for this incident.",
            ) from None

        try:
            return self._run_new(execution, incident, request or RecoveryRequest())
        except HTTPException as exc:
            self.session.rollback()
            self._mark_failed(execution.id, incident_id, f"Orchestration stage returned HTTP {exc.status_code}.")
            raise
        except InvalidOrchestrationTransition as exc:
            self.session.rollback()
            self._mark_failed(execution.id, incident_id, "An invalid orchestration transition was rejected.")
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except Exception as exc:
            self.session.rollback()
            self._mark_failed(execution.id, incident_id, "Unexpected orchestration error.")
            logger.error("Orchestration failed (error_type=%s)", type(exc).__name__)
            raise HTTPException(
                status_code=500,
                detail="Orchestration could not be completed.",
            ) from None

    def get_status(self, incident_id: str) -> OrchestrationResponse:
        self._validate_incident_id(incident_id)
        execution = self.session.scalar(
            select(OrchestrationExecution).where(
                OrchestrationExecution.incident_id == incident_id
            )
        )
        if execution is None:
            raise HTTPException(
                status_code=404,
                detail=f"No orchestration execution exists for incident '{incident_id}'.",
            )
        return self._to_response(execution)

    def get_history(
        self,
        incident_id: str,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> OrchestrationHistoryResponse:
        self._validate_incident_id(incident_id)
        execution = self.session.scalar(
            select(OrchestrationExecution).where(
                OrchestrationExecution.incident_id == incident_id
            )
        )
        if execution is None:
            raise HTTPException(
                status_code=404,
                detail=f"No orchestration execution exists for incident '{incident_id}'.",
            )

        statement = (
            select(AuditEntryRow)
            .where(
                AuditEntryRow.incident_id == incident_id,
                AuditEntryRow.event_type == "orchestration.stage",
            )
            .order_by(AuditEntryRow.created_at, AuditEntryRow.id)
            .offset(offset)
            .limit(limit)
        )
        rows = self.session.scalars(statement).all()
        total = self.session.scalar(
            select(func.count())
            .select_from(AuditEntryRow)
            .where(
                AuditEntryRow.incident_id == incident_id,
                AuditEntryRow.event_type == "orchestration.stage",
            )
        ) or 0
        return OrchestrationHistoryResponse(
            incident_id=incident_id,
            execution_id=execution.id,
            items=[
                {
                    "id": row.id,
                    "stage": (row.event_data or {}).get("stage"),
                    "previous_status": (row.event_data or {}).get("previous_status"),
                    "new_status": (row.event_data or {}).get("new_status"),
                    "timestamp": row.created_at.isoformat(),
                    "reason": (row.event_data or {}).get("reason"),
                    "stage_result": (row.event_data or {}).get("stage_result", {}),
                }
                for row in rows
            ],
            total=total,
        )

    def _run_new(
        self,
        execution: OrchestrationExecution,
        incident: IncidentRow,
        request: RecoveryRequest,
    ) -> OrchestrationResponse:
        detection = self._detect(incident)
        execution.detection_result = detection.model_dump(mode="json")
        if not detection.eligible:
            execution.final_incident_status = incident.status
            transition(
                self.session,
                execution,
                OrchestrationStatus.FAILED,
                stage=OrchestrationStage.DETECT,
                reason=detection.reason,
                stage_result=detection.model_dump(mode="json"),
            )
            self.session.commit()
            return self._to_response(execution)

        incident.status = IncidentStatus.INVESTIGATING.value
        transition(
            self.session,
            execution,
            OrchestrationStatus.DETECTED,
            stage=OrchestrationStage.DETECT,
            stage_result=detection.model_dump(mode="json"),
        )
        self.session.commit()

        diagnosis = self.investigator.diagnose_for_orchestration(
            self.session,
            incident.id,
        )
        execution.diagnosis_result = diagnosis.model_dump(mode="json")
        transition(
            self.session,
            execution,
            OrchestrationStatus.DIAGNOSED,
            stage=OrchestrationStage.DIAGNOSE,
            stage_result={
                "failure_category": diagnosis.failure_category.value,
                "confidence_score": diagnosis.confidence_score,
                "provider": diagnosis.provider.value,
            },
        )
        self.session.commit()

        if (
            diagnosis.failure_category.value == "UNKNOWN"
            or diagnosis.confidence_score < 70
        ):
            reason = "Diagnosis is inconclusive; automatic recovery was not attempted."
            execution.final_incident_status = incident.status
            transition(
                self.session,
                execution,
                OrchestrationStatus.ESCALATED,
                stage=OrchestrationStage.DIAGNOSE,
                reason=reason,
                stage_result={
                    "failure_category": diagnosis.failure_category.value,
                    "confidence_score": diagnosis.confidence_score,
                },
            )
            self.session.commit()
            return self._to_response(execution)

        transition(
            self.session,
            execution,
            OrchestrationStatus.RECOVERING,
            stage=OrchestrationStage.RECOVER,
            stage_result={"selected_by": "Phase 5 RecoveryManager"},
        )
        self.session.commit()

        manager = self.recovery_manager_factory(
            self.session,
            limits=self.recovery_limits,
        )
        recovery_result = manager.recover(
            incident,
            input_data=request.input_data,
            workflow_state=request.workflow_state,
        )
        safe_result = self._safe_recovery_result(recovery_result)
        execution.recovery_result = safe_result
        execution.selected_recovery_action = recovery_result.get("action_type")
        approval = recovery_result.get("approval")
        if isinstance(approval, dict):
            execution.approval_id = approval.get("id")

        if recovery_result.get("escalation_required"):
            reason = self._recovery_escalation_reason(recovery_result)
            execution.final_incident_status = incident.status
            transition(
                self.session,
                execution,
                OrchestrationStatus.ESCALATED,
                stage=OrchestrationStage.RECOVER,
                reason=reason,
                stage_result=safe_result,
            )
            self.session.commit()
            return self._to_response(execution)

        action_type = recovery_result.get("action_type")
        if recovery_result.get("status") != RecoveryActionStatus.SUCCEEDED.value or not action_type:
            reason = "Recovery did not complete successfully; human review is required."
            execution.final_incident_status = incident.status
            transition(
                self.session,
                execution,
                OrchestrationStatus.ESCALATED,
                stage=OrchestrationStage.RECOVER,
                reason=reason,
                stage_result=safe_result,
            )
            self.session.commit()
            return self._to_response(execution)

        transition(
            self.session,
            execution,
            OrchestrationStatus.VERIFYING,
            stage=OrchestrationStage.RECOVER,
            stage_result=safe_result,
        )
        self.session.commit()
        return self._verify_execution(execution, incident, action_type)

    def _resume_after_approval(
        self,
        execution: OrchestrationExecution,
        incident: IncidentRow,
    ) -> OrchestrationResponse:
        approval = self.session.get(ApprovalRow, execution.approval_id)
        if approval is None:
            raise HTTPException(status_code=409, detail="The recorded approval no longer exists.")
        if approval.status == ApprovalStatus.PENDING.value:
            return self._to_response(execution)
        if approval.status == ApprovalStatus.REJECTED.value:
            incident.status = IncidentStatus.OPEN.value
            execution.final_incident_status = incident.status
            recovery_result = execution.recovery_result or {}
            recovery_result["approval"] = {"id": approval.id, "status": approval.status}
            recovery_result["status"] = RecoveryActionStatus.REJECTED.value
            execution.recovery_result = recovery_result
            reason = "The human approver rejected the recovery action."
            transition(
                self.session,
                execution,
                OrchestrationStatus.FAILED,
                stage=OrchestrationStage.RECOVER,
                reason=reason,
                stage_result={"approval_id": approval.id, "approval_status": approval.status},
            )
            self.session.commit()
            return self._to_response(execution)

        action = self.session.get(RecoveryActionRow, approval.recovery_action_id)
        if action is None or action.status != RecoveryActionStatus.SUCCEEDED.value:
            raise HTTPException(
                status_code=409,
                detail="The approved recovery action has not completed successfully.",
            )

        incident.status = IncidentStatus.INVESTIGATING.value
        execution.selected_recovery_action = action.action_type
        recovery_result = execution.recovery_result or {}
        recovery_result["approval"] = {"id": approval.id, "status": approval.status}
        recovery_result["status"] = action.status
        recovery_result["result"] = sanitize_text(action.result or "")
        execution.recovery_result = recovery_result
        transition(
            self.session,
            execution,
            OrchestrationStatus.VERIFYING,
            stage=OrchestrationStage.VERIFY,
            stage_result={"approval_id": approval.id, "approval_status": approval.status},
        )
        self.session.commit()
        return self._verify_execution(execution, incident, action.action_type)

    def _verify_execution(
        self,
        execution: OrchestrationExecution,
        incident: IncidentRow,
        action_type: str,
    ) -> OrchestrationResponse:
        run_result: RecoveryRunResult = self.workflow_simulator_factory(
            self.session
        ).run_after_recovery(incident.id, action_type)
        prior_recovery_result = execution.recovery_result or {}
        execution.recovery_result = {
            **prior_recovery_result,
            "workflow_run": asdict(run_result),
        }
        verification = self.verifier.verify(self.session, incident.id)
        execution.verification_result = verification.model_dump(mode="json")

        if verification.verified:
            incident.status = IncidentStatus.RESOLVED.value
            execution.final_incident_status = incident.status
            target = OrchestrationStatus.RESOLVED
            reason = "The persisted workflow state confirms the failure is resolved."
        elif verification.status is VerificationStatus.INCONCLUSIVE:
            incident.status = IncidentStatus.INVESTIGATING.value
            execution.final_incident_status = incident.status
            target = OrchestrationStatus.ESCALATED
            reason = verification.reason
        else:
            incident.status = IncidentStatus.OPEN.value
            execution.final_incident_status = incident.status
            target = OrchestrationStatus.FAILED
            reason = verification.reason

        transition(
            self.session,
            execution,
            target,
            stage=OrchestrationStage.VERIFY,
            reason=reason,
            stage_result=verification.model_dump(mode="json"),
        )
        self.session.commit()
        return self._to_response(execution)

    def _detect(self, incident: IncidentRow) -> DetectionResult:
        failed_event = self.session.scalars(
            select(AuditEntryRow)
            .where(
                AuditEntryRow.incident_id == incident.id,
                AuditEntryRow.event_type == "workflow.failed",
            )
            .order_by(AuditEntryRow.created_at.desc(), AuditEntryRow.id.desc())
            .limit(1)
        ).first()
        workflow_execution = self.session.scalars(
            select(WorkflowExecution)
            .where(WorkflowExecution.incident_id == incident.id)
            .order_by(WorkflowExecution.completed_at.desc(), WorkflowExecution.id.desc())
            .limit(1)
        ).first()
        detected = failed_event is not None
        eligible_status = incident.status in {
            IncidentStatus.OPEN.value,
            IncidentStatus.INVESTIGATING.value,
        }
        eligible_workflow = (
            workflow_execution is not None
            and workflow_execution.status.casefold() == "failed"
        )
        eligible = detected and eligible_status and eligible_workflow
        if not detected:
            reason = "No persisted workflow.failed detection event exists for this incident."
        elif not eligible_status:
            reason = f"Incident status '{incident.status}' is not eligible for orchestration."
        elif not eligible_workflow:
            reason = "The persisted workflow state is missing or is not failed."
        else:
            reason = "An eligible simulated workflow failure was detected."

        result = DetectionResult(
            detected=detected,
            eligible=eligible,
            reason=reason,
            event_id=failed_event.id if failed_event is not None else None,
            workflow_execution_id=(
                workflow_execution.id if workflow_execution is not None else None
            ),
        )
        return result

    @staticmethod
    def _safe_recovery_result(result: dict[str, Any]) -> dict[str, Any]:
        safe: dict[str, Any] = {}
        for key in (
            "incident_id",
            "action_type",
            "status",
            "decision",
            "attempts",
            "escalation_required",
        ):
            if key in result:
                safe[key] = result[key]
        for key in ("reason", "result", "failure_reason"):
            value = result.get(key)
            if isinstance(value, str):
                safe[key] = sanitize_text(value)
        approval = result.get("approval")
        if isinstance(approval, dict):
            safe["approval"] = {
                key: approval[key]
                for key in ("id", "status")
                if key in approval
            }
        preview = result.get("tool_preview")
        if isinstance(preview, dict):
            safe["tool_preview"] = {
                key: preview[key]
                for key in ("tool", "preview_only", "success")
                if key in preview
            }
        return safe

    @staticmethod
    def _recovery_escalation_reason(result: dict[str, Any]) -> str:
        reason = result.get("reason") or result.get("failure_reason")
        if isinstance(reason, str) and reason.strip():
            return sanitize_text(reason)
        approval = result.get("approval")
        if isinstance(approval, dict) and approval.get("status") == ApprovalStatus.PENDING.value:
            return "Recovery requires human approval before the workflow can be verified."
        return "Recovery was blocked or unsuccessful; human review is required."

    def _mark_failed(self, execution_id: str, incident_id: str, reason: str) -> None:
        self.session.rollback()
        execution = self.session.get(OrchestrationExecution, execution_id)
        incident = self.session.get(IncidentRow, incident_id)
        if execution is None or execution.status in {
            OrchestrationStatus.RESOLVED.value,
            OrchestrationStatus.FAILED.value,
        }:
            return
        if incident is not None and incident.status == IncidentStatus.INVESTIGATING.value:
            incident.status = IncidentStatus.OPEN.value
        execution.final_incident_status = incident.status if incident is not None else None
        stage = {
            OrchestrationStatus.PENDING.value: OrchestrationStage.DETECT,
            OrchestrationStatus.DETECTED.value: OrchestrationStage.DIAGNOSE,
            OrchestrationStatus.DIAGNOSED.value: OrchestrationStage.RECOVER,
            OrchestrationStatus.RECOVERING.value: OrchestrationStage.RECOVER,
            OrchestrationStatus.VERIFYING.value: OrchestrationStage.VERIFY,
            OrchestrationStatus.ESCALATED.value: OrchestrationStage.RECOVER,
        }.get(execution.status, OrchestrationStage.DETECT)
        try:
            transition(
                self.session,
                execution,
                OrchestrationStatus.FAILED,
                stage=stage,
                reason=reason,
            )
            self.session.commit()
        except Exception:
            self.session.rollback()

    @staticmethod
    def _to_response(execution: OrchestrationExecution) -> OrchestrationResponse:
        detection = (
            DetectionResult.model_validate(execution.detection_result)
            if execution.detection_result
            else None
        )
        diagnosis = (
            IncidentDiagnosis.model_validate(execution.diagnosis_result)
            if execution.diagnosis_result
            else None
        )
        verification = (
            WorkflowVerification.model_validate(execution.verification_result)
            if execution.verification_result
            else None
        )
        escalation = None
        if execution.escalation_reason or execution.approval_id:
            escalation = EscalationInfo(
                required=True,
                reason=execution.escalation_reason,
                approval_id=execution.approval_id,
            )
        final_status = (
            IncidentStatus(execution.final_incident_status)
            if execution.final_incident_status
            else None
        )
        return OrchestrationResponse(
            incident_id=execution.incident_id,
            execution_id=execution.id,
            status=OrchestrationStatus(execution.status),
            detection_result=detection,
            diagnosis_result=diagnosis,
            selected_recovery_action=execution.selected_recovery_action,
            recovery_execution_result=execution.recovery_result,
            verification_result=verification,
            final_incident_status=final_status,
            escalation=escalation,
        )

    @staticmethod
    def _validate_incident_id(incident_id: str) -> None:
        try:
            UUID(incident_id)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail="incident_id must be a valid UUID.",
            ) from None
