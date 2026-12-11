"""Persisted lifecycle state for the incident orchestrator."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OrchestrationExecution(Base):
    """One orchestration lifecycle per incident, with stage results for status reads."""

    __tablename__ = "orchestration_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    incident_id: Mapped[str] = mapped_column(
        ForeignKey("incidents.id"), nullable=False, unique=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False)
    detection_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    diagnosis_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    selected_recovery_action: Mapped[str | None] = mapped_column(String(100), nullable=True)
    recovery_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verification_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    final_incident_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
