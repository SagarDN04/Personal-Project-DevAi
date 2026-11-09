"""Unit tests for LLMService and configuration security."""

import pytest
from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.services.llm_service import (
    LLMService,
    LLMConfigError,
    LLMAuthenticationError,
    LLMRateLimitError,
    LLMConnectionError,
    LLMServiceException,
)
from groq import AuthenticationError, RateLimitError, APIConnectionError, APIStatusError


def test_settings_masked_key():
    """Ensure raw API key is never exposed in representation or masked helper."""
    raw_key = "gsk_1234567890abcdef1234567890abcdef"
    settings = Settings(GROQ_API_KEY=raw_key)

    assert raw_key not in repr(settings)
    assert settings.masked_groq_api_key.startswith("gsk_")
    assert settings.masked_groq_api_key.endswith("cdef")
    assert "..." in settings.masked_groq_api_key


def test_llm_service_missing_key_raises_config_error():
    """Ensure service raises LLMConfigError when GROQ_API_KEY is empty."""
    settings = Settings(GROQ_API_KEY="")
    service = LLMService(settings=settings)

    with pytest.raises(LLMConfigError) as exc_info:
        _ = service.client
    assert "GROQ_API_KEY" in str(exc_info.value)


def test_llm_service_generate_response_success():
    """Ensure generate_response invokes Groq completion correctly."""
    settings = Settings(GROQ_API_KEY="gsk_mock_valid_key")
    service = LLMService(settings=settings)

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Mocked AI output from DevPilot."
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.create.return_value = mock_response

    service._client = mock_client

    result = service.generate_response("Test prompt", system_prompt="You are DevPilot.")
    assert result == "Mocked AI output from DevPilot."
    mock_client.chat.completions.create.assert_called_once()
    call_kwargs = mock_client.chat.completions.create.call_args[1]
    assert call_kwargs["model"] == "openai/gpt-oss-120b"
    assert len(call_kwargs["messages"]) == 2
    assert call_kwargs["messages"][0]["role"] == "system"
    assert call_kwargs["messages"][1]["role"] == "user"


def test_llm_service_maps_authentication_error():
    """Ensure groq.AuthenticationError is mapped to LLMAuthenticationError."""
    settings = Settings(GROQ_API_KEY="gsk_invalid_key")
    service = LLMService(settings=settings)

    mock_client = MagicMock()
    mock_request = MagicMock()
    mock_client.chat.completions.create.side_effect = AuthenticationError(
        message="Invalid API Key",
        response=MagicMock(status_code=401),
        body=None,
    )
    service._client = mock_client

    with pytest.raises(LLMAuthenticationError) as exc_info:
        service.generate_response("Hello")
    assert exc_info.value.status_code == 401


def test_llm_service_maps_rate_limit_error():
    """Ensure groq.RateLimitError is mapped to LLMRateLimitError."""
    settings = Settings(GROQ_API_KEY="gsk_valid_key")
    service = LLMService(settings=settings)

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = RateLimitError(
        message="Rate limit exceeded",
        response=MagicMock(status_code=429),
        body=None,
    )
    service._client = mock_client

    with pytest.raises(LLMRateLimitError) as exc_info:
        service.generate_response("Hello")
    assert exc_info.value.status_code == 429


def test_llm_service_maps_connection_error():
    """Ensure groq.APIConnectionError is mapped to LLMConnectionError."""
    settings = Settings(GROQ_API_KEY="gsk_valid_key")
    service = LLMService(settings=settings)

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = APIConnectionError(
        request=MagicMock()
    )
    service._client = mock_client

    with pytest.raises(LLMConnectionError) as exc_info:
        service.generate_response("Hello")
    assert exc_info.value.status_code == 503

