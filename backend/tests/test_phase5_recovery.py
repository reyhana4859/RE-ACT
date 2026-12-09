"""Integration tests for Phase 5 recovery."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.main import create_app
from app.models.incident import Incident


@pytest.fixture
def phase5_context():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    app = create_app(database_engine=engine)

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


def simulate(client: TestClient, scenario: str) -> str:
    response = client.post("/workflows/simulate", json={"scenario": scenario})
    assert response.status_code == 201
    return response.json()["incident"]["id"]


def test_timeout_recovery_executes_and_writes_audit(phase5_context) -> None:
    client, _ = phase5_context
    incident_id = simulate(client, "inventory_timeout")

    response = client.post(f"/incidents/{incident_id}/recover", json={})

    assert response.status_code == 200
    result = response.json()
    assert result["action_type"] == "RETRY_WORKFLOW"
    assert result["status"] == "succeeded"
    assert result["attempts"] == 1
    assert result["escalation_required"] is False

    detail = client.get(f"/incidents/{incident_id}").json()
    event_types = [entry["event_type"] for entry in detail["audit_entries"]]
    assert "recovery.phase5_execution" in event_types


def test_invalid_input_returns_correction_preview_and_audit(phase5_context) -> None:
    client, _ = phase5_context
    incident_id = simulate(client, "invalid_input")

    response = client.post(
        f"/incidents/{incident_id}/recover",
        json={"input_data": {"sku": " sku-100 ", "quantity": "2"}},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "pending_approval"
    assert result["decision"] == "PENDING_APPROVAL"
    assert result["tool_preview"]["success"] is True
    assert result["tool_preview"]["corrected_data"] == {
        "sku": "SKU-100",
        "quantity": 2,
    }

    detail = client.get(f"/incidents/{incident_id}").json()
    event_types = [entry["event_type"] for entry in detail["audit_entries"]]
    assert "recovery.phase5_preview" in event_types


def test_dependency_failure_returns_workflow_reset_preview_and_audit(
    phase5_context,
) -> None:
    client, sessions = phase5_context

    with sessions() as session:
        incident = Incident(
            title="Simulated dependency failure",
            description="Dependency failed in the simulated workflow.",
            severity="high",
            status="open",
            scenario="inventory_timeout",
            diagnosis={
                "failure_category": "DEPENDENCY_FAILURE",
                "requires_human_review": False,
            },
        )
        session.add(incident)
        session.commit()
        incident_id = incident.id

    response = client.post(
        f"/incidents/{incident_id}/recover",
        json={
            "workflow_state": {
                "status": "failed",
                "attempt_count": 4,
                "last_error": "simulated dependency failure",
            }
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "pending_approval"
    assert result["decision"] == "PENDING_APPROVAL"
    assert result["tool_preview"]["success"] is True
    assert result["tool_preview"]["reset_state"] == {
        "status": "pending",
        "attempt_count": 0,
        "last_error": None,
    }

    detail = client.get(f"/incidents/{incident_id}").json()
    event_types = [entry["event_type"] for entry in detail["audit_entries"]]
    assert "recovery.phase5_preview" in event_types