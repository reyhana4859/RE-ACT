"""Human approval queue and decision routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.approval import Approval as ApprovalRow
from app.schemas.entities import (
    Approval,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalListResponse,
    ApprovalStatus,
)
from app.services.recovery_service import RecoveryActionService
from app.services.safety_policy import RecoveryLimits

router = APIRouter(prefix="/approvals")


@router.get("", response_model=ApprovalListResponse, summary="List human approval requests")
def list_approvals(
    status_filter: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: Session = Depends(get_db),
) -> ApprovalListResponse:
    statement = select(ApprovalRow)
    count_statement = select(func.count()).select_from(ApprovalRow)
    if status_filter is not None:
        statement = statement.where(ApprovalRow.status == status_filter.value)
        count_statement = count_statement.where(ApprovalRow.status == status_filter.value)
    rows = session.scalars(
        statement.order_by(ApprovalRow.requested_at.desc(), ApprovalRow.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return ApprovalListResponse(
        items=[Approval.model_validate(row) for row in rows],
        total=session.scalar(count_statement) or 0,
        limit=limit,
        offset=offset,
    )


def _decide(
    approval_id: str,
    request: ApprovalDecisionRequest,
    approve: bool,
    session: Session,
    limits: RecoveryLimits,
) -> ApprovalDecisionResponse:
    approval, action = RecoveryActionService(session, limits=limits).decide_approval(
        approval_id,
        approve=approve,
        actor=request.actor,
        note=request.note,
    )
    return ApprovalDecisionResponse(approval=approval, recovery_action=action)


@router.post(
    "/{approval_id}/approve",
    response_model=ApprovalDecisionResponse,
    summary="Approve and simulate an awaiting action",
)
def approve_action(
    approval_id: str,
    request: ApprovalDecisionRequest,
    app_request: Request,
    session: Session = Depends(get_db),
) -> ApprovalDecisionResponse:
    return _decide(approval_id, request, True, session, app_request.app.state.recovery_limits)


@router.post(
    "/{approval_id}/reject",
    response_model=ApprovalDecisionResponse,
    summary="Reject an awaiting action",
)
def reject_action(
    approval_id: str,
    request: ApprovalDecisionRequest,
    app_request: Request,
    session: Session = Depends(get_db),
) -> ApprovalDecisionResponse:
    return _decide(approval_id, request, False, session, app_request.app.state.recovery_limits)
