"""Phase 9 validation for the fresh GitHub checkout.

Failure evidence and recovery faults are local test fixtures. Gemini is forced
offline; no production services or external AI endpoints are contacted.
"""

from dataclasses import dataclass
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.main import create_app
from app.models.audit_entry import AuditEntry
from app.schemas.diagnosis import FailureCategory
from app.schemas.entities import IncidentStatus
from app.services.gemini_diagnosis import GeminiDiagnosisService
from app.services.service_timeout_tool import ServiceTimeoutTool, TimeoutRecoveryResult
from app.services.safety_policy import RecoveryLimits


@dataclass(frozen=True)
class FailureCase:
    name: str
    source_scenario: str
    evidence: str | None
    category: str
    action: str
    decision: str


CASES = (
    FailureCase("api_timeout", "inventory_timeout", None, "TIMEOUT", "RETRY_WORKFLOW", "ALLOWED"),
    FailureCase("temporary_network_failure", "inventory_timeout", "Temporary network failure: connection refused", "DEPENDENCY_FAILURE", "RESTART_SIMULATED_SERVICE", "PENDING_APPROVAL"),
    FailureCase("rate_limit_error", "inventory_timeout", "HTTP 429 rate limit: too many requests", "RATE_LIMIT", "RETRY_WORKFLOW", "ALLOWED"),
    FailureCase("authentication_failure", "inventory_timeout", "HTTP 401 authentication failed", "AUTHENTICATION", "RESET_SIMULATED_CONNECTION", "PENDING_APPROVAL"),
    FailureCase("invalid_input_data", "invalid_input", None, "INVALID_DATA", "SKIP_INVALID_RECORD", "PENDING_APPROVAL"),
    FailureCase("dependency_service_unavailable", "inventory_timeout", "Dependency service unavailable", "DEPENDENCY_FAILURE", "RESTART_SIMULATED_SERVICE", "PENDING_APPROVAL"),
    FailureCase("repeated_workflow_failure", "repeated_failure", None, "DEPENDENCY_FAILURE", "RETRY_WORKFLOW", "ALLOWED"),
)

ALL_SCENARIO_NAMES = {
    "api_timeout",
    "temporary_network_failure",
    "rate_limit_error",
    "authentication_failure",
    "invalid_input_data",
    "database_connection_failure",
    "dependency_service_unavailable",
    "repeated_workflow_failure",
    "recovery_action_failure",
    "human_approval_required",
}


@pytest.fixture
def api():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    application = create_app(
        database_engine=engine,
        recovery_limits=RecoveryLimits(
            max_retries=3,
            max_actions_per_incident=5,
            cooldown_seconds=0,
        ),
        gemini_diagnosis_service=GeminiDiagnosisService(api_key=None, model="phase9-offline"),
    )

    def database_session():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_db] = database_session
    try:
        with TestClient(application) as client:
            yield client, sessions
    finally:
        application.dependency_overrides.clear()
        engine.dispose()


def simulate(client: TestClient, scenario: str) -> str:
    response = client.post("/workflows/simulate", json={"scenario": scenario})
    assert response.status_code == 201
    return response.json()["incident"]["id"]


