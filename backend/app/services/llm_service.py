"""LLM Service module for DevPilot AI.

Encapsulates interactions with the Groq API using the official Groq Python SDK.
Provides modular, clean, and extensible AI generation capabilities designed
to easily integrate with future LangGraph agents and autonomous workflows.
"""

import logging
from typing import Optional, List, Dict, Any

from groq import (
    Groq,
    AuthenticationError,
    RateLimitError,
    APIConnectionError,
    APIStatusError,
    GroqError,
)

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMServiceException(Exception):
    """Base exception for all LLM service errors."""

    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class LLMConfigError(LLMServiceException):
    """Raised when the LLM service configuration (e.g., API key) is missing or invalid."""

    def __init__(self, message: str = "Groq API key is not configured."):
        super().__init__(message=message, status_code=503)


class LLMAuthenticationError(LLMServiceException):
    """Raised when Groq rejects API credentials."""

    def __init__(self, message: str = "Invalid Groq API credentials."):
        super().__init__(message=message, status_code=401)


class LLMRateLimitError(LLMServiceException):
    """Raised when Groq rate limits are exceeded."""

    def __init__(self, message: str = "Groq API rate limit exceeded. Please try again later."):
        super().__init__(message=message, status_code=429)


class LLMConnectionError(LLMServiceException):
    """Raised when unable to establish connection to Groq API servers."""

    def __init__(self, message: str = "Unable to connect to Groq API servers."):
        super().__init__(message=message, status_code=503)


