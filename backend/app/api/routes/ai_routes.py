"""AI Chat and inference endpoints for DevPilot AI.

Exposes REST APIs for interacting with LLM models via Groq.
Maintains clear separation between route validation and underlying LLM service logic.
"""

import json
import logging
from datetime import datetime, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status

from app.agents.workspace_agent import WorkspaceAgent
from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.security import ActorContext, authorize_route_repository_access, get_current_actor
from app.models.entities import ConversationMessage
from app.schemas.ai_schema import ChatRequest, ChatResponse, ToolExecutionTrace
from app.schemas.repository_schema import is_valid_uuid
from app.services.repository_context_engine import RepositoryAccessError
from app.services.llm_service import (
    LLMService,
    LLMServiceException,
    LLMConfigError,
    LLMAuthenticationError,
    LLMRateLimitError,
    LLMConnectionError,
    get_llm_service,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai", tags=["AI Endpoints"])


@router.get(
    "/history/{repository_id}",
    status_code=status.HTTP_200_OK,
    summary="Retrieve user- and repository-scoped conversation history",
)
async def get_conversation_history(
    repository_id: str,
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> List[dict]:
    """Return isolated chat history strictly for the current user and repository."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="read_chat_history"
    )
    with get_db_session(settings) as session:
        rows = (
            session.query(ConversationMessage)
            .filter(
                ConversationMessage.repository_id == repository_id,
                ConversationMessage.user_id == actor.user_id,
            )
            .order_by(ConversationMessage.id.asc())
            .all()
        )
        return [
            {
                "id": f"db-{r.id}",
                "sender": r.role,
                "text": r.content,
                "mode_used": r.mode_used,
                "accessed_files": json.loads(r.accessed_files_json or "[]"),
                "modified_files": json.loads(r.modified_files_json or "[]"),
                "created_at": r.created_at,
            }
            for r in rows
        ]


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
    actor: ActorContext = Depends(get_current_actor),
) -> ChatResponse:
    """Process a chat prompt and return the LLM response.

    Args:
        request: Validated prompt payload.
        llm_service: Injected LLMService instance.
        settings: Application settings.
        actor: Authenticated user / local actor context.

    Returns:
        ChatResponse containing the AI generated text.

    Raises:
        HTTPException: Handled exceptions mapped to appropriate HTTP status codes.
    """
    try:
        if request.repository_id:
            if not is_valid_uuid(request.repository_id):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid repository ID format: '{request.repository_id}'",
                )
            authorize_route_repository_access(
                repository_id=request.repository_id,
                actor=actor,
                settings=settings,
                action="ai_chat",
            )
            agent = WorkspaceAgent(settings=settings, llm_service=llm_service)
            result = agent.run(
                repository_id=request.repository_id,
                prompt=request.prompt,
                active_file=request.active_file,
                mode=request.mode,
                history=[h.model_dump() for h in request.history],
                confirm_destructive=request.confirm_destructive,
                actor=actor,
            )
            # Persist per-user & per-repository conversation messages if repo record exists in DB
            try:
                now_iso = datetime.now(timezone.utc).isoformat()
                with get_db_session(settings) as session:
                    from app.models.entities import RepositoryRecord

                    if session.get(RepositoryRecord, request.repository_id) is not None:
                        session.add(
                            ConversationMessage(
                                repository_id=request.repository_id,
                                user_id=actor.user_id,
                                role="user",
                                content=request.prompt,
                                created_at=now_iso,
                            )
                        )
                        session.add(
                            ConversationMessage(
                                repository_id=request.repository_id,
                                user_id=actor.user_id,
                                role="assistant",
                                content=result.response,
                                mode_used=result.mode_used,
                                accessed_files_json=json.dumps(result.accessed_files),
                                modified_files_json=json.dumps(result.modified_files),
                                created_at=now_iso,
                            )
                        )
            except Exception as hist_exc:
                logger.debug("Skipping conversation DB persistence: %s", hist_exc)

            return ChatResponse(
                response=result.response,
                model=settings.GROQ_MODEL,
                repository_id=request.repository_id,
                mode_used=result.mode_used,
                accessed_files=result.accessed_files,
                modified_files=result.modified_files,
                tools_used=[ToolExecutionTrace(**t) for t in result.tools_used],
            )

        response_text = llm_service.generate_response(prompt=request.prompt)
        return ChatResponse(
            response=response_text,
            model=settings.GROQ_MODEL,
        )

    except HTTPException:
        raise

    except RepositoryAccessError as exc:
        msg = str(exc)
        code = (
            status.HTTP_404_NOT_FOUND
            if "does not exist" in msg.lower()
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=msg) from exc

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