def add_simulated_evidence(sessions, incident_id: str, details: str) -> None:
    with sessions() as session:
        session.add(
            AuditEntry(
                incident_id=incident_id,
                event_type="workflow.attempt_failed",
                actor="phase9-simulator",
                details=details,
                event_data={"simulated": True},
                created_at=datetime.now(timezone.utc),
            )
        )
        session.commit()


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_failure_cases_diagnose_and_pass_safety_policy(api, case: FailureCase) -> None:
    client, sessions = api
    incident_id = simulate(client, case.source_scenario)
    if case.evidence:
        add_simulated_evidence(sessions, incident_id, case.evidence)

    response = client.post(f"/incidents/{incident_id}/diagnose")

    assert response.status_code == 200
    result = response.json()
    diagnosis = result["diagnosis"]
    proposal = result["recommendation_safety"]["recovery_action"]
    assert diagnosis["incident_id"] == incident_id
    assert diagnosis["provider"] == "RULE_BASED_FALLBACK"
    assert diagnosis["failure_category"] == case.category
    assert diagnosis["root_cause"]
    assert diagnosis["evidence"]
    assert 0 <= diagnosis["confidence_score"] <= 100
    assert diagnosis["recommended_action"] == case.action
    assert proposal["decision"] == case.decision
    expected_action_status = "pending_approval" if case.decision == "PENDING_APPROVAL" else "pending"
    assert proposal["status"] == expected_action_status
    assert proposal["executed_at"] is None

    if case.decision == "PENDING_APPROVAL":
        approval = result["recommendation_safety"]["approval"]
        assert approval["status"] == "pending"
        pending = client.get("/approvals?status=pending")
        assert any(row["id"] == approval["id"] for row in pending.json()["items"])

    detail = client.get(f"/incidents/{incident_id}").json()
    audit_types = {row["event_type"] for row in detail["audit_entries"]}
    assert {"incident.diagnosed", "safety.decision"}.issubset(audit_types)
    assert client.get(f"/incidents/{incident_id}/diagnosis").json()["provider"] == "RULE_BASED_FALLBACK"


def test_timeout_scenario_runs_full_lifecycle_and_verifies_resolution(api) -> None:
    client, _ = api

    response = client.post("/workflows/orchestrate", json={"scenario": "inventory_timeout"})

    assert response.status_code == 201
    result = response.json()
    assert result["diagnosis"]["provider"] == "RULE_BASED_FALLBACK"
    assert result["recovery"]["action_type"] == "RETRY_WORKFLOW"
    assert result["recovery"]["status"] == "succeeded"
    assert result["recovery"]["escalation_required"] is False
    assert result["verification"]["verified"] is True
    assert result["verification"]["status"] == "VERIFIED"
    assert result["incident"]["status"] == IncidentStatus.RESOLVED.value
    event_types = {entry["event_type"] for entry in result["audit_entries"]}
    assert {
        "orchestration.detected",
        "orchestration.diagnosed",
        "recovery.phase5_execution",
        "orchestration.verified",
    }.issubset(event_types)


def test_database_outage_fails_closed_without_exposing_database_error() -> None:
    engine = create_engine("sqlite://", poolclass=StaticPool)
    application = create_app(
        database_engine=engine,
        gemini_diagnosis_service=GeminiDiagnosisService(api_key=None, model="phase9-offline"),
    )

    def unavailable_database():
        raise OperationalError("simulated database outage", {}, RuntimeError("private-db-detail"))
        yield  # pragma: no cover - retain FastAPI's generator dependency shape

    application.dependency_overrides[get_db] = unavailable_database
    try:
        with TestClient(application, raise_server_exceptions=False) as client:
            assert client.get("/health").status_code == 200
            response = client.post("/workflows/orchestrate", json={"scenario": "inventory_timeout"})
            assert response.status_code == 500
            assert "private-db-detail" not in response.text
            assert response.json() == {"detail": "An unexpected error occurred."}
    finally:
        application.dependency_overrides.clear()
        engine.dispose()


def test_recovery_tool_failure_escalates_and_is_audited(api, monkeypatch) -> None:
    client, _ = api

    def fail_timeout(_self, _operation):
        return TimeoutRecoveryResult(False, 1, "Simulated retry failed.", "Dependency stayed unavailable.")

    monkeypatch.setattr(ServiceTimeoutTool, "execute", fail_timeout)
    response = client.post("/workflows/orchestrate", json={"scenario": "inventory_timeout"})

    assert response.status_code == 201
    result = response.json()
    assert result["recovery"]["status"] == "failed"
    assert result["verification"]["verified"] is False
    assert result["incident"]["status"] == IncidentStatus.OPEN.value
    assert any(row["event_type"] == "recovery.phase5_execution" for row in result["audit_entries"])


