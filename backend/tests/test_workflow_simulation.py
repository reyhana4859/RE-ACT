"""API tests for the three deterministic failure scenarios."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.db.setup import initialize_database
from app.main import create_app


@pytest.fixture
def client():
    """Create an isolated in-memory SQLite database for each test."""
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    test_sessions = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    test_app = create_app(database_engine=test_engine)

    def override_get_db():
        with test_sessions() as session:
            yield session

    test_app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(test_app) as test_client:
            yield test_client
    finally:
        test_app.dependency_overrides.clear()
        test_engine.dispose()


@pytest.mark.parametrize(
    ("scenario", "severity", "attempt_count"),
    [
        ("inventory_timeout", "high", 1),
        ("invalid_input", "medium", 1),
        ("repeated_failure", "critical", 3),
    ],
)
def test_simulation_creates_persisted_incident_and_audit_events(
    client: TestClient,
    scenario: str,
    severity: str,
    attempt_count: int,
) -> None:
    response = client.post(
        "/workflows/simulate",
        json={"scenario": scenario, "workflow_name": "test-inventory-sync"},
    )

    assert response.status_code == 201
    result = response.json()
    incident = result["incident"]
    assert result["workflow"]["status"] == "failed"
    assert result["workflow"]["attempt_count"] == attempt_count
    assert incident["scenario"] == scenario
    assert incident["severity"] == severity
    assert incident["status"] == "open"
    assert incident["diagnosis"]["simulated"] is True
    assert result["diagnosis"]["category"] == scenario.replace("inventory_timeout", "service_timeout")
    assert result["audit_entries"]
    assert all(entry["incident_id"] == incident["id"] for entry in result["audit_entries"])

    listed = client.get("/incidents?status=open")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == incident["id"]

    detail = client.get(f"/incidents/{incident['id']}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "open"
    assert len(detail.json()["audit_entries"]) == len(result["audit_entries"])

    if scenario == "repeated_failure":
        failed_attempts = [
            entry["event_data"]["attempt"]
            for entry in result["audit_entries"]
            if entry["event_type"] == "workflow.attempt_failed"
        ]
        assert failed_attempts == [1, 2, 3]


def test_simulation_rejects_unknown_scenario(client: TestClient) -> None:
    response = client.post("/workflows/simulate", json={"scenario": "production_timeout"})

    assert response.status_code == 422
    assert client.get("/incidents").json()["total"] == 0


def test_incident_detail_returns_404_for_unknown_id(client: TestClient) -> None:
    response = client.get("/incidents/does-not-exist")

    assert response.status_code == 404
    assert response.json()["detail"] == "Incident 'does-not-exist' was not found."


def test_health_endpoint_remains_available(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "react-api"}


def test_database_setup_adds_phase_two_columns_to_phase_one_tables() -> None:
    """Existing Phase 1 SQLite databases gain columns without losing their tables."""
    test_engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        with test_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE incidents ("
                "id VARCHAR(36) PRIMARY KEY, title VARCHAR(200) NOT NULL, "
                "description TEXT NOT NULL, severity VARCHAR(20) NOT NULL, "
                "status VARCHAR(20) NOT NULL, created_at DATETIME)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE audit_entries ("
                "id VARCHAR(36) PRIMARY KEY, event_type VARCHAR(100) NOT NULL, "
                "actor VARCHAR(100) NOT NULL, details TEXT NOT NULL, created_at DATETIME)"
            )

        initialize_database(test_engine)

        inspector = inspect(test_engine)
        incident_columns = {column["name"] for column in inspector.get_columns("incidents")}
        audit_columns = {column["name"] for column in inspector.get_columns("audit_entries")}
        assert {"scenario", "diagnosis"}.issubset(incident_columns)
        assert {"incident_id", "event_data"}.issubset(audit_columns)
    finally:
        test_engine.dispose()
