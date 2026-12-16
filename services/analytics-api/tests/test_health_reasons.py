"""/health says why it is degraded, with short codes only, and stays "ready" when nothing is missing."""

from unittest.mock import PropertyMock, patch

from fastapi.testclient import TestClient

from app.health import HealthInputs
from app.main import app


def _health(*, database: bool, llm: bool, index: bool) -> dict:
    with (
        patch.object(HealthInputs, "database_configured", new_callable=PropertyMock, return_value=database),
        patch.object(HealthInputs, "llm_configured", new_callable=PropertyMock, return_value=llm),
        patch.object(HealthInputs, "context_index_ready", new_callable=PropertyMock, return_value=index),
    ):
        response = TestClient(app).get("/health")
    assert response.status_code == 200
    return response.json()


def test_ready_has_no_reasons():
    body = _health(database=True, llm=True, index=True)
    assert body["status"] == "ready" and body["degraded_reasons"] == []


def test_each_missing_dependency_is_named():
    body = _health(database=False, llm=False, index=False)
    assert body["status"] == "degraded"
    assert body["degraded_reasons"] == ["database_not_configured", "llm_not_configured", "context_index_not_ready"]


def test_single_missing_dependency_is_the_only_reason():
    body = _health(database=True, llm=False, index=True)
    assert body["status"] == "degraded" and body["degraded_reasons"] == ["llm_not_configured"]


def test_azure_openai_settings_count_as_a_configured_llm():
    from app.config import Settings

    azure = Settings(_env_file=None, AZURE_OPENAI_ENDPOINT="https://example.invalid", AZURE_OPENAI_API_KEY="test-key")
    assert HealthInputs(azure).llm_configured is True
    endpoint_only = Settings(
        _env_file=None, AZURE_OPENAI_ENDPOINT="https://example.invalid", ANALYTICS_LLM_API_KEY=None, OPENAI_API_KEY=None
    )
    assert HealthInputs(endpoint_only).llm_configured is False


def test_openai_compatible_key_counts_as_a_configured_llm():
    from app.config import Settings

    keyed = Settings(_env_file=None, ANALYTICS_LLM_API_KEY="test-key")
    assert HealthInputs(keyed).llm_configured is True


def test_retired_v1_routes_answer_404():
    client = TestClient(app)
    assert client.post("/api/v1/analytics/query", json={"query": "Revenue by month"}).status_code == 404
    assert client.get("/api/v1/analytics/schema").status_code == 404