class LLMService:
    """Service class managing Groq LLM client and inference requests."""

    def __init__(self, settings: Optional[Settings] = None):
        """Initialize the LLM service with application settings.

        Args:
            settings: Optional Settings instance; uses cached settings by default.
        """
        self._settings = settings or get_settings()
        self._client: Optional[Groq] = None

    @property
    def client(self) -> Groq:
        """Lazily initialize and return the Groq SDK client."""
        if self._client is None:
            if not self._settings.is_groq_configured:
                logger.error("Attempted to initialize Groq client without a valid GROQ_API_KEY.")
                raise LLMConfigError(
                    "Groq API key is not configured. Please set a valid GROQ_API_KEY in backend/.env"
                )
            try:
                self._client = Groq(api_key=self._settings.GROQ_API_KEY)
                logger.info(
                    "Groq client initialized successfully (model: %s).",
                    self._settings.GROQ_MODEL,
                )
            except Exception as exc:
                logger.error("Failed to initialize Groq client: %s", exc)
                raise LLMConfigError(f"Failed to initialize Groq client: {str(exc)}") from exc

        return self._client

    def generate_response(
        self,
        prompt: str,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> str:
        """Send a single prompt to the Groq API and return the generated text response.

        Args:
            prompt: User message / prompt string.
            model: Optional model identifier override; defaults to configured GROQ_MODEL.
            system_prompt: Optional system prompt to instruct model behavior.
            temperature: Sampling temperature (0.0 to 1.0).
            max_tokens: Maximum tokens in completion.

        Returns:
            The generated response string.

        Raises:
            LLMConfigError: If API key is missing.
            LLMAuthenticationError: If API key is rejected.
            LLMRateLimitError: If rate limit is hit.
            LLMConnectionError: If connection fails.
            LLMServiceException: For general API errors.
        """
        target_model = model or self._settings.GROQ_MODEL

        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        try:
            logger.info("Dispatching chat completion request to Groq (model: %s).", target_model)

            response = self.client.chat.completions.create(
                model=target_model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )

            if not response.choices:
                raise LLMServiceException("Groq API returned an empty choice set.", status_code=502)

            content = response.choices[0].message.content or ""
            logger.info("Successfully received response from Groq.")
            return content

        except AuthenticationError as exc:
            logger.error("Groq authentication failed: %s", exc.message if hasattr(exc, "message") else exc)
            raise LLMAuthenticationError(
                "Groq API authentication failed. Please verify GROQ_API_KEY in backend/.env"
            ) from exc

        except RateLimitError as exc:
            logger.warning("Groq rate limit encountered: %s", exc)
            raise LLMRateLimitError(
                "Groq API rate limit exceeded. Please wait a moment before trying again."
            ) from exc

        except APIConnectionError as exc:
            logger.error("Groq connection error: %s", exc)
            raise LLMConnectionError(
                "Failed to reach Groq API network endpoints. Check your internet connection."
            ) from exc

        except APIStatusError as exc:
            logger.error("Groq API status error: status_code=%s, message=%s", exc.status_code, exc.message)
            raise LLMServiceException(
                f"Groq API returned an error ({exc.status_code}): {exc.message}",
                status_code=502,
            ) from exc

        except GroqError as exc:
            logger.error("General Groq error: %s", exc)
            raise LLMServiceException(f"Groq SDK error: {str(exc)}", status_code=500) from exc

        except LLMServiceException:
            # Re-raise already typed exceptions
            raise

        except Exception as exc:
            logger.exception("Unexpected error in LLMService: %s", exc)
            raise LLMServiceException(f"An unexpected error occurred during AI processing: {str(exc)}", status_code=500) from exc

    def generate_chat_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> Any:
        """Send multi-turn chat messages (with optional OpenAI-compatible tools) to Groq."""
        target_model = model or self._settings.GROQ_MODEL
        kwargs: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice

        try:
            logger.info(
                "Dispatching chat completion with %d messages (tools=%d, model=%s).",
                len(messages),
                len(tools or []),
                target_model,
            )
            response = self.client.chat.completions.create(**kwargs)
            if not response.choices:
                raise LLMServiceException("Groq API returned an empty choice set.", status_code=502)
            return response.choices[0].message

        except AuthenticationError as exc:
            raise LLMAuthenticationError(
                "Groq API authentication failed. Please verify GROQ_API_KEY in backend/.env"
            ) from exc
        except RateLimitError as exc:
            raise LLMRateLimitError(
                "Groq API rate limit exceeded. Please wait a moment before trying again."
            ) from exc
        except APIConnectionError as exc:
            raise LLMConnectionError(
                "Failed to reach Groq API network endpoints. Check your internet connection."
            ) from exc
        except APIStatusError as exc:
            raise LLMServiceException(
                f"Groq API returned an error ({exc.status_code}): {exc.message}",
                status_code=502,
            ) from exc
        except GroqError as exc:
            raise LLMServiceException(f"Groq SDK error: {str(exc)}", status_code=500) from exc
        except LLMServiceException:
            raise
        except Exception as exc:
            logger.exception("Unexpected error in generate_chat_completion: %s", exc)
            raise LLMServiceException(
                f"An unexpected error occurred during AI processing: {str(exc)}", status_code=500
            ) from exc

    def test_connection(self) -> Dict[str, Any]:
        """Test Groq API connectivity and list available models.

        Returns:
            Dict containing connection status, model count, and whether configured model is present.
        """
        try:
            models_data = self.client.models.list().data
            model_ids = [m.id for m in models_data]
            configured_model = self._settings.GROQ_MODEL
            is_supported = configured_model in model_ids

            return {
                "connected": True,
                "configured_model": configured_model,
                "model_available": is_supported,
                "total_models": len(model_ids),
                "available_models": model_ids,
            }
        except AuthenticationError as exc:
            raise LLMAuthenticationError() from exc
        except Exception as exc:
            raise LLMServiceException(f"Failed to connect to Groq: {str(exc)}") from exc


_service_instance: Optional[LLMService] = None


def get_llm_service() -> LLMService:
    """FastAPI dependency provider for LLMService.

    Returns:
        Singleton instance of LLMService.
    """
    global _service_instance
    if _service_instance is None:
        _service_instance = LLMService()
    return _service_instance

