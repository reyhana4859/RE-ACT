"""Endpoints for local workflow failure simulation."""

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.orchestration import (
    WorkflowOrchestrationRequest,
    WorkflowOrchestrationResponse,
)
from app.schemas.workflows import WorkflowSimulationRequest, WorkflowSimulationResponse
from app.services.workflow_orchestrator import WorkflowOrchestrator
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


@router.post(
    "/orchestrate",
    response_model=WorkflowOrchestrationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Detect, diagnose, recover, and verify a simulated workflow",
)
def orchestrate_workflow(
    request: WorkflowOrchestrationRequest,
    app_request: Request,
    session: Session = Depends(get_db),
) -> WorkflowOrchestrationResponse:
    """Run the full local recovery pipeline with safety and verification."""
    orchestrator = WorkflowOrchestrator(
        session,
        diagnosis_service=app_request.app.state.gemini_diagnosis_service,
        recovery_limits=app_request.app.state.recovery_limits,
    )
    return orchestrator.run(request)
