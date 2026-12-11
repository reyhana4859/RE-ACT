"""End-to-end tests for the Phase 6 workflow orchestrator."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.main import create_app
from app.services.gemini_diagnosis import GeminiDiagnosisService
from app.services.safety_policy import RecoveryLimits
from app.services.service_timeout_tool import (
    ServiceTimeoutTool,
    TimeoutRecoveryResult,
)
from app.services.workflow_simulator import RecoveryRunResult, WorkflowSimulator


@pytest.fixture
def client():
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
        gemini_diagnosis_service=GeminiDiagnosisService(
            api_key=None,
            model="phase6-test",
        ),
    )

    def override_get_db():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_orchestrator_verifies_successful_timeout_recovery(client: TestClient) -> None:
    response = client.post(
        "/workflows/orchestrate",
        json={"scenario": "inventory_timeout"},
    )

    assert response.status_code == 201
    result = response.json()
    assert result["workflow"]["simulated"] is True
    assert result["workflow"]["status"] == "succeeded"
    assert result["workflow"]["attempt_count"] == 2
    assert result["diagnosis"]["failure_category"] == "TIMEOUT"
    assert result["diagnosis"]["provider"] == "RULE_BASED_FALLBACK"
    assert result["recovery"]["action_type"] == "RETRY_WORKFLOW"
    assert result["recovery"]["status"] == "succeeded"
    assert result["verification"]["status"] == "VERIFIED"
    assert result["verification"]["verified"] is True
    assert result["verification"]["audit_confirmed"] is True
    assert result["verification"]["workflow_status"] == "succeeded"
    assert result["verification"]["workflow_state_confirmed"] is True
    assert result["incident"]["status"] == "resolved"

    event_types = [
        event["event_type"]
        for event in result["audit_entries"]
    ]
    assert "orchestration.detected" in event_types
    assert "orchestration.diagnosed" in event_types
    assert "recovery.phase5_execution" in event_types
    assert "workflow.recovery_attempt" in event_types
    assert "orchestration.recovery_finished" in event_types
    assert "orchestration.verified" in event_types


def test_orchestrator_keeps_medium_risk_correction_pending(
    client: TestClient,
) -> None:
    response = client.post(
        "/workflows/orchestrate",
        json={
            "scenario": "invalid_input",
            "input_data": {"sku": " sku-100 ", "quantity": "2"},
        },
    )

    assert response.status_code == 201
    result = response.json()
    assert result["diagnosis"]["failure_category"] == "INVALID_DATA"
    assert result["recovery"]["decision"] == "PENDING_APPROVAL"
    assert result["recovery"]["tool_preview"]["success"] is True
    assert result["recovery"]["tool_preview"]["corrected_data"] == {
        "sku": "SKU-100",
        "quantity": 2,
    }
    assert result["verification"]["status"] == "AWAITING_APPROVAL"
    assert result["verification"]["verified"] is False
    assert result["incident"]["status"] == "open"

    event_types = [
        event["event_type"]
        for event in result["audit_entries"]
    ]
    assert "recovery.phase5_preview" in event_types
    assert "orchestration.verified" in event_types
    assert "recovery.phase5_execution" not in event_types


def test_orchestrator_does_not_resolve_incident_after_recovery_failure(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_timeout(
        self: ServiceTimeoutTool,
        operation,
    ) -> TimeoutRecoveryResult:
        return TimeoutRecoveryResult(
            success=False,
            attempts=1,
            result="Service timeout recovery failed.",
            failure_reason="The simulated service timed out again.",
        )

    monkeypatch.setattr(ServiceTimeoutTool, "execute", fail_timeout)

    response = client.post(
        "/workflows/orchestrate",
        json={"scenario": "inventory_timeout"},
    )

    assert response.status_code == 201
    result = response.json()
    assert result["recovery"]["status"] == "failed"
    assert result["verification"]["status"] == "FAILED"
    assert result["verification"]["verified"] is False
    assert result["verification"]["audit_confirmed"] is True
    assert result["incident"]["status"] == "open"


def test_successful_recovery_with_failed_workflow_verification_keeps_incident_open(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def keep_simulated_workflow_failed(
        _self: WorkflowSimulator,
        _incident_id: str,
        _action_type: str,
    ) -> RecoveryRunResult:
        return RecoveryRunResult(
            attempted=True,
            workflow_execution_id="run-1",
            previous_status="failed",
            workflow_status="failed",
            attempt_count=2,
            resolved=False,
            reason="The simulated workflow remained failed.",
        )

    monkeypatch.setattr(
        WorkflowSimulator,
        "run_after_recovery",
        keep_simulated_workflow_failed,
    )

    response = client.post(
        "/workflows/orchestrate",
        json={"scenario": "inventory_timeout"},
    )

    assert response.status_code == 201
    result = response.json()
    assert result["recovery"]["status"] == "succeeded"
    assert result["workflow"]["status"] == "failed"
    assert result["verification"]["status"] == "FAILED"
    assert result["verification"]["verified"] is False
    assert result["verification"]["workflow_state_confirmed"] is False
    assert result["incident"]["status"] == "open"
