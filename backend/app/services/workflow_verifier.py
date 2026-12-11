"""Verify recovery by reading persisted simulated workflow state."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.models.recovery_action import RecoveryAction
from app.models.workflow_execution import WorkflowExecution
from app.schemas.entities import IncidentStatus, RecoveryActionStatus
from app.schemas.orchestration import (
    VerificationResult as LegacyVerificationResult,
    VerificationStatus as LegacyVerificationStatus,
)
from app.schemas.verification import (
    VerificationStatus,
    WorkflowVerification,
)


class WorkflowVerifier:
    """Check saved workflow state independently of the recovery API response."""

    def verify(self, session: Session, incident_id: str) -> WorkflowVerification:
        execution = session.scalars(
            select(WorkflowExecution)
            .where(WorkflowExecution.incident_id == incident_id)
            .order_by(WorkflowExecution.completed_at.desc(), WorkflowExecution.id.desc())
            .limit(1)
        ).first()
        checked_at = datetime.now(timezone.utc)
        if execution is None:
            return WorkflowVerification(
                incident_id=incident_id,
                workflow_execution_id=None,
                status=VerificationStatus.INCONCLUSIVE,
                workflow_status=None,
                attempt_count=None,
                verified=False,
                reason="No persisted simulated workflow state is available to verify.",
                checked_at=checked_at,
            )

        workflow_status = execution.status.strip().casefold()
        has_last_error = bool((execution.last_error or "").strip())
        if workflow_status == "succeeded" and not has_last_error:
            status = VerificationStatus.VERIFIED
            verified = True
            reason = "Persisted workflow state is succeeded with no recorded failure."
        elif workflow_status == "failed":
            status = VerificationStatus.FAILED
            verified = False
            reason = "Persisted workflow state still records a failure."
        else:
            status = VerificationStatus.INCONCLUSIVE
            verified = False
            reason = "Persisted workflow state is incomplete or inconsistent."

        return WorkflowVerification(
            incident_id=incident_id,
            workflow_execution_id=execution.id,
            status=status,
            workflow_status=execution.status,
            attempt_count=execution.attempt_count,
            verified=verified,
            reason=reason,
            checked_at=checked_at,
        )

    def verify_recovery(
        self,
        session: Session,
        incident_id: str,
        action_id: str,
    ) -> LegacyVerificationResult:
        workflow = self.verify(session, incident_id)
        action = session.get(RecoveryAction, action_id)
        action_events = session.scalars(
            select(AuditEntryRow).where(
                AuditEntryRow.incident_id == incident_id,
                AuditEntryRow.event_type.in_(
                    ["recovery.phase5_execution", "recovery.phase5_preview"]
                ),
            )
        ).all()
        matching = [
            event
            for event in action_events
            if (event.event_data or {}).get("recovery_action_id") == action_id
        ]
        audit_confirmed = bool(matching)
        execution_confirmed = any(
            event.event_type == "recovery.phase5_execution"
            for event in matching
        )

        if action is None:
            status = LegacyVerificationStatus.FAILED
            verified = False
            action_status = None
            reason = "The recovery action record could not be found."
        elif action.status in {
            RecoveryActionStatus.PENDING.value,
            RecoveryActionStatus.PENDING_APPROVAL.value,
        }:
            status = LegacyVerificationStatus.AWAITING_APPROVAL
            verified = False
            action_status = action.status
            reason = "Recovery is awaiting human review or approval."
        elif action.status == RecoveryActionStatus.SUCCEEDED.value:
            verified = (
                action.executed_at is not None
                and execution_confirmed
                and workflow.verified
            )
            status = (
                LegacyVerificationStatus.VERIFIED
                if verified
                else LegacyVerificationStatus.FAILED
            )
            action_status = action.status
            reason = (
                "Recovery and persisted workflow state both confirm success."
                if verified
                else workflow.reason
                if not workflow.verified
                else "The recovery execution audit does not confirm success."
            )
        else:
            status = LegacyVerificationStatus.FAILED
            verified = False
            action_status = action.status
            reason = action.reason or f"Recovery ended with status '{action.status}'."

        incident = session.get(IncidentRow, incident_id)
        if incident is not None and verified:
            incident.status = IncidentStatus.RESOLVED.value
        incident_status = incident.status if incident is not None else "unknown"
        result = LegacyVerificationResult(
            status=status,
            verified=verified,
            reason=reason,
            recovery_action_id=action_id,
            recovery_action_status=action_status,
            audit_confirmed=audit_confirmed,
            workflow_status=workflow.workflow_status or "unknown",
            workflow_state_confirmed=workflow.verified,
            incident_status=incident_status,
        )
        session.add(
            AuditEntryRow(
                incident_id=incident_id,
                event_type="orchestration.verified",
                actor="orchestrator",
                details=reason,
                event_data={
                    "recovery_action_id": action_id,
                    "verification_status": status.value,
                    "verified": verified,
                    "audit_confirmed": audit_confirmed,
                    "workflow_status": workflow.workflow_status,
                    "workflow_state_confirmed": workflow.verified,
                    "incident_status": incident_status,
                    "simulated": True,
                },
            )
        )
        session.commit()
        return result
