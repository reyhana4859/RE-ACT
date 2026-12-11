"""Collect incident evidence, obtain a diagnosis, and safety-check its recommendation."""

import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_entry import AuditEntry as AuditEntryRow
from app.models.incident import Incident as IncidentRow
from app.models.recovery_action import RecoveryAction as RecoveryActionRow
from app.schemas.diagnosis import (
    DiagnosisContent,
    DiagnosisProvider,
    DiagnosisResponse,
    IncidentDiagnosis,
    InvestigationContext,
    InvestigationLog,
    RecoveryAttemptContext,
)
from app.schemas.entities import RecoveryActionEvaluation, RiskLevel, SafetyDecision
from app.services.gemini_diagnosis import (
    GeminiDiagnosisError,
    GeminiDiagnosisService,
    GeminiInvalidResponseError,
    GeminiNotConfiguredError,
    GeminiTimeoutError,
)
from app.services.log_sanitizer import sanitize_data, sanitize_text
from app.services.recovery_service import RecoveryActionService
from app.services.rule_based_diagnosis import RuleBasedDiagnosisEngine
from app.services.safety_policy import RecoveryLimits

logger = logging.getLogger(__name__)
MAX_CONTEXT_CHARACTERS = 15_000


class IncidentInvestigator:
    """Run diagnosis only; submit its recommendation for validation without execution."""

    def __init__(
        self,
        gemini: GeminiDiagnosisService,
        *,
        fallback: RuleBasedDiagnosisEngine | None = None,
        recovery_limits: RecoveryLimits | None = None,
    ) -> None:
        self.gemini = gemini
        self.fallback = fallback or RuleBasedDiagnosisEngine()
        self.recovery_limits = recovery_limits

    def investigate(self, session: Session, incident_id: str) -> DiagnosisResponse:
        incident = session.get(IncidentRow, incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")

        content, provider = self._generate_diagnosis(session, incident)

        # This goes through Phase 3 policy, but Phase 4 is diagnosis-only: no action is run.
        safety_evaluation = RecoveryActionService(
            session,
            limits=self.recovery_limits,
        ).evaluate(
            incident_id,
            content.recommended_action,
            execute_allowed=False,
        )
        policy_action = safety_evaluation.recovery_action
        diagnosis = self._build_diagnosis(
            incident_id=incident_id,
            content=content,
            provider=provider,
            requires_human_review=(
                content.requires_human_review
                or policy_action.risk_level is not RiskLevel.LOW
                or policy_action.decision is not SafetyDecision.ALLOWED
                or content.confidence_score < 70
            ),
        )
        self._persist_diagnosis(session, diagnosis, safety_evaluation)

        return DiagnosisResponse(
            diagnosis=diagnosis,
            recommendation_safety=safety_evaluation,
        )

    def diagnose_for_orchestration(
        self,
        session: Session,
        incident_id: str,
    ) -> IncidentDiagnosis:
        """Persist a diagnosis without creating a second Phase 3 policy proposal.

        The orchestrator passes the selected action to Phase 5, where the safety
        policy is evaluated immediately before recovery instead.
        """
        incident = session.get(IncidentRow, incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' was not found.")

        content, provider = self._generate_diagnosis(session, incident)
        diagnosis = self._build_diagnosis(
            incident_id=incident_id,
            content=content,
            provider=provider,
            requires_human_review=(
                content.requires_human_review or content.confidence_score < 70
            ),
        )
        self._persist_diagnosis(session, diagnosis)
        return diagnosis

    def _generate_diagnosis(
        self,
        session: Session,
        incident: IncidentRow,
    ) -> tuple[DiagnosisContent, DiagnosisProvider]:
        context = self._collect_context(session, incident)
        provider = DiagnosisProvider.GEMINI
        try:
            generated = self.gemini.diagnose(context)
            content = self._validate_sanitized_content(generated)
        except Exception as exc:
            provider = DiagnosisProvider.RULE_BASED_FALLBACK
            logger.info(
                "Using deterministic diagnosis fallback (reason=%s)",
                self._fallback_reason(exc),
            )
            content = self.fallback.diagnose(context)
        return content, provider

    @staticmethod
    def _build_diagnosis(
        *,
        incident_id: str,
        content: DiagnosisContent,
        provider: DiagnosisProvider,
        requires_human_review: bool,
    ) -> IncidentDiagnosis:
        diagnosis_data = content.model_dump()
        diagnosis_data["requires_human_review"] = requires_human_review
        return IncidentDiagnosis(
            incident_id=incident_id,
            provider=provider,
            diagnosed_at=datetime.now(timezone.utc),
            **diagnosis_data,
        )

    @staticmethod
    def _persist_diagnosis(
        session: Session,
        diagnosis: IncidentDiagnosis,
        safety_evaluation: RecoveryActionEvaluation | None = None,
    ) -> None:
        incident = session.get(IncidentRow, diagnosis.incident_id)
        if incident is None:
            raise HTTPException(
                status_code=404,
                detail=f"Incident '{diagnosis.incident_id}' was not found.",
            )

        incident.diagnosis = diagnosis.model_dump(mode="json")
        event_data = {
            "provider": diagnosis.provider.value,
            "failure_category": diagnosis.failure_category.value,
            "confidence_score": diagnosis.confidence_score,
            "recommended_action": diagnosis.recommended_action,
            "requires_human_review": diagnosis.requires_human_review,
            "diagnosed_at": diagnosis.diagnosed_at.isoformat(),
            "simulated_context": True,
        }
        if safety_evaluation is not None:
            policy_action = safety_evaluation.recovery_action
            event_data.update(
                {
                    "safety_decision": policy_action.decision.value,
                    "recovery_action_id": policy_action.id,
                    "approval_id": (
                        safety_evaluation.approval.id if safety_evaluation.approval else None
                    ),
                }
            )

        session.add(
            AuditEntryRow(
                incident_id=diagnosis.incident_id,
                event_type="incident.diagnosed",
                actor="investigator",
                details=f"Diagnosis recorded using {diagnosis.provider.value}.",
                event_data=event_data,
                created_at=diagnosis.diagnosed_at,
            )
        )
        session.commit()
        session.refresh(incident)

    @staticmethod
    def _collect_context(session: Session, incident: IncidentRow) -> InvestigationContext:
        audits = session.scalars(
            select(AuditEntryRow)
            .where(AuditEntryRow.incident_id == incident.id)
            .order_by(AuditEntryRow.created_at, AuditEntryRow.id)
        ).all()
        actions = session.scalars(
            select(RecoveryActionRow)
            .where(RecoveryActionRow.incident_id == incident.id)
            .order_by(RecoveryActionRow.created_at, RecoveryActionRow.id)
        ).all()

        logs: list[InvestigationLog] = []
        errors: list[str] = []
        failed_service = incident.scenario or "unknown"
        failed_workflow = any(row.event_type == "workflow.failed" for row in audits)
        for row in audits[-25:]:
            safe_data = sanitize_data(row.event_data or {})
            message = sanitize_text(row.details or "")
            logs.append(
                InvestigationLog(
                    timestamp=row.created_at,
                    event_type=row.event_type,
                    message=message,
                    data=safe_data if isinstance(safe_data, dict) else {},
                )
            )
            if row.event_type in {"workflow.attempt_failed", "workflow.input_invalid", "workflow.failed"}:
                if message:
                    errors.append(message)
                error_type = safe_data.get("error_type") if isinstance(safe_data, dict) else None
                if isinstance(error_type, str):
                    errors.append(sanitize_text(error_type))
            if isinstance(safe_data, dict):
                service_name = safe_data.get("failed_service") or safe_data.get("service")
                if isinstance(service_name, str) and service_name:
                    failed_service = sanitize_text(service_name)

        prior_attempts = [
            RecoveryAttemptContext(
                action_type=sanitize_text(row.action_type),
                status=row.status,
                decision=row.decision,
                result=sanitize_text(row.result or ""),
                created_at=row.created_at,
            )
            for row in actions[-10:]
        ]
        context = InvestigationContext(
            incident_id=incident.id,
            incident_type=sanitize_text(incident.scenario or "unknown"),
            title=sanitize_text(incident.title),
            description=sanitize_text(incident.description or ""),
            incident_status=incident.status,
            workflow_status="failed" if failed_workflow else incident.status,
            failed_service=failed_service,
            error_messages=errors[:20],
            workflow_logs=logs,
            previous_recovery_attempts=prior_attempts,
        )
        while len(context.model_dump_json()) > MAX_CONTEXT_CHARACTERS:
            if context.workflow_logs:
                context.workflow_logs.pop(0)
            elif context.previous_recovery_attempts:
                context.previous_recovery_attempts.pop(0)
            elif context.error_messages:
                context.error_messages.pop(0)
            else:
                context.description = context.description[:500]
                context.title = context.title[:200]
                break
        return context

    @staticmethod
    def _validate_sanitized_content(generated: DiagnosisContent) -> DiagnosisContent:
        if not isinstance(generated, DiagnosisContent):
            generated = DiagnosisContent.model_validate(generated)
        safe_payload = sanitize_data(generated.model_dump(mode="json"))
        return DiagnosisContent.model_validate(safe_payload)

    @staticmethod
    def _fallback_reason(error: Exception) -> str:
        if isinstance(error, GeminiNotConfiguredError):
            return "missing_api_key"
        if isinstance(error, GeminiTimeoutError):
            return "timeout"
        if isinstance(error, GeminiInvalidResponseError):
            return "invalid_response"
        if isinstance(error, GeminiDiagnosisError):
            return "provider_error"
        return "invalid_or_unavailable_model_result"