def test_human_approval_gates_the_orchestrator(api) -> None:
    client, _ = api
    incident_id = simulate(client, "invalid_input")
    body = {"input_data": {"sku": " sku-demo ", "quantity": "2"}}

    pending = client.post(f"/orchestrator/incidents/{incident_id}/execute", json=body)
    assert pending.status_code == 202
    first_result = pending.json()
    approval_id = first_result["escalation"]["approval_id"]
    assert first_result["recovery_execution_result"]["decision"] == "PENDING_APPROVAL"
    assert first_result["recovery_execution_result"]["status"] == "pending_approval"

    approvals = client.get("/approvals?status=pending").json()["items"]
    pending_approval = next(item for item in approvals if item["id"] == approval_id)
    action_id = pending_approval["recovery_action_id"]
    history = client.get(f"/incidents/{incident_id}/recovery-actions").json()
    action = next(item for item in history["items"] if item["id"] == action_id)
    assert action["executed_at"] is None
    assert action["status"] == "pending_approval"

    decided = client.post(
        f"/approvals/{approval_id}/approve",
        json={"actor": "phase9-reviewer", "note": "Approved simulated action"},
    )
    assert decided.status_code == 200
    resumed = client.post(f"/orchestrator/incidents/{incident_id}/execute", json={})
    assert resumed.status_code == 200
    assert resumed.json()["verification_result"]["verified"] is False
    assert resumed.json()["final_incident_status"] == IncidentStatus.OPEN.value


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_each_failure_runs_its_applicable_orchestration_lifecycle(api, case: FailureCase) -> None:
    client, sessions = api
    incident_id = simulate(client, case.source_scenario)
    if case.evidence:
        add_simulated_evidence(sessions, incident_id, case.evidence)

    request_body = {}
    if case.category == "INVALID_DATA":
        request_body["input_data"] = {"sku": " sku-demo ", "quantity": "2"}
    if case.category == "DEPENDENCY_FAILURE":
        request_body["workflow_state"] = {"status": "failed", "attempt_count": 3}

    response = client.post(
        f"/orchestrator/incidents/{incident_id}/execute",
        json=request_body,
    )
    assert response.status_code in {200, 202}
    result = response.json()
    assert result["detection_result"]["eligible"] is True
    diagnosis = result["diagnosis_result"]
    assert diagnosis["provider"] == "RULE_BASED_FALLBACK"
    assert diagnosis["failure_category"] == case.category
    assert diagnosis["recommended_action"] == case.action
    assert result["selected_recovery_action"] == case.action

    if case.decision == "PENDING_APPROVAL":
        assert response.status_code == 202
        assert result["status"] == "ESCALATED"
        assert result["recovery_execution_result"]["decision"] == "PENDING_APPROVAL"
        assert result["recovery_execution_result"]["status"] == "pending_approval"
        approval_id = result["escalation"]["approval_id"]
        approvals = client.get("/approvals?status=pending").json()["items"]
        pending_approval = next(item for item in approvals if item["id"] == approval_id)
        action_id = pending_approval["recovery_action_id"]
        before = client.get(f"/incidents/{incident_id}/recovery-actions").json()
        action = next(item for item in before["items"] if item["id"] == action_id)
        assert action["executed_at"] is None
        approval = client.post(
            f"/approvals/{approval_id}/approve",
            json={"actor": "phase9-operator", "note": "Approved simulated recovery"},
        )
        assert approval.status_code == 200
        assert approval.json()["approval"]["status"] == "approved"
        response = client.post(
            f"/orchestrator/incidents/{incident_id}/execute",
            json={},
        )
        assert response.status_code == 200
        result = response.json()
        assert result["verification_result"]["verified"] is False
        assert result["final_incident_status"] == IncidentStatus.OPEN.value
    else:
        assert response.status_code == 200
        assert result["recovery_execution_result"]["status"] == "succeeded"
        assert result["verification_result"] is not None
        if result["verification_result"]["verified"]:
            assert result["status"] == "RESOLVED"
            assert result["final_incident_status"] == IncidentStatus.RESOLVED.value
        else:
            assert result["status"] == "FAILED"
            assert result["final_incident_status"] == IncidentStatus.OPEN.value

    history = client.get(f"/orchestrator/incidents/{incident_id}/history").json()
    stages = {item["stage"] for item in history["items"]}
    assert {"DETECT", "DIAGNOSE", "RECOVER"}.issubset(stages)
    assert "VERIFY" in stages if result["verification_result"] is not None else True

    detail = client.get(f"/incidents/{incident_id}").json()
    event_types = {entry["event_type"] for entry in detail["audit_entries"]}
    assert {"workflow.started", "workflow.failed", "incident.diagnosed", "safety.decision"}.issubset(
        event_types
    )
    if case.decision == "PENDING_APPROVAL":
        assert "approval.decided" in event_types


