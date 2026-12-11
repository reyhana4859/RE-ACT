"""Integration tests for the persisted incident orchestration lifecycle."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.main import create_app
from app.models.audit_entry import AuditEntry
from app.models.incident import Incident
from app.models.orchestration_execution import OrchestrationExecution
from app.models.recovery_action import RecoveryAction
from app.models.workflow_execution import WorkflowExecution
from app.schemas.diagnosis import DiagnosisContent, FailureCategory
from app.schemas.entities import IncidentStatus
from app.schemas.orchestration import OrchestrationStage, OrchestrationStatus
from app.services.gemini_diagnosis import GeminiDiagnosisService
from app.services.orchestration_state import (
    InvalidOrchestrationTransition,
    transition,
)
from app.services.safety_policy import RecoveryLimits
from app.services.service_timeout_tool import TimeoutRecoveryResult, ServiceTimeoutTool
from app.services.workflow_simulator import RecoveryRunResult, WorkflowSimulator


def diagnosis(
    *,
    category: FailureCategory = FailureCategory.TIMEOUT,
    confidence: int = 88,
    action: str = "RETRY_WORKFLOW",
    requires_human_review: bool = False,
) -> DiagnosisContent:
    return DiagnosisContent(
        failure_category=category,
        root_cause="A simulated workflow dependency may have failed.",
        evidence=["Persisted simulated workflow failure event."],
        confidence_score=confidence,
        recommended_action=action,
        explanation="This is a hypothesis based on simulated evidence.",
        requires_human_review=requires_human_review,
    )


class FakeDiagnosisProvider:
    def __init__(self, result: DiagnosisContent | Exception):
        self.result = result

    def diagnose(self, _context):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def api(monkeypatch):
    def fast_timeout(_self, operation):
        try:
            return TimeoutRecoveryResult(True, 1, str(operation()))
        except Exception as exc:  # pragma: no cover - recovery service handles its own failures
            return TimeoutRecoveryResult(False, 1, "simulated timeout", str(exc))

    monkeypatch.setattr(ServiceTimeoutTool, "execute", fast_timeout)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    app = create_app(
        database_engine=engine,
        recovery_limits=RecoveryLimits(
            max_retries=3,
            max_actions_per_incident=5,
            cooldown_seconds=0,
        ),
        gemini_diagnosis_service=GeminiDiagnosisService(api_key=None, model="test-model"),
    )

    def override_get_db():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client, sessions
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def create_incident(client: TestClient, scenario: str = "inventory_timeout") -> str:
    response = client.post("/workflows/simulate", json={"scenario": scenario})
    assert response.status_code == 201
    return response.json()["incident"]["id"]


def execute(client: TestClient, incident_id: str, **body):
    return client.post(
        f"/orchestrator/incidents/{incident_id}/execute",
        json=body,
    )


def test_complete_successful_orchestration_and_verified_resolution(api) -> None:
    client, sessions = api
    incident_id = create_incident(client)

    response = execute(client, incident_id)

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == OrchestrationStatus.RESOLVED.value
    assert result["detection_result"]["eligible"] is True
    assert result["diagnosis_result"]["failure_category"] == FailureCategory.TIMEOUT.value
    assert result["selected_recovery_action"] == "RETRY_WORKFLOW"
    assert result["recovery_execution_result"]["status"] == "succeeded"
    assert result["recovery_execution_result"]["workflow_run"]["resolved"] is True
    assert result["verification_result"]["status"] == "verified"
    assert result["final_incident_status"] == IncidentStatus.RESOLVED.value

    with sessions() as session:
        incident = session.get(Incident, incident_id)
        workflow = session.scalar(
            select(WorkflowExecution).where(WorkflowExecution.incident_id == incident_id)
        )
        assert incident.status == IncidentStatus.RESOLVED.value
        assert workflow.status == "succeeded"
        assert workflow.recovery_attempt_count == 1


def test_detection_failure_does_not_call_diagnosis(api) -> None:
    client, sessions = api
    incident_id = create_incident(client)
    with sessions() as session:
        session.execute(
            delete(AuditEntry).where(
                AuditEntry.incident_id == incident_id,
                AuditEntry.event_type == "workflow.failed",
            )
        )
        session.commit()

    response = execute(client, incident_id)

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == OrchestrationStatus.FAILED.value
    assert result["detection_result"]["detected"] is False
    assert result["diagnosis_result"] is None
    assert result["selected_recovery_action"] is None


def test_diagnosis_failure_is_recorded_without_exposing_provider_error(api, monkeypatch) -> None:
    from app.services.rule_based_diagnosis import RuleBasedDiagnosisEngine

    client, _ = api
    incident_id = create_incident(client)

    def fail_diagnosis(_self, _context):
        raise RuntimeError("token=private-value")

    monkeypatch.setattr(RuleBasedDiagnosisEngine, "diagnose", fail_diagnosis)
    response = execute(client, incident_id)

    assert response.status_code == 500
    assert response.json()["detail"] == "Orchestration could not be completed."
    assert "private-value" not in response.text
    status = client.get(f"/orchestrator/incidents/{incident_id}/status").json()
    assert status["status"] == OrchestrationStatus.FAILED.value


def test_inconclusive_diagnosis_escalates_without_recovery(api) -> None:
    client, sessions = api
    incident_id = create_incident(client)
    client.app.state.gemini_diagnosis_service = FakeDiagnosisProvider(
        diagnosis(category=FailureCategory.UNKNOWN, confidence=30, requires_human_review=True)
    )

    response = execute(client, incident_id)

    assert response.status_code == 202
    result = response.json()
    assert result["status"] == OrchestrationStatus.ESCALATED.value
    assert result["selected_recovery_action"] is None
    with sessions() as session:
        assert session.scalar(
            select(OrchestrationExecution).where(
                OrchestrationExecution.incident_id == incident_id
            )
        ).recovery_result is None


def test_unsafe_recovery_action_is_blocked_and_escalated(api) -> None:
    client = api[0]
    incident_id = create_incident(client, "repeated_failure")
    client.app.state.gemini_diagnosis_service = FakeDiagnosisProvider(
        diagnosis(
            category=FailureCategory.DEPENDENCY_FAILURE,
            action="RESTART_SIMULATED_SERVICE",
        )
    )

    response = execute(
        client,
        incident_id,
        workflow_state={"status": "failed", "attempt_count": 3},
    )

    assert response.status_code == 202
    result = response.json()
    assert result["status"] == OrchestrationStatus.ESCALATED.value
    assert result["selected_recovery_action"] == "RESTART_SIMULATED_SERVICE"
    assert result["recovery_execution_result"]["decision"] == "BLOCKED"
    assert result["recovery_execution_result"]["status"] == "blocked"


def test_recovery_approval_is_required_and_resume_does_not_skip_verification(api) -> None:
    client = api[0]
    incident_id = create_incident(client, "invalid_input")

    response = execute(
        client,
        incident_id,
        input_data={"sku": "SKU-1", "quantity": "2"},
    )

    assert response.status_code == 202
    result = response.json()
    assert result["status"] == OrchestrationStatus.ESCALATED.value
    approval_id = result["escalation"]["approval_id"]
    assert approval_id

    approval_response = client.post(
        f"/approvals/{approval_id}/approve",
        json={"actor": "operator-1", "note": "Reviewed simulated correction"},
    )
    assert approval_response.status_code == 200
    resumed = execute(client, incident_id)
    assert resumed.status_code == 200
    assert resumed.json()["status"] == OrchestrationStatus.FAILED.value
    assert resumed.json()["verification_result"]["status"] == "failed"
    assert resumed.json()["final_incident_status"] == IncidentStatus.OPEN.value


def test_successful_recovery_response_with_failed_workflow_state_does_not_resolve(
    api, monkeypatch
) -> None:
    client = api[0]
    incident_id = create_incident(client)

    def leave_workflow_failed(_self, _incident_id, _action_type):
        return RecoveryRunResult(
            attempted=True,
            workflow_execution_id="run-1",
            previous_status="failed",
            workflow_status="failed",
            attempt_count=2,
            resolved=False,
            reason="Simulated verification retry still failed.",
        )

    monkeypatch.setattr(WorkflowSimulator, "run_after_recovery", leave_workflow_failed)
    response = execute(client, incident_id)

    assert response.status_code == 200
    result = response.json()
    assert result["recovery_execution_result"]["status"] == "succeeded"
    assert result["verification_result"]["status"] == "failed"
    assert result["status"] == OrchestrationStatus.FAILED.value
    assert result["final_incident_status"] == IncidentStatus.OPEN.value


def test_failed_recovery_escalates_without_running_verification(api, monkeypatch) -> None:
    client = api[0]
    incident_id = create_incident(client)

    def fail_timeout(_self, _operation):
        return TimeoutRecoveryResult(
            False,
            1,
            "Service timeout recovery failed.",
            "The simulated dependency remained unavailable.",
        )

    monkeypatch.setattr(ServiceTimeoutTool, "execute", fail_timeout)
    response = execute(client, incident_id)

    assert response.status_code == 202
    result = response.json()
    assert result["status"] == OrchestrationStatus.ESCALATED.value
    assert result["recovery_execution_result"]["status"] == "failed"
    assert result["verification_result"] is None


def test_duplicate_execution_is_rejected_without_a_second_recovery(api) -> None:
    client, sessions = api
    incident_id = create_incident(client)
    first = execute(client, incident_id)
    second = execute(client, incident_id)

    assert first.status_code == 200
    assert second.status_code == 409
    with sessions() as session:
        assert len(
            session.scalars(
                select(OrchestrationExecution).where(
                    OrchestrationExecution.incident_id == incident_id
                )
            ).all()
        ) == 1
        assert len(
            session.scalars(
                select(RecoveryAction).where(RecoveryAction.incident_id == incident_id)
            ).all()
        ) == 1


def test_invalid_incident_id_returns_422(api) -> None:
    client = api[0]
    response = execute(client, "not-a-uuid")
    assert response.status_code == 422
    assert response.json()["detail"] == "incident_id must be a valid UUID."


def test_unknown_valid_incident_id_returns_404(api) -> None:
    client = api[0]
    response = execute(client, "00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


def test_invalid_orchestration_transition_is_rejected(api) -> None:
    _, sessions = api
    from app.models.orchestration_execution import OrchestrationExecution

    with sessions() as session:
        execution = OrchestrationExecution(
            incident_id="00000000-0000-0000-0000-000000000001",
            status=OrchestrationStatus.RESOLVED.value,
        )
        with pytest.raises(InvalidOrchestrationTransition):
            transition(
                session,
                execution,
                OrchestrationStatus.RECOVERING,
                stage=OrchestrationStage.RECOVER,
            )


def test_audit_history_is_persisted_in_stage_order(api) -> None:
    client = api[0]
    incident_id = create_incident(client)
    execute(client, incident_id)

    history = client.get(f"/orchestrator/incidents/{incident_id}/history")

    assert history.status_code == 200
    result = history.json()
    assert result["total"] == 5
    assert [item["new_status"] for item in result["items"]] == [
        "DETECTED",
        "DIAGNOSED",
        "RECOVERING",
        "VERIFYING",
        "RESOLVED",
    ]


def test_unexpected_orchestrator_error_is_sanitized_and_persisted(api, monkeypatch) -> None:
    from app.services.orchestrator import IncidentOrchestrator

    client = api[0]
    incident_id = create_incident(client)

    def unexpected(_self, _incident):
        raise RuntimeError("password=private-value")

    monkeypatch.setattr(IncidentOrchestrator, "_detect", unexpected)
    response = execute(client, incident_id)

    assert response.status_code == 500
    assert "private-value" not in response.text
    status = client.get(f"/orchestrator/incidents/{incident_id}/status")
    assert status.json()["status"] == OrchestrationStatus.FAILED.value


def test_missing_workflow_state_fails_detection_and_stays_unresolved(api) -> None:
    client, db_sessions = api
    incident_id = create_incident(client)
    with db_sessions() as session:
        session.execute(
            delete(WorkflowExecution).where(WorkflowExecution.incident_id == incident_id)
        )
        session.commit()

    response = execute(client, incident_id)

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == OrchestrationStatus.FAILED.value
    assert result["detection_result"]["eligible"] is False
    assert result["final_incident_status"] == IncidentStatus.OPEN.value
