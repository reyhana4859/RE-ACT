"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine

from app.api.routes import approvals, diagnosis, health, incidents, orchestrator, recovery_actions, safety_audit, workflows
from app.core.config import settings
from app.db.session import engine
from app.db.setup import initialize_database
from app.core.errors import register_exception_handlers
from app.models import (
    AuditEntry,
    Incident,
    OrchestrationExecution,
    RecoveryAction,
    Workflow,
    WorkflowExecution,
)  # noqa: F401
from app.services.recovery_service import configured_limits
from app.services.safety_policy import RecoveryLimits
from app.services.gemini_diagnosis import GeminiDiagnosisService


def create_app(
    database_engine: Engine = engine,
    recovery_limits: RecoveryLimits | None = None,
    gemini_diagnosis_service: GeminiDiagnosisService | None = None,
) -> FastAPI:
    """Build an API application, optionally bound to an isolated test database."""

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        initialize_database(database_engine)
        yield

    application = FastAPI(
        title="RE:ACT API",
        description="Self-healing AI operations using simulated failures.",
        version="0.3.0",
        lifespan=lifespan,
    )
    register_exception_handlers(application)
    application.state.recovery_limits = recovery_limits or configured_limits()
    application.state.gemini_diagnosis_service = (
        gemini_diagnosis_service
        if gemini_diagnosis_service is not None
        else GeminiDiagnosisService.from_settings()
    )
    application.include_router(health.router, tags=["health"])
    application.include_router(workflows.router, tags=["workflows"])
    application.include_router(incidents.router, tags=["incidents"])
    application.include_router(recovery_actions.router, tags=["recovery actions"])
    application.include_router(approvals.router, tags=["approvals"])
    application.include_router(safety_audit.router, tags=["safety audit"])
    application.include_router(diagnosis.router, tags=["diagnosis"])
    application.include_router(orchestrator.router, tags=["orchestration"])

    @application.get("/", tags=["root"])
    def root() -> dict[str, str]:
        """Provide a small welcome response and point to the API docs."""
        return {"name": settings.app_name, "docs": "/docs"}

    return application


app = create_app()