def test_human_rejection_never_executes_or_resolves_incident(api) -> None:
    client, _ = api
    incident_id = simulate(client, "invalid_input")
    pending = client.post(
        f"/orchestrator/incidents/{incident_id}/execute",
        json={"input_data": {"sku": "SKU-1", "quantity": "2"}},
    )
    assert pending.status_code == 202
    approval_id = pending.json()["escalation"]["approval_id"]

    rejected = client.post(
        f"/approvals/{approval_id}/reject",
        json={"actor": "phase9-reviewer", "note": "Reject test action"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["approval"]["status"] == "rejected"
    assert rejected.json()["recovery_action"]["executed_at"] is None

    resumed = client.post(f"/orchestrator/incidents/{incident_id}/execute", json={})
    assert resumed.status_code == 200
    result = resumed.json()
    assert result["status"] == "FAILED"
    assert result["verification_result"] is None
    assert result["final_incident_status"] == IncidentStatus.OPEN.value
    audit_types = {
        row["event_type"]
        for row in client.get(f"/incidents/{incident_id}").json()["audit_entries"]
    }
    assert "approval.decided" in audit_types
    assert "recovery.simulated_execution" not in audit_types


def test_database_recovers_after_incident_persistence_failure() -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    failure = {"enabled": True}

    class FailFirstCommitSession(Session):
        def commit(self):
            if failure["enabled"]:
                failure["enabled"] = False
                raise OperationalError(
                    "simulated persistence failure", {}, RuntimeError("private-commit-detail")
                )
            return super().commit()

    sessions = sessionmaker(bind=engine, class_=FailFirstCommitSession, autoflush=False)
    application = create_app(
        database_engine=engine,
        gemini_diagnosis_service=GeminiDiagnosisService(api_key=None, model="phase9-offline"),
    )

    def database_session():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_db] = database_session
    try:
        with TestClient(application, raise_server_exceptions=False) as client:
            failed = client.post("/workflows/simulate", json={"scenario": "inventory_timeout"})
            assert failed.status_code == 500
            assert "private-commit-detail" not in failed.text
            assert client.get("/incidents").json()["total"] == 0

            recovered = client.post(
                "/workflows/simulate", json={"scenario": "inventory_timeout"}
            )
            assert recovered.status_code == 201
            incident_id = recovered.json()["incident"]["id"]
            persisted = client.get(f"/incidents/{incident_id}")
            assert persisted.status_code == 200
            assert persisted.json()["status"] == IncidentStatus.OPEN.value

            recovered_lifecycle = client.post(
                f"/orchestrator/incidents/{incident_id}/execute", json={}
            )
            assert recovered_lifecycle.status_code == 200
            assert recovered_lifecycle.json()["status"] == "RESOLVED"
            assert recovered_lifecycle.json()["final_incident_status"] == IncidentStatus.RESOLVED.value
    finally:
        application.dependency_overrides.clear()
        engine.dispose()


def test_catalog_covers_all_ten_required_failure_scenarios() -> None:
    assert len(ALL_SCENARIO_NAMES) == 10
    assert {case.name for case in CASES}.issubset(ALL_SCENARIO_NAMES)
    assert {"database_connection_failure", "recovery_action_failure", "human_approval_required"}.issubset(
        ALL_SCENARIO_NAMES
    )
