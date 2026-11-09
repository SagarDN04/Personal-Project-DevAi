"""Live integration test against the real Groq API.

Verifies end-to-end functionality of Groq client and POST /api/ai/chat
with real network requests when a valid GROQ_API_KEY is configured.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.services.llm_service import LLMService

settings = get_settings()
is_live_configured = settings.is_groq_configured


@pytest.mark.skipif(not is_live_configured, reason="Live GROQ_API_KEY not configured")
def test_live_groq_client_completion():
    """Verify live Groq API call returns non-empty response using configured model."""
    service = LLMService(settings=settings)
    prompt = "Respond with exactly the words: 'DevPilot AI is operational.'"
    response = service.generate_response(prompt=prompt)

    assert response is not None
    assert len(response.strip()) > 0
    assert "DevPilot" in response or "operational" in response.lower()


@pytest.mark.skipif(not is_live_configured, reason="Live GROQ_API_KEY not configured")
def test_live_chat_endpoint(client: TestClient):
    """Verify live POST /api/ai/chat endpoint end-to-end with real Groq model."""
    payload = {"prompt": "In one short sentence, describe what an autonomous software engineer is."}
    response = client.post("/api/ai/chat", json=payload)

    assert response.status_code == 200
    data = response.json()
    assert "response" in data
    assert len(data["response"].strip()) > 10
    assert data["model"] == settings.GROQ_MODEL

