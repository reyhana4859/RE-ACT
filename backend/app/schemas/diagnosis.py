"""Validated input/output contracts for incident investigation."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.schemas.entities import RecoveryActionEvaluation


class FailureCategory(str, Enum):
    TIMEOUT = "TIMEOUT"
    AUTHENTICATION = "AUTHENTICATION"
    RATE_LIMIT = "RATE_LIMIT"
    INVALID_DATA = "INVALID_DATA"
    DEPENDENCY_FAILURE = "DEPENDENCY_FAILURE"
    UNKNOWN = "UNKNOWN"


class DiagnosisProvider(str, Enum):
    GEMINI = "GEMINI"
    RULE_BASED_FALLBACK = "RULE_BASED_FALLBACK"


class DiagnosisContent(BaseModel):
    """Fields returned by Gemini or the deterministic fallback engine."""

    model_config = ConfigDict(extra="forbid")

    failure_category: FailureCategory
    root_cause: str = Field(min_length=1, max_length=1000)
    evidence: list[str] = Field(min_length=1, max_length=10)
    confidence_score: int = Field(ge=0, le=100)
    recommended_action: str = Field(min_length=1, max_length=100)
    explanation: str = Field(min_length=1, max_length=2000)
    requires_human_review: bool


class IncidentDiagnosis(DiagnosisContent):
    """Persisted diagnosis with incident, provider, and timestamp metadata."""

    incident_id: str
    provider: DiagnosisProvider = Field(
        validation_alias=AliasChoices("provider", "diagnosis_provider")
    )
    diagnosed_at: datetime

    @property
    def diagnosis_provider(self) -> DiagnosisProvider:
        """Keep the earlier Phase 4 Python attribute spelling available."""
        return self.provider


class InvestigationLog(BaseModel):
    timestamp: datetime | None = None
    event_type: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class RecoveryAttemptContext(BaseModel):
    action_type: str
    status: str
    decision: str
    result: str
    created_at: datetime | None = None


class InvestigationContext(BaseModel):
    """Bounded, sanitized incident facts supplied to the diagnosis engines."""

    incident_id: str
    incident_type: str
    title: str
    description: str
    incident_status: str
    workflow_status: str
    failed_service: str
    error_messages: list[str] = Field(default_factory=list)
    workflow_logs: list[InvestigationLog] = Field(default_factory=list)
    previous_recovery_attempts: list[RecoveryAttemptContext] = Field(default_factory=list)


class DiagnosisResponse(BaseModel):
    diagnosis: IncidentDiagnosis
    recommendation_safety: RecoveryActionEvaluation
