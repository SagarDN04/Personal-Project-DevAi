"""Tests for health check, root, and documentation endpoints."""

from fastapi.testclient import TestClient


def test_root_endpoint(client: TestClient):
    """Test GET / returns welcome message and status online."""
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert "message" in data
    assert "DevPilot AI" in data["message"]
    assert data["status"] == "online"
    assert data["docs_url"] == "/docs"
    assert "version" in data


def test_health_endpoint(client: TestClient):
    """Test GET /health returns expected status and configuration details."""
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["app"] == "DevPilot AI"
    assert "groq_configured" in data
    assert "groq_model" in data
    assert "version" in data


def test_swagger_ui_endpoint(client: TestClient):
    """Test GET /docs successfully serves Swagger UI documentation."""
    response = client.get("/docs")
    assert response.status_code == 200
    assert "swagger-ui" in response.text.lower() or "swagger" in response.text.lower()


def test_openapi_json(client: TestClient):
    """Test GET /openapi.json returns valid OpenAPI specification."""
    response = client.get("/openapi.json")
    assert response.status_code == 200
    data = response.json()
    assert data["info"]["title"] == "DevPilot AI"
    assert "/api/ai/chat" in data["paths"]
    assert "/health" in data["paths"]

