"""Endpoints for local workflow failure simulation."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.workflows import WorkflowSimulationRequest, WorkflowSimulationResponse
from app.services.workflow_simulator import WorkflowSimulator

router = APIRouter(prefix="/workflows")


@router.post(
    "/simulate",
    response_model=WorkflowSimulationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Simulate a workflow failure",
)
def simulate_workflow(
    request: WorkflowSimulationRequest,
    session: Session = Depends(get_db),
) -> WorkflowSimulationResponse:
    """Run one deterministic failure scenario and persist its incident/audit trail."""
    return WorkflowSimulator(session).simulate(request)
