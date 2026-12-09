"""Evaluation and history routes for simulated recovery actions."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.incident import Incident as IncidentRow
from app.models.recovery_action import RecoveryAction as RecoveryActionRow
from app.schemas.entities import (
    RecoveryAction,
    RecoveryActionEvaluation,
    RecoveryActionListResponse,
    RecoveryActionRequest,
)
from app.services.recovery_service import RecoveryActionService
from app.services.safety_policy import RecoveryLimits

router = APIRouter()


@router.post(
    "/incidents/{incident_id}/recovery-actions/evaluate",
    response_model=RecoveryActionEvaluation,
    status_code=201,
    summary="Evaluate and safely handle a simulated recovery action",
)
def evaluate_recovery_action(
    incident_id: str,
    request: RecoveryActionRequest,
    app_request: Request,
    session: Session = Depends(get_db),
) -> RecoveryActionEvaluation:
    """Always apply policy before a low-risk simulated action can execute."""
    limits: RecoveryLimits = app_request.app.state.recovery_limits
    return RecoveryActionService(session, limits=limits).evaluate(incident_id, request.action_type)


@router.get(
    "/incidents/{incident_id}/recovery-actions",
    response_model=RecoveryActionListResponse,
    summary="List recovery action history for an incident",
)
def list_recovery_actions(
    incident_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
) -> RecoveryActionListResponse:
    if session.get(IncidentRow, incident_id) is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")
    statement = select(RecoveryActionRow).where(RecoveryActionRow.incident_id == incident_id)
    count_statement = select(func.count()).select_from(RecoveryActionRow).where(
        RecoveryActionRow.incident_id == incident_id
    )
    rows = session.scalars(
        statement.order_by(RecoveryActionRow.created_at.desc(), RecoveryActionRow.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return RecoveryActionListResponse(
        items=[RecoveryAction.model_validate(row) for row in rows],
        total=session.scalar(count_statement) or 0,
    )
