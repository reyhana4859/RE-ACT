"""Deterministic, offline diagnosis for known workflow failure patterns."""

import json

from app.schemas.diagnosis import DiagnosisContent, FailureCategory, InvestigationContext


class RuleBasedDiagnosisEngine:
    """Classify common failure signatures without network or model dependencies."""

    def diagnose(self, context: InvestigationContext) -> DiagnosisContent:
        searchable = " ".join(
            [
                context.incident_type,
                context.title,
                context.description,
                context.failed_service,
                context.workflow_status,
                *context.error_messages,
                *(log.event_type for log in context.workflow_logs),
                *(log.message for log in context.workflow_logs),
                *(json.dumps(log.data, ensure_ascii=True) for log in context.workflow_logs),
            ]
        ).lower()

        category = self._classify(searchable)
        action, root_cause, why, confidence = self._diagnosis_for(category)
        # A repeated-failure incident supports retry under the safety allowlist;
        # a simulated service restart is not approved for that scenario.
        if category is FailureCategory.DEPENDENCY_FAILURE and context.incident_type == "repeated_failure":
            action = "RETRY_WORKFLOW"
        evidence = [
            log.message
            for log in context.workflow_logs
            if log.message.strip()
        ][:5]
        if not evidence:
            evidence = [f"Incident type: {context.incident_type or 'unknown'}."]
        if context.previous_recovery_attempts:
            last = context.previous_recovery_attempts[-1]
            evidence.append(
                f"Previous simulated recovery attempt: {last.action_type} ended {last.status}."
            )
        requires_review = category in {
            FailureCategory.AUTHENTICATION,
            FailureCategory.UNKNOWN,
        } or (
            category is FailureCategory.DEPENDENCY_FAILURE
            and context.incident_type != "repeated_failure"
        ) or action in {
            "RESTART_SIMULATED_SERVICE",
            "RESET_SIMULATED_CONNECTION",
            "SKIP_INVALID_RECORD",
        }
        return DiagnosisContent(
            failure_category=category,
            root_cause=root_cause,
            evidence=evidence[:10],
            confidence_score=confidence,
            recommended_action=action,
            explanation=(
                f"Rule-based fallback selected {category.value}: {why} "
                "This is a hypothesis based on the available simulated logs, not a verified cause."
            ),
            requires_human_review=requires_review,
        )

    @staticmethod
    def _classify(text: str) -> FailureCategory:
        if any(pattern in text for pattern in ("429", "rate limit", "too many requests", "quota exceeded")):
            return FailureCategory.RATE_LIMIT
        if any(
            pattern in text
            for pattern in ("401", "403", "unauthorized", "forbidden", "authentication failed", "auth rejected")
        ):
            return FailureCategory.AUTHENTICATION
        if any(
            pattern in text
            for pattern in ("invalid input", "validation", "invalid_data", "quantity", "schema error", "422")
        ):
            return FailureCategory.INVALID_DATA
        if any(
            pattern in text
            for pattern in (
                "dependency",
                "connection refused",
                "service unavailable",
                "repeated_failure",
                "simulatedworkflowerror",
            )
        ):
            return FailureCategory.DEPENDENCY_FAILURE
        if any(pattern in text for pattern in ("timeout", "timed out", "deadline exceeded")):
            return FailureCategory.TIMEOUT
        return FailureCategory.UNKNOWN

    @staticmethod
    def _diagnosis_for(category: FailureCategory) -> tuple[str, str, str, int]:
        mapping = {
            FailureCategory.TIMEOUT: (
                "RETRY_WORKFLOW",
                "A workflow dependency likely did not respond within its simulated timeout.",
                "the incident and logs contain a timeout signature.",
                88,
            ),
            FailureCategory.AUTHENTICATION: (
                "RESET_SIMULATED_CONNECTION",
                "Authentication was likely rejected by the simulated dependency.",
                "the available error text indicates an authentication or authorization failure.",
                78,
            ),
            FailureCategory.RATE_LIMIT: (
                "RETRY_WORKFLOW",
                "The simulated dependency likely rate-limited the workflow.",
                "the available error text contains a rate limit or HTTP 429 signature.",
                84,
            ),
            FailureCategory.INVALID_DATA: (
                "SKIP_INVALID_RECORD",
                "An input record likely failed the workflow's data validation rules.",
                "the incident or validation logs identify invalid input data.",
                91,
            ),
            FailureCategory.DEPENDENCY_FAILURE: (
                "RESTART_SIMULATED_SERVICE",
                "A simulated workflow dependency likely failed repeatedly.",
                "the workflow history contains repeated failures or dependency errors.",
                80,
            ),
            FailureCategory.UNKNOWN: (
                "RETRY_WORKFLOW",
                "The available evidence does not match a known failure pattern.",
                "no supported error signature was present in the incident context.",
                30,
            ),
        }
        return mapping[category]
