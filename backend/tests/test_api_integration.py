"""OpenAPI contract checks for the integrated workflow and incident APIs."""

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.services.gemini_diagnosis import GeminiDiagnosisService


def openapi_paths() -> dict:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    try:
        app = create_app(
            database_engine=engine,
            gemini_diagnosis_service=GeminiDiagnosisService(
                api_key=None,
                model="phase7-contract-test",
            ),
        )
        return app.openapi()["paths"]
    finally:
        engine.dispose()


def test_openapi_registers_workflow_and_incident_orchestration_routes() -> None:
    paths = openapi_paths()
    expected_methods = {
        "/workflows/simulate": {"post"},
        "/workflows/orchestrate": {"post"},
        "/orchestrator/incidents/{incident_id}/execute": {"post"},
        "/orchestrator/incidents/{incident_id}/status": {"get"},
        "/orchestrator/incidents/{incident_id}/history": {"get"},
    }

    for path, methods in expected_methods.items():
        assert path in paths
        assert methods.issubset(paths[path].keys())


def test_openapi_documents_expected_success_and_error_responses() -> None:
    paths = openapi_paths()

    assert "201" in paths["/workflows/simulate"]["post"]["responses"]
    assert "201" in paths["/workflows/orchestrate"]["post"]["responses"]

    execute_responses = paths[
        "/orchestrator/incidents/{incident_id}/execute"
    ]["post"]["responses"]
    assert {"200", "202", "404", "409", "422"}.issubset(execute_responses.keys())

    for path in (
        "/orchestrator/incidents/{incident_id}/status",
        "/orchestrator/incidents/{incident_id}/history",
    ):
        method = "get"
        assert {"200", "404", "422"}.issubset(paths[path][method]["responses"].keys())
