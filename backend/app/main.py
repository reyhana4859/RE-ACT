"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import health
from app.core.config import settings
from app.db.base import Base
from app.db.session import engine
from app.core.errors import register_exception_handlers
from app.models import AuditEntry, Incident, RecoveryAction, Workflow  # noqa: F401


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Create local database tables when the app starts."""
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="RE:ACT API",
    description="Self-healing AI operations using simulated failures.",
    version="0.1.0",
    lifespan=lifespan,
)
register_exception_handlers(app)
app.include_router(health.router, tags=["health"])


@app.get("/", tags=["root"])
def root() -> dict[str, str]:
    """Provide a small welcome response and point to the API docs."""
    return {"name": settings.app_name, "docs": "/docs"}
