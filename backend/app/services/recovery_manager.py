"""Coordinates safe, simulated Phase 5 recovery operations."""

from datetime import datetime, timezone
from typing import Any

from app.models.audit_entry import AuditEntry
from app.models.incident import Incident
from app.models.recovery_action import RecoveryAction
from app.schemas.entities import RecoveryActionEvaluation, RecoveryActionStatus
from app.services.input_correction_tool import InputCorrectionTool
from app.services.recovery_service import RecoveryActionService, simulate_action
from app.services.retry_tool import RetryTool
from app.services.safety_policy import RecoveryLimits
from app.services.service_timeout_tool import ServiceTimeoutTool
from app.services.workflow_reset_tool import WorkflowResetTool


RECOVERY_ACTIONS = {
    "TIMEOUT": "RETRY_WORKFLOW",
    "AUTHENTICATION": "RESET_SIMULATED_CONNECTION",
    "RATE_LIMIT": "RETRY_WORKFLOW",
    "INVALID_DATA": "SKIP_INVALID_RECORD",
    "DEPENDENCY_FAILURE": "RESTART_SIMULATED_SERVICE",
}

LEGACY_CATEGORIES = {
    "SERVICE_TIMEOUT": "TIMEOUT",
    "INVALID_INPUT": "INVALID_DATA",
    "REPEATED_FAILURE": "RATE_LIMIT",
}


