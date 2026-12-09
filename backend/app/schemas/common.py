"""Small shared API schemas."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    service: str
