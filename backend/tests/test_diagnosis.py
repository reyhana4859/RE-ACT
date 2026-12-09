"""Mock-only tests for Gemini diagnosis, fallback, persistence, and safety checks."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.core.config import Settings
from app.main import create_app
from app.schemas.diagnosis import (
    DiagnosisContent,
    DiagnosisProvider,
    FailureCategory,
    IncidentDiagnosis,
    InvestigationContext,
    InvestigationLog,
)
from app.services.gemini_diagnosis import (
    GeminiDiagnosisService,
    GeminiInvalidResponseError,
    GeminiNotConfiguredError,
    GeminiProviderError,
    GeminiTimeoutError,
)
from app.services.log_sanitizer import sanitize_data, sanitize_text
from app.services.rule_based_diagnosis import RuleBasedDiagnosisEngine
from app.services.safety_policy import RecoveryLimits


def content(
    *,
    action: str = "RETRY_WORKFLOW",
    category: FailureCategory = FailureCategory.TIMEOUT,
    confidence: int = 86,
) -> DiagnosisContent:
    return DiagnosisContent(
        failure_category=category,
        root_cause="A simulated dependency may not have responded.",
        evidence=["Simulated inventory service exceeded its configured timeout."],
        confidence_score=confidence,
        recommended_action=action,
        explanation="The evidence suggests a likely timeout; this is not verified truth.",
        requires_human_review=False,
    )


class FakeModels:
    def __init__(self, response_text: str | None = None, error: Exception | None = None):
        self.response_text = response_text
        self.error = error
        self.call: dict | None = None

    def generate_content(self, *, model: str, contents: str, config):
        self.call = {"model": model, "contents": contents, "config": config}
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.response_text)


class FakeClient:
    def __init__(self, models: FakeModels):
        self.models = models
        self.closed = False

    def close(self):
        self.closed = True


class FakeDiagnosisProvider:
    def __init__(self, result: DiagnosisContent | Exception):
        self.result = result
        self.received_context: InvestigationContext | None = None

    def diagnose(self, context: InvestigationContext) -> DiagnosisContent:
        self.received_context = context
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def make_client():
    clients: list[TestClient] = []

    def create(provider: GeminiDiagnosisService | FakeDiagnosisProvider | None = None) -> TestClient:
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
            gemini_diagnosis_service=provider
            or GeminiDiagnosisService(api_key=None, model="test-model"),
        )

        def override_get_db():
            with sessions() as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        test_client = TestClient(app)
        test_client.__enter__()
        test_client.__test_engine = engine
        test_client.__test_sessions = sessions
        clients.append(test_client)
        return test_client

    yield create
    for client in clients:
        client.__exit__(None, None, None)
        client.app.dependency_overrides.clear()
        client.__test_engine.dispose()


def create_incident(client: TestClient, scenario: str = "inventory_timeout") -> str:
    response = client.post("/workflows/simulate", json={"scenario": scenario})
    assert response.status_code == 201
    return response.json()["incident"]["id"]


def diagnose(client: TestClient, incident_id: str):
    return client.post(f"/incidents/{incident_id}/diagnose")


def test_gemini_success_uses_official_structured_schema_without_network() -> None:
    response_payload = content().model_dump_json()
    models = FakeModels(response_text=response_payload)
    client = FakeClient(models)
    client_factory = Mock(return_value=client)
    service = GeminiDiagnosisService(
        api_key="unit-test-key",
        model="test-model",
        timeout_seconds=1.25,
        client_factory=client_factory,
    )
    context = InvestigationContext(
        incident_id="incident-1",
        incident_type="inventory_timeout",
        title="Inventory timeout",
        description="Request timed out api_key=test-secret user@example.com",
        incident_status="open",
        workflow_status="failed",
        failed_service="inventory",
        error_messages=["Simulated timeout"],
    )

    result = service.diagnose(context)

    assert result == content()
    client_factory.assert_called_once_with("unit-test-key", 1250)
    assert models.call["model"] == "test-model"
    assert models.call["config"].response_mime_type == "application/json"
    assert models.call["config"].response_schema is DiagnosisContent
    assert "workflow status" not in models.call["contents"].lower() or "failed" in models.call["contents"]
    assert "test-secret" not in models.call["contents"]
    assert "user@example.com" not in models.call["contents"]
    assert "[REDACTED]" in models.call["contents"]
    assert client.closed is True


def test_missing_api_key_does_not_create_client() -> None:
    factory = Mock()
    service = GeminiDiagnosisService(
        api_key=None,
        model="test-model",
        client_factory=factory,
    )

    with pytest.raises(GeminiNotConfiguredError):
        service.diagnose(
            InvestigationContext(
                incident_id="i",
                incident_type="unknown",
                title="t",
                description="",
                incident_status="open",
                workflow_status="failed",
                failed_service="unknown",
            )
        )
    factory.assert_not_called()


def test_gemini_key_model_and_timeout_load_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "mock-model")
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDS", "4.5")
    config = Settings(_env_file=None)

    service = GeminiDiagnosisService.from_settings(config)

    assert service.is_configured is True
    assert service.model == "mock-model"
    assert service.timeout_seconds == 4.5
    assert "test-only-gemini-key" not in repr(config.gemini_api_key)


@pytest.mark.parametrize(
    ("response_text", "error", "expected_error"),
    [
        (None, RuntimeError("provider failed with private token=should-not-log"), GeminiProviderError),
        ("not json", None, GeminiInvalidResponseError),
        (
            json.dumps(
                {
                    **content().model_dump(mode="json"),
                    "confidence_score": 101,
                }
            ),
            None,
            GeminiInvalidResponseError,
        ),
        (None, TimeoutError("request timeout"), GeminiTimeoutError),
    ],
)
def test_gemini_failure_shapes_are_classified_without_raw_exception_details(
    response_text: str | None,
    error: Exception | None,
    expected_error: type[Exception],
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient(FakeModels(response_text=response_text, error=error))
    service = GeminiDiagnosisService(
        api_key="unit-test-key",
        model="test-model",
        client_factory=lambda _key, _timeout: client,
    )

    with pytest.raises(expected_error):
        service.diagnose(
            InvestigationContext(
                incident_id="i",
                incident_type="inventory_timeout",
                title="timeout",
                description="",
                incident_status="open",
                workflow_status="failed",
                failed_service="inventory",
            )
        )
    assert "should-not-log" not in caplog.text
    assert client.closed is True


@pytest.mark.parametrize(
    ("scenario", "messages", "expected"),
    [
        ("inventory_timeout", [], FailureCategory.TIMEOUT),
        ("unknown", ["HTTP 401 Unauthorized"], FailureCategory.AUTHENTICATION),
        ("unknown", ["HTTP 429 too many requests"], FailureCategory.RATE_LIMIT),
        ("invalid_input", ["Pydantic validation failed: quantity must be greater than 0"], FailureCategory.INVALID_DATA),
        ("repeated_failure", ["workflow.attempt_failed dependency unavailable"], FailureCategory.DEPENDENCY_FAILURE),
        ("unknown", ["unrecognized simulated failure"], FailureCategory.UNKNOWN),
    ],
)
def test_rule_based_fallback_classifies_all_supported_categories(
    scenario: str,
    messages: list[str],
    expected: FailureCategory,
) -> None:
    context = InvestigationContext(
        incident_id="i",
        incident_type=scenario,
        title="Test incident",
        description="",
        incident_status="open",
        workflow_status="failed",
        failed_service="demo-service",
        error_messages=messages,
        workflow_logs=[
            InvestigationLog(event_type="test", message=message)
            for message in messages
        ],
    )

    result = RuleBasedDiagnosisEngine().diagnose(context)

    assert result.failure_category is expected
    assert result.confidence_score in range(0, 101)
    assert result.recommended_action in {
        "RETRY_WORKFLOW",
        "RESTART_SIMULATED_SERVICE",
        "RESET_SIMULATED_CONNECTION",
        "SKIP_INVALID_RECORD",
    }
    assert "not a verified cause" in result.explanation


def test_confidence_score_is_range_validated() -> None:
    with pytest.raises(ValidationError):
        content(confidence=101)
    with pytest.raises(ValidationError):
        content(confidence=-1)


def test_diagnosis_response_uses_provider_and_reads_older_provider_field() -> None:
    payload = {
        **content().model_dump(mode="json"),
        "incident_id": "incident-1",
        "diagnosis_provider": "GEMINI",
        "diagnosed_at": "2026-12-09T10:00:00Z",
    }

    result = IncidentDiagnosis.model_validate(payload)

    assert result.provider is DiagnosisProvider.GEMINI
    assert result.model_dump(mode="json")["provider"] == "GEMINI"


def test_no_key_uses_fallback_and_persists_diagnosis(make_client) -> None:
    client = make_client()
    incident_id = create_incident(client)

    response = diagnose(client, incident_id)

    assert response.status_code == 200
    result = response.json()["diagnosis"]
    assert result["provider"] == DiagnosisProvider.RULE_BASED_FALLBACK.value
    assert result["failure_category"] == FailureCategory.TIMEOUT.value
    assert result["incident_id"] == incident_id
    persisted = client.get(f"/incidents/{incident_id}/diagnosis")
    assert persisted.status_code == 200
    assert persisted.json() == result
    incident_detail = client.get(f"/incidents/{incident_id}")
    assert incident_detail.status_code == 200
    assert incident_detail.json()["diagnosis"]["provider"] == "RULE_BASED_FALLBACK"


@pytest.mark.parametrize(
    "failure",
    [
        GeminiProviderError("safe"),
        GeminiNotConfiguredError("safe"),
        GeminiInvalidResponseError("safe"),
        GeminiTimeoutError("safe"),
    ],
)
def test_unavailable_or_invalid_gemini_uses_rule_fallback(make_client, failure: Exception) -> None:
    client = make_client(FakeDiagnosisProvider(failure))
    incident_id = create_incident(client)

    response = diagnose(client, incident_id)

    assert response.status_code == 200
    assert response.json()["diagnosis"]["provider"] == "RULE_BASED_FALLBACK"


def test_valid_gemini_diagnosis_is_returned_as_gemini(make_client) -> None:
    fake = FakeDiagnosisProvider(content())
    client = make_client(fake)
    incident_id = create_incident(client)

    response = diagnose(client, incident_id)

    assert response.status_code == 200
    assert response.json()["diagnosis"]["provider"] == "GEMINI"
    assert fake.received_context.incident_type == "inventory_timeout"
    assert fake.received_context.workflow_status == "failed"
    assert fake.received_context.workflow_logs


@pytest.mark.parametrize(
    ("action", "decision", "status", "approval_required"),
    [
        ("RETRY_WORKFLOW", "ALLOWED", "pending", False),
        ("RESTART_SIMULATED_SERVICE", "PENDING_APPROVAL", "pending_approval", True),
        ("DELETE_PRODUCTION_DATA", "BLOCKED", "blocked", False),
    ],
)
def test_diagnosis_recommendations_pass_phase_three_policy_without_execution(
    make_client,
    action: str,
    decision: str,
    status: str,
    approval_required: bool,
) -> None:
    client = make_client(FakeDiagnosisProvider(content(action=action)))
    incident_id = create_incident(client)

    response = diagnose(client, incident_id)

    assert response.status_code == 200
    diagnosis = response.json()["diagnosis"]
    safety = response.json()["recommendation_safety"]
    recovery = safety["recovery_action"]
    assert recovery["decision"] == decision
    assert recovery["status"] == status
    assert recovery["executed_at"] is None
    assert (safety["approval"] is not None) is approval_required
    if approval_required:
        assert safety["approval"]["status"] == "pending"
        assert diagnosis["requires_human_review"] is True
    if decision == "BLOCKED":
        assert diagnosis["requires_human_review"] is True

    detail = client.get(f"/incidents/{incident_id}").json()
    assert not any(entry["event_type"] == "recovery.simulated_execution" for entry in detail["audit_entries"])
    assert any(entry["event_type"] == "safety.decision" for entry in detail["audit_entries"])
    assert any(entry["event_type"] == "incident.diagnosed" for entry in detail["audit_entries"])


def test_diagnosis_context_masks_credentials_and_email_before_model_call() -> None:
    assert sanitize_text("token=abc123 Bearer xyz. user@example.com") == (
        "token=[REDACTED] Bearer [REDACTED]. [REDACTED_EMAIL]"
    )
    assert sanitize_data({"password": "private", "message": "api_key: abc123"}) == {
        "password": "[REDACTED]",
        "message": "api_key: [REDACTED]",
    }


def test_investigation_sanitizes_saved_logs_before_passing_them_to_provider(make_client) -> None:
    from app.models.audit_entry import AuditEntry

    provider = FakeDiagnosisProvider(content())
    client = make_client(provider)
    incident_id = create_incident(client)
    with client.__test_sessions() as session:
        session.add(
            AuditEntry(
                incident_id=incident_id,
                event_type="workflow.attempt_failed",
                actor="test",
                details="password=hunter2 contact operator@example.com",
                event_data={"GEMINI_API_KEY": "do-not-send-this"},
            )
        )
        session.commit()

    response = diagnose(client, incident_id)

    assert response.status_code == 200
    serialized_context = provider.received_context.model_dump_json()
    assert "hunter2" not in serialized_context
    assert "operator@example.com" not in serialized_context
    assert "do-not-send-this" not in serialized_context
    assert "[REDACTED]" in serialized_context


def test_low_confidence_diagnosis_marks_human_review(make_client) -> None:
    client = make_client(FakeDiagnosisProvider(content(confidence=40)))
    incident_id = create_incident(client)

    response = diagnose(client, incident_id)

    assert response.status_code == 200
    assert response.json()["diagnosis"]["requires_human_review"] is True