class RecoveryManager:
    """Selects, validates, previews, executes, and audits recovery operations."""

    def __init__(
        self,
        session,
        *,
        limits: RecoveryLimits | None = None,
        retry_tool: RetryTool | None = None,
        timeout_tool: ServiceTimeoutTool | None = None,
        input_correction_tool: InputCorrectionTool | None = None,
        workflow_reset_tool: WorkflowResetTool | None = None,
    ):
        self.session = session
        self.recovery_service = RecoveryActionService(session, limits=limits)
        self.retry_tool = retry_tool or RetryTool()
        self.timeout_tool = timeout_tool or ServiceTimeoutTool()
        self.input_correction_tool = input_correction_tool or InputCorrectionTool()
        self.workflow_reset_tool = workflow_reset_tool or WorkflowResetTool()

    def recover(
        self,
        incident: Incident,
        *,
        input_data: dict[str, Any] | None = None,
        workflow_state: dict[str, Any] | None = None,
        evaluation: RecoveryActionEvaluation | None = None,
    ) -> dict[str, Any]:
        diagnosis = incident.diagnosis or {}
        raw_category = diagnosis.get("failure_category") or diagnosis.get("category", "")
        raw_category = getattr(raw_category, "value", raw_category)
        category = str(raw_category).upper()
        category = LEGACY_CATEGORIES.get(category, category)

        action_type = RECOVERY_ACTIONS.get(category)
        if (
            category == "DEPENDENCY_FAILURE"
            and incident.scenario == "repeated_failure"
            and diagnosis.get("recommended_action") == "RETRY_WORKFLOW"
        ):
            # Phase 3 allowlists a bounded retry for this known simulated scenario.
            action_type = "RETRY_WORKFLOW"
        if not action_type:
            return self._escalated(
                incident,
                "No supported automatic recovery for this diagnosis.",
            )

        if category == "DEPENDENCY_FAILURE" and workflow_state is None:
            return self._escalated(
                incident,
                "Workflow state is required to preview a reset.",
                action_type=action_type,
            )

        # Run the safety policy before any recovery tool.
        if evaluation is None:
            evaluation = self.recovery_service.evaluate(
                incident.id,
                action_type,
                execute_allowed=False,
            )
        elif evaluation.recovery_action.action_type != action_type:
            return self._escalated(
                incident,
                "Diagnosis safety evaluation does not match the selected recovery action.",
                action_type=action_type,
                decision=evaluation.recovery_action.decision.value,
            )
        action_data = evaluation.recovery_action
        action = self.session.get(RecoveryAction, action_data.id)

        if action is None:
            raise RuntimeError("Recovery action could not be retrieved.")

        approval = (
            evaluation.approval.model_dump(mode="json")
            if evaluation.approval
            else None
        )

        if action.decision == "BLOCKED":
            return {
                "incident_id": incident.id,
                "recovery_action_id": action.id,
                "action_type": action_type,
                "status": action.status,
                "decision": action.decision,
                "reason": action.reason,
                "escalation_required": True,
                "approval": approval,
            }

        if category == "INVALID_DATA" and input_data is None:
            return {
                "incident_id": incident.id,
                "recovery_action_id": action.id,
                "action_type": action_type,
                "status": action.status,
                "decision": action.decision,
                "reason": (
                    "Input data was not supplied, so no correction preview was generated. "
                    "Human review is required before the simulated invalid record can be skipped."
                ),
                "escalation_required": True,
                "approval": approval,
            }

        # These tools only produce previews. They do not change stored data or
        # workflow state, so the proposed action can still await approval.
        if category == "INVALID_DATA":
            outcome = self.input_correction_tool.execute(input_data or {})
            preview = {
                "tool": "input_correction",
                "preview_only": True,
                "success": outcome.success,
                "corrected_data": outcome.corrected_data,
                "corrections": outcome.corrections,
                "errors": outcome.errors,
            }
            self._audit_preview(
                incident,
                action_type,
                recovery_action_id=action.id,
                details="Input correction preview generated; input was not modified.",
                event_data={
                    "tool": "input_correction",
                    "preview_only": True,
                    "success": outcome.success,
                    "corrections": outcome.corrections,
                    "errors": outcome.errors,
                    "input_fields": sorted((input_data or {}).keys()),
                    "simulated": True,
                },
            )
            return self._preview_response(action, approval, preview)

        if category == "DEPENDENCY_FAILURE" and action_type != "RETRY_WORKFLOW":
            outcome = self.workflow_reset_tool.execute(workflow_state or {})
            preview = {
                "tool": "workflow_reset",
                "preview_only": True,
                "success": outcome.success,
                "previous_state": outcome.previous_state,
                "reset_state": outcome.reset_state,
                "message": outcome.message,
            }
            previous = outcome.previous_state or {}
            reset = outcome.reset_state or {}
            self._audit_preview(
                incident,
                action_type,
                recovery_action_id=action.id,
                details="Workflow reset preview generated; workflow state was not modified.",
                event_data={
                    "tool": "workflow_reset",
                    "preview_only": True,
                    "success": outcome.success,
                    "previous_status": previous.get("status"),
                    "reset_status": reset.get("status"),
                    "previous_attempt_count": previous.get("attempt_count"),
                    "reset_attempt_count": reset.get("attempt_count"),
                    "state_fields": sorted(previous.keys()),
                    "simulated": True,
                },
            )
            return self._preview_response(action, approval, preview)

        if diagnosis.get("requires_human_review", False):
            return {
                "incident_id": incident.id,
                "recovery_action_id": action.id,
                "action_type": action_type,
                "status": action.status,
                "decision": action.decision,
                "reason": "Diagnosis requires human review.",
                "escalation_required": True,
                "approval": approval,
            }

        # Never execute an action that is blocked or awaiting approval.
        if action.decision != "ALLOWED":
            return {
                "incident_id": incident.id,
                "recovery_action_id": action.id,
                "action_type": action_type,
                "status": action.status,
                "decision": action.decision,
                "reason": action.reason,
                "escalation_required": True,
                "approval": approval,
            }

        if category == "TIMEOUT":
            outcome = self.timeout_tool.execute(
                lambda: simulate_action(action_type)
            )
        elif category == "RATE_LIMIT" or action_type == "RETRY_WORKFLOW":
            outcome = self.retry_tool.execute(
                lambda: simulate_action(action_type)
            )
        else:
            return self._escalated(
                incident,
                "No Phase 5 execution tool supports this action yet.",
                action_type=action_type,
                decision=action.decision,
                approval=approval,
            )

        return self._record_execution(
            incident=incident,
            action=action,
            action_type=action_type,
            attempts=outcome.attempts,
            success=outcome.success,
            result=outcome.result,
            failure_reason=outcome.failure_reason,
        )

    def _record_execution(
        self,
        *,
        incident: Incident,
        action: RecoveryAction,
        action_type: str,
        attempts: int,
        success: bool,
        result: str,
        failure_reason: str | None,
    ) -> dict[str, Any]:
        previous_status = action.status
        action.status = (
            RecoveryActionStatus.SUCCEEDED.value
            if success
            else RecoveryActionStatus.FAILED.value
        )
        action.result = result
        action.executed_at = datetime.now(timezone.utc)

        if not success:
            action.reason = failure_reason or "Recovery operation failed."

        self.session.add(
            AuditEntry(
                incident_id=incident.id,
                event_type="recovery.phase5_execution",
                actor="recovery-manager",
                details=result,
                event_data={
                    "recovery_action_id": action.id,
                    "action_type": action_type,
                    "attempts": attempts,
                    "previous_status": previous_status,
                    "new_status": action.status,
                    "result": result,
                    "failure_reason": failure_reason,
                    "simulated": True,
                },
                created_at=datetime.now(timezone.utc),
            )
        )
        self.session.commit()
        self.session.refresh(action)

        return {
            "incident_id": incident.id,
            "recovery_action_id": action.id,
            "action_type": action_type,
            "status": action.status,
            "attempts": attempts,
            "result": result,
            "failure_reason": failure_reason,
            "escalation_required": not success,
        }

    def _audit_preview(
        self,
        incident: Incident,
        action_type: str,
        *,
        recovery_action_id: str,
        details: str,
        event_data: dict[str, Any],
    ) -> None:
        event_data["action_type"] = action_type
        event_data["recovery_action_id"] = recovery_action_id
        self.session.add(
            AuditEntry(
                incident_id=incident.id,
                event_type="recovery.phase5_preview",
                actor="recovery-manager",
                details=details,
                event_data=event_data,
                created_at=datetime.now(timezone.utc),
            )
        )
        self.session.commit()

    @staticmethod
    def _preview_response(
        action: RecoveryAction,
        approval: dict[str, Any] | None,
        preview: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "incident_id": action.incident_id,
            "recovery_action_id": action.id,
            "action_type": action.action_type,
            "status": action.status,
            "decision": action.decision,
            "reason": action.reason,
            "tool_preview": preview,
            "escalation_required": True,
            "approval": approval,
        }

    @staticmethod
    def _escalated(
        incident: Incident,
        reason: str,
        *,
        action_type: str | None = None,
        decision: str | None = None,
        approval: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "incident_id": incident.id,
            "action_type": action_type,
            "status": "ESCALATED",
            "decision": decision,
            "reason": reason,
            "escalation_required": True,
            "approval": approval,
        }
