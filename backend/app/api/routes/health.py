"""Health check route."""

from fastapi import APIRouter

from app.schemas.common import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse, summary="Check API health")
def health_check() -> HealthResponse:
    """Report that the API process is running."""
    return HealthResponse(status="ok", service="react-api")
