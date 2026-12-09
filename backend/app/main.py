"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine

from app.api.routes import health, incidents, workflows
from app.core.config import settings
from app.db.session import engine
from app.db.setup import initialize_database
from app.core.errors import register_exception_handlers
from app.models import AuditEntry, Incident, RecoveryAction, Workflow  # noqa: F401


def create_app(database_engine: Engine = engine) -> FastAPI:
    """Build an API application, optionally bound to an isolated test database."""

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        initialize_database(database_engine)
        yield

    application = FastAPI(
        title="RE:ACT API",
        description="Self-healing AI operations using simulated failures.",
        version="0.2.0",
        lifespan=lifespan,
    )
    register_exception_handlers(application)
    application.include_router(health.router, tags=["health"])
    application.include_router(workflows.router, tags=["workflows"])
    application.include_router(incidents.router, tags=["incidents"])

    @application.get("/", tags=["root"])
    def root() -> dict[str, str]:
        """Provide a small welcome response and point to the API docs."""
        return {"name": settings.app_name, "docs": "/docs"}

    return application


app = create_app()
