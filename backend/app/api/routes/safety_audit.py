"""Read-only safety decision audit route."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.schemas.entities import SafetyAuditListResponse, SafetyAuditRecord

router = APIRouter(prefix="/safety")


@router.get("/audit", response_model=SafetyAuditListResponse, summary="List safety policy decisions")
def list_safety_audit(
    incident_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: Session = Depends(get_db),
) -> SafetyAuditListResponse:
    statement = select(AuditEntryRow).where(AuditEntryRow.event_type == "safety.decision")
    count_statement = select(func.count()).select_from(AuditEntryRow).where(
        AuditEntryRow.event_type == "safety.decision"
    )
    if incident_id is not None:
        statement = statement.where(AuditEntryRow.incident_id == incident_id)
        count_statement = count_statement.where(AuditEntryRow.incident_id == incident_id)
    rows = session.scalars(
        statement.order_by(AuditEntryRow.created_at.desc(), AuditEntryRow.id)
        .offset(offset)
        .limit(limit)
    ).all()
    items = [
        SafetyAuditRecord(
            id=row.id,
            incident_id=row.incident_id,
            proposed_action=row.event_data["proposed_action"],
            risk_level=row.event_data["risk_level"],
            decision=row.event_data["decision"],
            reason=row.event_data["reason"],
            timestamp=row.created_at,
            actor=row.actor,
        )
        for row in rows
        if row.incident_id is not None
    ]
    return SafetyAuditListResponse(
        items=items,
        total=session.scalar(count_statement) or 0,
        limit=limit,
        offset=offset,
    )
