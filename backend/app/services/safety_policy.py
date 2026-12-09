"""Deterministic allowlist, compatibility, risk, and limit checks."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.schemas.entities import RiskLevel, SafetyDecision

RETRY_WORKFLOW = "RETRY_WORKFLOW"
RESTART_SIMULATED_SERVICE = "RESTART_SIMULATED_SERVICE"
RESET_SIMULATED_CONNECTION = "RESET_SIMULATED_CONNECTION"
SKIP_INVALID_RECORD = "SKIP_INVALID_RECORD"

# These are the only candidate actions this demo understands. All effects are local text results.
ALLOWLIST: dict[str, tuple[RiskLevel, frozenset[str]]] = {
    RETRY_WORKFLOW: (
        RiskLevel.LOW,
        frozenset({"inventory_timeout", "repeated_failure"}),
    ),
    RESTART_SIMULATED_SERVICE: (
        RiskLevel.MEDIUM,
        frozenset({"inventory_timeout"}),
    ),
    RESET_SIMULATED_CONNECTION: (
        RiskLevel.MEDIUM,
        frozenset({"inventory_timeout"}),
    ),
    SKIP_INVALID_RECORD: (
        RiskLevel.MEDIUM,
        frozenset({"invalid_input"}),
    ),
}

DESTRUCTIVE_MARKERS = ("DELETE", "DROP", "PURGE", "ERASE", "TERMINATE", "DESTROY")


@dataclass(frozen=True)
class RecoveryLimits:
    """Per-incident execution limits, configurable through environment settings."""

    max_retries: int = 3
    max_actions_per_incident: int = 5
    cooldown_seconds: int = 30


@dataclass(frozen=True)
class SafetyEvaluation:
    risk_level: RiskLevel
    decision: SafetyDecision
    reason: str


class SafetyPolicyEngine:
    """Evaluate a candidate before the simulator may execute it."""

    def evaluate(
        self,
        *,
        action_type: str,
        incident_scenario: str,
        retry_count: int,
        action_count: int,
        last_action_at: datetime | None,
        now: datetime,
        limits: RecoveryLimits,
    ) -> SafetyEvaluation:
        normalized_action = action_type.strip().upper()
        configured = ALLOWLIST.get(normalized_action)
        risk = configured[0] if configured else RiskLevel.HIGH

        if any(marker in normalized_action for marker in DESTRUCTIVE_MARKERS):
            return SafetyEvaluation(
                RiskLevel.HIGH,
                SafetyDecision.BLOCKED,
                "Potentially destructive actions are never executed by this simulator.",
            )
        if configured is None:
            return SafetyEvaluation(
                RiskLevel.HIGH,
                SafetyDecision.BLOCKED,
                "Action is not in the explicit simulated recovery allowlist.",
            )

        _, supported_scenarios = configured
        if incident_scenario not in supported_scenarios:
            return SafetyEvaluation(
                risk,
                SafetyDecision.BLOCKED,
                f"{normalized_action} is not approved for incident scenario '{incident_scenario}'.",
            )
        if normalized_action == RETRY_WORKFLOW and retry_count >= limits.max_retries:
            return SafetyEvaluation(
                risk,
                SafetyDecision.BLOCKED,
                f"Retry limit of {limits.max_retries} per incident has been reached.",
            )
        if action_count >= limits.max_actions_per_incident:
            return SafetyEvaluation(
                risk,
                SafetyDecision.BLOCKED,
                f"Recovery action limit of {limits.max_actions_per_incident} per incident has been reached.",
            )
        if last_action_at is not None and limits.cooldown_seconds > 0:
            previous = last_action_at
            if previous.tzinfo is None:
                previous = previous.replace(tzinfo=now.tzinfo)
            if now - previous < timedelta(seconds=limits.cooldown_seconds):
                return SafetyEvaluation(
                    risk,
                    SafetyDecision.BLOCKED,
                    f"Recovery cooldown of {limits.cooldown_seconds} seconds has not elapsed.",
                )
        if risk is RiskLevel.HIGH:
            return SafetyEvaluation(
                risk,
                SafetyDecision.BLOCKED,
                "High-risk actions are blocked from automatic execution.",
            )
        if risk is RiskLevel.MEDIUM:
            return SafetyEvaluation(
                risk,
                SafetyDecision.PENDING_APPROVAL,
                "Medium-risk action requires an explicit human approval before execution.",
            )
        return SafetyEvaluation(
            risk,
            SafetyDecision.ALLOWED,
            "Allowlisted low-risk simulated action passed all policy checks.",
        )
