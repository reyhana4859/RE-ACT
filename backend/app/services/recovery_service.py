"""Policy-gated simulated recovery actions and approval decisions."""

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, settings
from app.models.approval import Approval as ApprovalRow
from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.models.recovery_action import RecoveryAction as RecoveryActionRow
from app.schemas.entities import (
    Approval,
    ApprovalStatus,
    RecoveryAction,
    RecoveryActionEvaluation,
    RecoveryActionStatus,
    RiskLevel,
    SafetyDecision,
)
from app.services.safety_policy import (
    RETRY_WORKFLOW,
    RecoveryLimits,
    SafetyPolicyEngine,
)


def configured_limits(config: Settings = settings) -> RecoveryLimits:
    """Build validated runtime limits from application settings."""
    return RecoveryLimits(
        max_retries=config.max_recovery_retries,
        max_actions_per_incident=config.max_recovery_actions_per_incident,
        cooldown_seconds=config.recovery_cooldown_seconds,
    )


def simulate_action(action_type: str) -> str:
    """Return a local-only result; this function never calls an external system."""
    outcomes = {
        "RETRY_WORKFLOW": "Simulated workflow retry recorded; no workflow was contacted.",
        "RESTART_SIMULATED_SERVICE": "Simulated service restart recorded; no service was restarted.",
        "RESET_SIMULATED_CONNECTION": "Simulated connection reset recorded; no connection was changed.",
        "SKIP_INVALID_RECORD": "Simulated invalid-record skip recorded; no source data was changed.",
    }
    return outcomes[action_type]


