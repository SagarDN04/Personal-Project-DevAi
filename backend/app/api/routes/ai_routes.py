"""AI Chat and inference endpoints for DevPilot AI.

Exposes REST APIs for interacting with LLM models via Groq.
Maintains clear separation between route validation and underlying LLM service logic.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, status

from app.schemas.ai_schema import ChatRequest, ChatResponse
from app.services.llm_service import (
    LLMService,
    LLMServiceException,
    LLMConfigError,
    LLMAuthenticationError,
    LLMRateLimitError,
    LLMConnectionError,
    get_llm_service,
)
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai", tags=["AI Endpoints"])


@router.post(
    "/chat",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate AI response using Groq",
    description=(
        "Accepts a user prompt, validates the payload, sends the query to "
        "the Groq LLM service, and returns the generated text response."
    ),
    responses={
        200: {
            "description": "Successful AI completion response",
            "model": ChatResponse,
        },
        400: {"description": "Invalid prompt or bad request"},
        401: {"description": "Groq authentication failed (invalid API key)"},
        422: {"description": "Validation error (e.g. empty or whitespace prompt)"},
        429: {"description": "Groq API rate limit reached"},
        502: {"description": "Bad gateway or upstream Groq service failure"},
        503: {"description": "AI service unavailable or not configured"},
    },
)
async def chat(
    request: ChatRequest,
    llm_service: LLMService = Depends(get_llm_service),
    settings: Settings = Depends(get_settings),
) -> ChatResponse:
    """Process a chat prompt and return the LLM response.

    Args:
        request: Validated prompt payload.
        llm_service: Injected LLMService instance.
        settings: Application settings.

    Returns:
        ChatResponse containing the AI generated text.

    Raises:
        HTTPException: Handled exceptions mapped to appropriate HTTP status codes.
    """
    try:
        response_text = llm_service.generate_response(prompt=request.prompt)
        return ChatResponse(
            response=response_text,
            model=settings.GROQ_MODEL,
        )

    except LLMConfigError as exc:
        logger.error("LLM configuration error: %s", exc.message)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message,
        ) from exc

    except LLMAuthenticationError as exc:
        logger.error("LLM authentication failure: %s", exc.message)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=exc.message,
        ) from exc

    except LLMRateLimitError as exc:
        logger.warning("LLM rate limit reached: %s", exc.message)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=exc.message,
        ) from exc

    except LLMConnectionError as exc:
        logger.error("LLM connection failure: %s", exc.message)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.message,
        ) from exc

    except LLMServiceException as exc:
        logger.error("LLM service exception [%d]: %s", exc.status_code, exc.message)
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.message,
        ) from exc

    except Exception as exc:
        logger.exception("Unexpected error occurred while processing AI chat request.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while communicating with the AI service.",
        ) from exc

