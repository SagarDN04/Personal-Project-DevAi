"""Pytest configuration and shared fixtures for DevPilot AI backend tests."""

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

# Ensure backend directory is in sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app
from app.core.config import Settings, get_settings
from app.services.llm_service import LLMService, get_llm_service


@pytest.fixture
def client() -> TestClient:
    """Fixture providing a FastAPI TestClient."""
    return TestClient(app)


@pytest.fixture
def mock_settings() -> Settings:
    """Fixture providing test settings with mock credentials."""
    return Settings(
        GROQ_API_KEY="gsk_mock_test_key_1234567890abcdef",
        GROQ_MODEL="openai/gpt-oss-120b",
        ENVIRONMENT="testing",
    )


@pytest.fixture
def mock_llm_service() -> MagicMock:
    """Fixture providing a mocked LLMService."""
    mock = MagicMock(spec=LLMService)
    mock.generate_response.return_value = (
        "DevPilot AI is an AI-powered autonomous software engineering platform."
    )
    return mock

