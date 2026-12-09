"""Read-only incident and audit-trail endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.schemas.entities import (
    AuditEntry,
    Incident,
    IncidentDetailResponse,
    IncidentListResponse,
    IncidentStatus,
)

router = APIRouter(prefix="/incidents")


@router.get("", response_model=IncidentListResponse, summary="List incidents")
def list_incidents(
    status_filter: Annotated[IncidentStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: Session = Depends(get_db),
) -> IncidentListResponse:
    """Return incidents newest first, with optional status filtering."""
    statement = select(IncidentRow)
    count_statement = select(func.count()).select_from(IncidentRow)
    if status_filter is not None:
        statement = statement.where(IncidentRow.status == status_filter.value)
        count_statement = count_statement.where(IncidentRow.status == status_filter.value)

    rows = session.scalars(
        statement.order_by(IncidentRow.created_at.desc(), IncidentRow.id).offset(offset).limit(limit)
    ).all()
    total = session.scalar(count_statement) or 0
    return IncidentListResponse(
        items=[Incident.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{incident_id}", response_model=IncidentDetailResponse, summary="Get an incident")
def get_incident(
    incident_id: str,
    session: Session = Depends(get_db),
) -> IncidentDetailResponse:
    """Return one incident with its persisted audit events."""
    row = session.get(IncidentRow, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")

    audit_rows = session.scalars(
        select(AuditEntryRow)
        .where(AuditEntryRow.incident_id == incident_id)
        .order_by(AuditEntryRow.created_at, AuditEntryRow.id)
    ).all()
    incident = Incident.model_validate(row)
    return IncidentDetailResponse(
        **incident.model_dump(),
        audit_entries=[AuditEntry.model_validate(audit_row) for audit_row in audit_rows],
    )