class RecoveryActionService:
    """Apply policy decisions, persist audits, and run only simulated actions."""

    def __init__(
        self,
        session: Session,
        limits: RecoveryLimits | None = None,
        policy: SafetyPolicyEngine | None = None,
    ) -> None:
        self.session = session
        self.limits = limits or configured_limits()
        self.policy = policy or SafetyPolicyEngine()

    def evaluate(
        self,
        incident_id: str,
        action_type: str,
        *,
        execute_allowed: bool = True,
    ) -> RecoveryActionEvaluation:
        incident = self.session.get(IncidentRow, incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")

        now = datetime.now(timezone.utc)
        accepted = RecoveryActionRow.decision != SafetyDecision.BLOCKED.value
        action_count = self.session.scalar(
            select(func.count()).select_from(RecoveryActionRow).where(
                RecoveryActionRow.incident_id == incident_id, accepted
            )
        ) or 0
        retry_count = self.session.scalar(
            select(func.count()).select_from(RecoveryActionRow).where(
                RecoveryActionRow.incident_id == incident_id,
                RecoveryActionRow.action_type == RETRY_WORKFLOW,
                accepted,
            )
        ) or 0
        latest = self.session.scalars(
            select(RecoveryActionRow)
            .where(RecoveryActionRow.incident_id == incident_id, accepted)
            .order_by(RecoveryActionRow.created_at.desc(), RecoveryActionRow.id.desc())
            .limit(1)
        ).first()

        proposed = action_type.strip().upper()
        evaluation = self.policy.evaluate(
            action_type=proposed,
            incident_scenario=incident.scenario,
            retry_count=retry_count,
            action_count=action_count,
            last_action_at=latest.created_at if latest is not None else None,
            now=now,
            limits=self.limits,
        )
        should_execute = execute_allowed and evaluation.decision is SafetyDecision.ALLOWED
        status = {
            SafetyDecision.ALLOWED: (
                RecoveryActionStatus.SUCCEEDED if should_execute else RecoveryActionStatus.PENDING
            ),
            SafetyDecision.BLOCKED: RecoveryActionStatus.BLOCKED,
            SafetyDecision.PENDING_APPROVAL: RecoveryActionStatus.PENDING_APPROVAL,
        }[evaluation.decision]
        result = ""
        if evaluation.decision is SafetyDecision.ALLOWED:
            result = (
                simulate_action(proposed)
                if should_execute
                else "Recommendation passed safety policy; it was not executed in this phase."
            )
        elif evaluation.decision is SafetyDecision.PENDING_APPROVAL:
            result = "Waiting for human approval; action has not been executed."

        action = RecoveryActionRow(
            incident_id=incident_id,
            action_type=proposed,
            status=status.value,
            result=result,
            risk_level=evaluation.risk_level.value,
            decision=evaluation.decision.value,
            reason=evaluation.reason,
            created_at=now,
            executed_at=now if should_execute else None,
        )
        approval: ApprovalRow | None = None
        try:
            self.session.add(action)
            self.session.flush()
            if evaluation.decision is SafetyDecision.PENDING_APPROVAL:
                approval = ApprovalRow(
                    incident_id=incident_id,
                    recovery_action_id=action.id,
                    status=ApprovalStatus.PENDING.value,
                    requested_at=now,
                )
                self.session.add(approval)

            self._audit(
                incident_id=incident_id,
                event_type="safety.decision",
                actor="safety-policy",
                details=evaluation.reason,
                event_data={
                    "incident_id": incident_id,
                    "proposed_action": proposed,
                    "risk_level": evaluation.risk_level.value,
                    "decision": evaluation.decision.value,
                    "reason": evaluation.reason,
                    "timestamp": now.isoformat(),
                },
                created_at=now,
            )
            if should_execute:
                self._audit(
                    incident_id=incident_id,
                    event_type="recovery.simulated_execution",
                    actor="simulator",
                    details=result,
                    event_data={"recovery_action_id": action.id, "simulated": True},
                    created_at=now,
                )
            self.session.commit()
            self.session.refresh(action)
            if approval is not None:
                self.session.refresh(approval)
        except Exception:
            self.session.rollback()
            raise

        return RecoveryActionEvaluation(
            recovery_action=RecoveryAction.model_validate(action),
            approval=Approval.model_validate(approval) if approval is not None else None,
        )

    def decide_approval(
        self,
        approval_id: str,
        *,
        approve: bool,
        actor: str,
        note: str = "",
    ) -> tuple[Approval, RecoveryAction]:
        approval = self.session.get(ApprovalRow, approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail=f"Approval '{approval_id}' was not found.")
        if approval.status != ApprovalStatus.PENDING.value:
            raise HTTPException(
                status_code=409,
                detail=f"Approval has already been {approval.status} and cannot be decided again.",
            )
        action = self.session.get(RecoveryActionRow, approval.recovery_action_id)
        if action is None or action.status != RecoveryActionStatus.PENDING_APPROVAL.value:
            raise HTTPException(status_code=409, detail="Recovery action is not awaiting approval.")

        now = datetime.now(timezone.utc)
        next_status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        approval.status = next_status.value
        approval.decided_by = actor.strip()
        approval.decided_at = now
        approval.note = note.strip()
        action.status = (
            RecoveryActionStatus.SUCCEEDED.value if approve else RecoveryActionStatus.REJECTED.value
        )
        if approve:
            action.result = simulate_action(action.action_type)
            action.executed_at = now
        else:
            action.result = "Rejected by a human approver; action was not executed."

        try:
            self._audit(
                incident_id=approval.incident_id,
                event_type="approval.decided",
                actor=approval.decided_by,
                details=action.result,
                event_data={
                    "recovery_action_id": action.id,
                    "action_type": action.action_type,
                    "decision": next_status.value.upper(),
                    "decided_by": actor.strip(),
                    "decided_at": now.isoformat(),
                    "note": note.strip(),
                    "simulated": True,
                },
                created_at=now,
            )
            if approve:
                self._audit(
                    incident_id=approval.incident_id,
                    event_type="recovery.simulated_execution",
                    actor="simulator",
                    details=action.result,
                    event_data={"recovery_action_id": action.id, "simulated": True},
                    created_at=now,
                )
            self.session.commit()
            self.session.refresh(approval)
            self.session.refresh(action)
        except Exception:
            self.session.rollback()
            raise
        return Approval.model_validate(approval), RecoveryAction.model_validate(action)

    def _audit(
        self,
        *,
        incident_id: str,
        event_type: str,
        actor: str,
        details: str,
        event_data: dict,
        created_at: datetime,
    ) -> None:
        self.session.add(
            AuditEntryRow(
                incident_id=incident_id,
                event_type=event_type,
                actor=actor,
                details=details,
                event_data=event_data,
                created_at=created_at,
            )
        )
