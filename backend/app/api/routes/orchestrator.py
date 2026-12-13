"""Endpoints for running and inspecting the incident orchestrator."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.orchestration import (
    OrchestrationHistoryResponse,
    OrchestrationResponse,
    OrchestrationStatus,
)
from app.schemas.recovery import RecoveryRequest
from app.services.orchestrator import IncidentOrchestrator

router = APIRouter(prefix="/orchestrator")


def _service(request: Request, session: Session) -> IncidentOrchestrator:
    return IncidentOrchestrator(
        session,
        gemini=request.app.state.gemini_diagnosis_service,
        recovery_limits=request.app.state.recovery_limits,
    )


@router.post(
    "/incidents/{incident_id}/execute",
    response_model=OrchestrationResponse,
    summary="Run the incident lifecycle with safe recovery and verification",
    responses={
        202: {
            "model": OrchestrationResponse,
            "description": "Orchestration is escalated or waiting for human approval.",
        },
        404: {"description": "The incident was not found."},
        409: {"description": "An execution already exists or approval cannot be resumed."},
    },
)
def execute_orchestration(
    incident_id: str,
    request: Request,
    response: Response,
    body: RecoveryRequest | None = None,
    session: Session = Depends(get_db),
) -> OrchestrationResponse:
    result = _service(request, session).execute(incident_id, body or RecoveryRequest())
    if result.status is OrchestrationStatus.ESCALATED:
        response.status_code = 202
    return result


@router.get(
    "/incidents/{incident_id}/status",
    response_model=OrchestrationResponse,
    summary="Get the latest orchestration status",
    responses={404: {"description": "No orchestration execution exists for this incident."}},
)
def get_orchestration_status(
    incident_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> OrchestrationResponse:
    return _service(request, session).get_status(incident_id)


@router.get(
    "/incidents/{incident_id}/history",
    response_model=OrchestrationHistoryResponse,
    summary="Get persisted orchestration stage history",
    responses={404: {"description": "No orchestration execution exists for this incident."}},
)
def get_orchestration_history(
    incident_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: Session = Depends(get_db),
) -> OrchestrationHistoryResponse:
    return _service(request, session).get_history(
        incident_id,
        limit=limit,
        offset=offset,
    )
