"""Initial Pydantic representations for RE:ACT entities."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class EntityModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    created_at: datetime


class IncidentModel(EntityModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    status: Literal["open", "investigating", "resolved", "closed"] = "open"


class WorkflowModel(EntityModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    trigger_type: str = "manual"
    enabled: bool = True


class AuditEntryModel(EntityModel):
    event_type: str
    actor: str = "system"
    details: str = ""


class RecoveryActionModel(EntityModel):
    incident_id: str
    action_type: str
    status: Literal["pending", "running", "succeeded", "failed"] = "pending"
    result: str = ""
