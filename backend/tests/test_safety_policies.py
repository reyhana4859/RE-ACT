"""Tests for policy enforcement and the human approval workflow."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.main import create_app
from app.services.safety_policy import RecoveryLimits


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


def create_incident(client: TestClient, scenario: str = "inventory_timeout") -> str:
    response = client.post("/workflows/simulate", json={"scenario": scenario})
    assert response.status_code == 201
    return response.json()["incident"]["id"]


def evaluate(client: TestClient, incident_id: str, action_type: str):
    return client.post(
        f"/incidents/{incident_id}/recovery-actions/evaluate",
        json={"action_type": action_type},
    )


def test_allowlisted_low_risk_action_is_simulated(client: TestClient) -> None:
    incident_id = create_incident(client)

    response = evaluate(client, incident_id, "RETRY_WORKFLOW")

    assert response.status_code == 201
    action = response.json()["recovery_action"]
    assert action["decision"] == "ALLOWED"
    assert action["risk_level"] == "LOW"
    assert action["status"] == "succeeded"
    assert action["executed_at"] is not None
    assert "no workflow was contacted" in action["result"]


@pytest.mark.parametrize(
    ("action_type", "expected_reason"),
    [
        ("UNKNOWN_ACTION", "not in the explicit"),
        ("DELETE_PRODUCTION_DATA", "destructive"),
    ],
)
def test_unknown_and_high_risk_actions_are_blocked(
    client: TestClient, action_type: str, expected_reason: str
) -> None:
    incident_id = create_incident(client)

    response = evaluate(client, incident_id, action_type)

    assert response.status_code == 201
    action = response.json()["recovery_action"]
    assert action["decision"] == "BLOCKED"
    assert action["risk_level"] == "HIGH"
    assert action["status"] == "blocked"
    assert action["executed_at"] is None
    assert expected_reason in action["reason"]


def test_medium_risk_waits_for_human_approval_then_runs_simulated_action(
    client: TestClient,
) -> None:
    incident_id = create_incident(client)
    evaluation = evaluate(client, incident_id, "RESTART_SIMULATED_SERVICE").json()
    action = evaluation["recovery_action"]
    approval = evaluation["approval"]

    assert action["decision"] == "PENDING_APPROVAL"
    assert action["status"] == "pending_approval"
    assert action["executed_at"] is None
    assert approval["status"] == "pending"

    pending = client.get("/approvals?status=pending")
    assert pending.status_code == 200
    assert pending.json()["total"] == 1

    approved = client.post(
        f"/approvals/{approval['id']}/approve",
        json={"actor": "operator-1", "note": "Reviewed simulated impact"},
    )
    assert approved.status_code == 200
    assert approved.json()["approval"]["status"] == "approved"
    assert approved.json()["approval"]["decided_by"] == "operator-1"
    assert approved.json()["approval"]["decided_at"] is not None
    assert approved.json()["recovery_action"]["executed_at"] is not None
    assert "no service was restarted" in approved.json()["recovery_action"]["result"]


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_duplicate_approval_decision_returns_conflict(client: TestClient, decision: str) -> None:
    incident_id = create_incident(client)
    approval_id = evaluate(client, incident_id, "RESET_SIMULATED_CONNECTION").json()["approval"]["id"]
    endpoint = f"/approvals/{approval_id}/{decision}"
    first = client.post(endpoint, json={"actor": "operator-2"})
    second = client.post(endpoint, json={"actor": "operator-3"})

    assert first.status_code == 200
    assert second.status_code == 409
    action = first.json()["recovery_action"]
    if decision == "reject":
        assert action["status"] == "rejected"
        assert action["executed_at"] is None
    else:
        assert action["status"] == "succeeded"
        assert action["executed_at"] is not None


def test_allowlisted_action_for_wrong_incident_scenario_is_blocked(client: TestClient) -> None:
    incident_id = create_incident(client, "invalid_input")

    response = evaluate(client, incident_id, "RETRY_WORKFLOW")

    action = response.json()["recovery_action"]
    assert action["decision"] == "BLOCKED"
    assert action["risk_level"] == "LOW"
    assert "not approved for incident scenario" in action["reason"]
    assert action["executed_at"] is None


def test_retry_limit_blocks_fourth_retry(client: TestClient) -> None:
    incident_id = create_incident(client, "repeated_failure")

    outcomes = [evaluate(client, incident_id, "RETRY_WORKFLOW").json()["recovery_action"] for _ in range(4)]

    assert [outcome["decision"] for outcome in outcomes] == [
        "ALLOWED",
        "ALLOWED",
        "ALLOWED",
        "BLOCKED",
    ]
    assert "Retry limit of 3" in outcomes[-1]["reason"]


def test_maximum_recovery_action_count_is_enforced() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    app = create_app(
        database_engine=engine,
        recovery_limits=RecoveryLimits(
            max_retries=10,
            max_actions_per_incident=5,
            cooldown_seconds=0,
        ),
    )
    def override_get_db():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            incident_id = create_incident(test_client, "repeated_failure")
            outcomes = [
                evaluate(test_client, incident_id, "RETRY_WORKFLOW").json()["recovery_action"]
                for _ in range(6)
            ]
            assert [item["decision"] for item in outcomes] == [
                "ALLOWED", "ALLOWED", "ALLOWED", "ALLOWED", "ALLOWED", "BLOCKED"
            ]
            assert "action limit of 5" in outcomes[-1]["reason"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_cooldown_blocks_repeated_recovery_attempt(client: TestClient) -> None:
    client.app.state.recovery_limits = RecoveryLimits(
        max_retries=3,
        max_actions_per_incident=5,
        cooldown_seconds=3600,
    )
    incident_id = create_incident(client, "repeated_failure")

    first = evaluate(client, incident_id, "RETRY_WORKFLOW").json()["recovery_action"]
    second = evaluate(client, incident_id, "RETRY_WORKFLOW").json()["recovery_action"]

    assert first["decision"] == "ALLOWED"
    assert second["decision"] == "BLOCKED"
    assert "cooldown" in second["reason"]


def test_policy_decisions_are_written_to_safety_audit(client: TestClient) -> None:
    incident_id = create_incident(client)
    evaluate(client, incident_id, "RETRY_WORKFLOW")
    evaluate(client, incident_id, "RESTART_SIMULATED_SERVICE")
    evaluate(client, incident_id, "UNKNOWN_ACTION")

    response = client.get(f"/safety/audit?incident_id={incident_id}")
    assert response.status_code == 200
    entries = response.json()["items"]
    assert {entry["decision"] for entry in entries} == {
        "ALLOWED", "PENDING_APPROVAL", "BLOCKED"
    }
    assert all(entry["incident_id"] == incident_id for entry in entries)
    assert all(entry["timestamp"] and entry["reason"] for entry in entries)


def test_action_history_contains_blocked_and_allowed_decisions(client: TestClient) -> None:
    incident_id = create_incident(client)
    evaluate(client, incident_id, "RETRY_WORKFLOW")
    evaluate(client, incident_id, "UNKNOWN_ACTION")

    response = client.get(f"/incidents/{incident_id}/recovery-actions")
    assert response.status_code == 200
    assert response.json()["total"] == 2
    assert {row["decision"] for row in response.json()["items"]} == {"ALLOWED", "BLOCKED"}


def test_phase_two_database_migrates_recovery_action_columns() -> None:
    from sqlalchemy import inspect

    from app.db.setup import initialize_database

    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE incidents (id VARCHAR(36) PRIMARY KEY, title VARCHAR(200) NOT NULL, "
                "description TEXT NOT NULL, severity VARCHAR(20) NOT NULL, status VARCHAR(20) NOT NULL, "
                "scenario VARCHAR(40) NOT NULL DEFAULT 'unknown', diagnosis JSON, created_at DATETIME)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE recovery_actions (id VARCHAR(36) PRIMARY KEY, incident_id VARCHAR(36) NOT NULL, "
                "action_type VARCHAR(100) NOT NULL, status VARCHAR(20) NOT NULL, result TEXT NOT NULL, "
                "created_at DATETIME)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE audit_entries (id VARCHAR(36) PRIMARY KEY, event_type VARCHAR(100) NOT NULL, "
                "actor VARCHAR(100) NOT NULL, details TEXT NOT NULL, incident_id VARCHAR(36), "
                "event_data JSON NOT NULL DEFAULT '{}', created_at DATETIME)"
            )
        initialize_database(engine)
        columns = {column["name"] for column in inspect(engine).get_columns("recovery_actions")}
        assert {"risk_level", "decision", "reason", "executed_at"}.issubset(columns)
        assert "approvals" in inspect(engine).get_table_names()
    finally:
        engine.dispose()
