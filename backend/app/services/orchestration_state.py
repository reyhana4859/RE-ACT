"""Validate orchestrator lifecycle transitions and add stage audit events."""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_entry import AuditEntry
from app.models.orchestration_execution import OrchestrationExecution
from app.schemas.orchestration import OrchestrationStage, OrchestrationStatus


ALLOWED_TRANSITIONS: dict[OrchestrationStatus, frozenset[OrchestrationStatus]] = {
    OrchestrationStatus.PENDING: frozenset(
        {OrchestrationStatus.DETECTED, OrchestrationStatus.FAILED, OrchestrationStatus.ESCALATED}
    ),
    OrchestrationStatus.DETECTED: frozenset(
        {OrchestrationStatus.DIAGNOSED, OrchestrationStatus.FAILED, OrchestrationStatus.ESCALATED}
    ),
    OrchestrationStatus.DIAGNOSED: frozenset(
        {OrchestrationStatus.RECOVERING, OrchestrationStatus.FAILED, OrchestrationStatus.ESCALATED}
    ),
    OrchestrationStatus.RECOVERING: frozenset(
        {OrchestrationStatus.VERIFYING, OrchestrationStatus.FAILED, OrchestrationStatus.ESCALATED}
    ),
    OrchestrationStatus.VERIFYING: frozenset(
        {OrchestrationStatus.RESOLVED, OrchestrationStatus.FAILED, OrchestrationStatus.ESCALATED}
    ),
    # An explicit approval may resume an escalated run at verification; it does not
    # repeat diagnosis or recovery automatically.
    OrchestrationStatus.ESCALATED: frozenset(
        {OrchestrationStatus.VERIFYING, OrchestrationStatus.FAILED}
    ),
    OrchestrationStatus.RESOLVED: frozenset(),
    OrchestrationStatus.FAILED: frozenset(),
}


class InvalidOrchestrationTransition(ValueError):
    """Raised when a lifecycle state change is not allowed."""

    def __init__(
        self,
        previous: OrchestrationStatus | str,
        target: OrchestrationStatus,
    ) -> None:
        self.previous = previous
        self.target = target
        previous_value = previous.value if isinstance(previous, OrchestrationStatus) else previous
        super().__init__(f"Cannot move orchestration from {previous_value} to {target.value}.")


def transition(
    session: Session,
    execution: OrchestrationExecution,
    target: OrchestrationStatus,
    *,
    stage: OrchestrationStage,
    reason: str | None = None,
    stage_result: dict[str, Any] | None = None,
) -> None:
    """Update one valid lifecycle state and append its audit event.

    The caller commits the execution and audit row together so a stage change is
    never persisted without its matching history entry.
    """
    try:
        previous = OrchestrationStatus(execution.status)
    except ValueError:
        raise InvalidOrchestrationTransition(execution.status, target) from None

    if target not in ALLOWED_TRANSITIONS[previous]:
        raise InvalidOrchestrationTransition(previous, target)

    now = datetime.now(timezone.utc)
    previous_event = session.scalars(
        select(AuditEntry)
        .where(
            AuditEntry.incident_id == execution.incident_id,
            AuditEntry.event_type == "orchestration.stage",
        )
        .order_by(AuditEntry.created_at.desc(), AuditEntry.id.desc())
        .limit(1)
    ).first()
    if previous_event is not None and previous_event.created_at is not None:
        previous_time = previous_event.created_at
        if previous_time.tzinfo is None:
            previous_time = previous_time.replace(tzinfo=timezone.utc)
        if now <= previous_time:
            now = previous_time + timedelta(microseconds=1)
    execution.status = target.value
    execution.updated_at = now
    if target in {OrchestrationStatus.RESOLVED, OrchestrationStatus.FAILED}:
        execution.completed_at = now
    elif previous is OrchestrationStatus.ESCALATED:
        execution.escalation_reason = None
        execution.approval_id = None

    if target is OrchestrationStatus.FAILED:
        execution.failure_reason = reason or "Orchestration failed."
    elif target is OrchestrationStatus.ESCALATED:
        execution.escalation_reason = reason or "Human review is required."

    event_data = {
        "execution_id": execution.id,
        "stage": stage.value,
        "previous_status": previous.value,
        "new_status": target.value,
        "timestamp": now.isoformat(),
        "reason": reason,
        "stage_result": stage_result or {},
    }
    session.add(
        AuditEntry(
            incident_id=execution.incident_id,
            event_type="orchestration.stage",
            actor="orchestrator",
            details=reason or f"{stage.value} stage moved to {target.value}.",
            event_data=event_data,
            created_at=now,
        )
    )
