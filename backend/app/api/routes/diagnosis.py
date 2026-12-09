"""Incident diagnosis endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.incident import Incident as IncidentRow
from app.schemas.diagnosis import DiagnosisResponse, IncidentDiagnosis
from app.services.gemini_diagnosis import GeminiDiagnosisService
from app.services.incident_investigator import IncidentInvestigator

router = APIRouter(prefix="/incidents")


@router.post(
    "/{incident_id}/diagnose",
    response_model=DiagnosisResponse,
    summary="Investigate an incident and safety-check its recommendation",
)
def diagnose_incident(
    incident_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> DiagnosisResponse:
    investigator = IncidentInvestigator(
        request.app.state.gemini_diagnosis_service,
        recovery_limits=request.app.state.recovery_limits,
    )
    return investigator.investigate(session, incident_id)


@router.get(
    "/{incident_id}/diagnosis",
    response_model=IncidentDiagnosis,
    summary="Get the latest structured incident diagnosis",
)
def get_diagnosis(
    incident_id: str,
    session: Session = Depends(get_db),
) -> IncidentDiagnosis:
    incident = session.get(IncidentRow, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")
    if not incident.diagnosis:
        raise HTTPException(status_code=404, detail="No Phase 4 diagnosis is available for this incident.")
    try:
        return IncidentDiagnosis.model_validate(incident.diagnosis)
    except ValidationError:
        # A Phase 2 diagnosis remains readable at GET /incidents/{id}, but isn't a Phase 4 record.
        raise HTTPException(status_code=404, detail="No Phase 4 diagnosis is available for this incident.") from None
