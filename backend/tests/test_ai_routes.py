"""Tests for AI Chat API routes (/api/ai/chat)."""

from unittest.mock import MagicMock
from fastapi.testclient import TestClient

from app.main import app
from app.services.llm_service import (
    get_llm_service,
    LLMConfigError,
    LLMAuthenticationError,
    LLMRateLimitError,
    LLMConnectionError,
    LLMServiceException,
)


def test_chat_success(client: TestClient, mock_llm_service: MagicMock):
    """Test POST /api/ai/chat with a valid prompt returns successful response."""
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service

    try:
        payload = {"prompt": "Explain what DevPilot AI is."}
        response = client.post("/api/ai/chat", json=payload)

        assert response.status_code == 200
        data = response.json()
        assert "response" in data
        assert data["response"] == "DevPilot AI is an AI-powered autonomous software engineering platform."
        assert "model" in data
        mock_llm_service.generate_response.assert_called_once_with(prompt="Explain what DevPilot AI is.")
    finally:
        app.dependency_overrides.clear()


def test_chat_empty_prompt_rejected(client: TestClient):
    """Test POST /api/ai/chat rejects an empty string with 422 Unprocessable Entity."""
    response = client.post("/api/ai/chat", json={"prompt": ""})
    assert response.status_code == 422
    data = response.json()
    assert "detail" in data


def test_chat_whitespace_prompt_rejected(client: TestClient):
    """Test POST /api/ai/chat rejects whitespace-only string with 422 Unprocessable Entity."""
    response = client.post("/api/ai/chat", json={"prompt": "   \n\t   "})
    assert response.status_code == 422
    data = response.json()
    assert "detail" in data


def test_chat_missing_prompt_field(client: TestClient):
    """Test POST /api/ai/chat rejects missing 'prompt' field with 422."""
    response = client.post("/api/ai/chat", json={})
    assert response.status_code == 422


def test_chat_missing_api_key_error(client: TestClient):
    """Test POST /api/ai/chat handles missing API key cleanly with 503."""
    failing_service = MagicMock()
    failing_service.generate_response.side_effect = LLMConfigError("Groq API key is not configured.")
    app.dependency_overrides[get_llm_service] = lambda: failing_service

    try:
        response = client.post("/api/ai/chat", json={"prompt": "Hello"})
        assert response.status_code == 503
        data = response.json()
        assert "detail" in data
        assert "Groq API key is not configured" in data["detail"]
    finally:
        app.dependency_overrides.clear()


def test_chat_invalid_api_credentials_error(client: TestClient):
    """Test POST /api/ai/chat handles invalid API key cleanly with 401."""
    failing_service = MagicMock()
    failing_service.generate_response.side_effect = LLMAuthenticationError("Invalid Groq API credentials.")
    app.dependency_overrides[get_llm_service] = lambda: failing_service

    try:
        response = client.post("/api/ai/chat", json={"prompt": "Hello"})
        assert response.status_code == 401
        data = response.json()
        assert "detail" in data
        assert "Invalid Groq API credentials" in data["detail"]
    finally:
        app.dependency_overrides.clear()


def test_chat_rate_limit_error(client: TestClient):
    """Test POST /api/ai/chat handles rate limits with 429."""
    failing_service = MagicMock()
    failing_service.generate_response.side_effect = LLMRateLimitError()
    app.dependency_overrides[get_llm_service] = lambda: failing_service

    try:
        response = client.post("/api/ai/chat", json={"prompt": "Hello"})
        assert response.status_code == 429
        data = response.json()
        assert "detail" in data
        assert "rate limit" in data["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_chat_connection_error(client: TestClient):
    """Test POST /api/ai/chat handles network failure with 503."""
    failing_service = MagicMock()
    failing_service.generate_response.side_effect = LLMConnectionError()
    app.dependency_overrides[get_llm_service] = lambda: failing_service

    try:
        response = client.post("/api/ai/chat", json={"prompt": "Hello"})
        assert response.status_code == 503
        data = response.json()
        assert "detail" in data
        assert "connect" in data["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_chat_api_failure_does_not_crash_app(client: TestClient):
    """Test unexpected API failure returns 502/500 and keeps application running."""
    failing_service = MagicMock()
    failing_service.generate_response.side_effect = LLMServiceException("Upstream failure", status_code=502)
    app.dependency_overrides[get_llm_service] = lambda: failing_service

    try:
        # First request triggers failure
        response = client.post("/api/ai/chat", json={"prompt": "Trigger error"})
        assert response.status_code == 502

        # App remains operational and serves subsequent requests
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "healthy"
    finally:
        app.dependency_overrides.clear()


def test_cors_preflight(client: TestClient):
    """Test CORS headers on preflight OPTIONS request."""
    response = client.options(
        "/api/ai/chat",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.status_code == 200
    assert "access-control-allow-origin" in response.headers

