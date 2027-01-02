"""Code Execution API routes for DevPilot AI.

Provides endpoints for triggering execution of approved plans, retrieving
execution status, and rolling back applied changes.

Security:
- Plans must have approval_status=APPROVED before execution is accepted.
- An explicit confirm_execution=true flag is required in the request body.
- Duplicate execution of the same plan is blocked.
- No internal filesystem paths are exposed in responses.
"""

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.agents.code_executor_agent import CodeExecutorAgent, ExecutionError, get_code_executor_agent, resolve_code_executor_agent
from app.agents.rollback_manager import RollbackError
from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.security import ActorContext, authorize_route_repository_access, get_current_actor
from app.models.entities import ExecutionHistoryRecord
from app.schemas.execution_schema import (
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatusResponse,
    FinalizeExecutionRequest,
    FinalizeExecutionResponse,
    RollbackResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/execution", tags=["Code Execution Engine"])


# ---------------------------------------------------------------------------
# POST /api/execution/{repository_id}/plan/{plan_id}/execute
# ---------------------------------------------------------------------------


@router.post(
    "/{repository_id}/plan/{plan_id}/execute",
    response_model=ExecutionResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Execute an approved plan",
    description=(
        "Triggers Code Generation and Safe Patch Execution for an approved plan. "
        "Requires confirm_execution=true in the request body. "
        "Creates an isolated workspace copy — the original uploaded repository is never modified. "
        "Returns full per-task execution results and a list of changed files."
    ),
    responses={
        202: {"description": "Execution started and completed; returns full results."},
        400: {"description": "confirm_execution not set, plan not approved, or duplicate request."},
        404: {"description": "Repository or plan not found."},
        500: {"description": "Internal execution error."},
    },
)
async def execute_plan(
    repository_id: str,
    plan_id: str,
    request_body: ExecutionRequest,
    request: Request,
    executor: CodeExecutorAgent = Depends(get_code_executor_agent),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> ExecutionResponse:
    """Execute an approved plan against an isolated workspace copy."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="execute_plan"
    )
    if (
        get_code_executor_agent not in request.app.dependency_overrides
        and Path(executor.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        executor = resolve_code_executor_agent(settings)
    try:
        return executor.execute_plan(
            repository_id=repository_id,
            plan_id=plan_id,
            execution_request=request_body,
            owner_user_id=actor.user_id,
            actor=actor,
        )
    except ExecutionError as exc:
        if getattr(exc, "diagnostic", None) is not None:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"detail": str(exc), "diagnostic": exc.diagnostic},
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except FileNotFoundError as exc:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "detail": str(exc),
                "diagnostic": {
                    "repository_id": repository_id,
                    "workspace_init_status": "BLOCKED_MISSING_SOURCE",
                    "source_directory_exists": False,
                    "file_discovery_count": 0,
                    "excluded_file_count": 0,
                    "path_validation": "MISSING",
                    "registered_workspace_ref": f"workspace/{repository_id}",
                    "reason": str(exc),
                },
            },
        )
    except Exception as exc:
        logger.exception(
            "Unexpected error executing plan '%s' for repository '%s': %s",
            plan_id,
            repository_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred during plan execution: {str(exc)}",
        ) from exc


# ---------------------------------------------------------------------------
# GET /api/execution/{repository_id}/{execution_id}
# ---------------------------------------------------------------------------


@router.get(
    "/{repository_id}/history",
    status_code=status.HTTP_200_OK,
    summary="List execution history for an owned repository",
)
async def list_execution_history(
    repository_id: str,
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> list:
    """Return persistent execution history entries for an authorized repository."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="list_execution_history"
    )
    with get_db_session(settings) as session:
        rows = (
            session.query(ExecutionHistoryRecord)
            .filter(ExecutionHistoryRecord.repository_id == repository_id)
            .order_by(ExecutionHistoryRecord.started_at.desc())
            .all()
        )
        return [
            {
                "execution_id": r.id,
                "repository_id": r.repository_id,
                "plan_id": r.plan_id,
                "status": r.status,
                "total_tasks": r.total_tasks,
                "completed_tasks": r.completed_tasks,
                "failed_tasks": r.failed_tasks,
                "files_changed": r.files_changed,
                "error_message": r.error_message,
                "started_at": r.started_at,
                "completed_at": r.completed_at,
            }
            for r in rows
        ]


@router.get(
    "/{repository_id}/{execution_id}",
    response_model=ExecutionStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve execution status",
    description=(
        "Returns the current lifecycle status and summary of an execution run. "
        "Includes task counts, file change counts, and rollback availability."
    ),
    responses={
        200: {"description": "Execution status retrieved."},
        404: {"description": "Execution or repository not found."},
    },
)
async def get_execution_status(
    repository_id: str,
    execution_id: str,
    request: Request,
    executor: CodeExecutorAgent = Depends(get_code_executor_agent),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> ExecutionStatusResponse:
    """Get current status and summary of an execution run."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="get_execution_status"
    )
    if (
        get_code_executor_agent not in request.app.dependency_overrides
        and Path(executor.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        executor = resolve_code_executor_agent(settings)
    try:
        return executor.get_execution_status(repository_id, execution_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception(
            "Error retrieving execution '%s' for repository '%s': %s",
            execution_id,
            repository_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve execution status: {str(exc)}",
        ) from exc


# ---------------------------------------------------------------------------
# POST /api/execution/{repository_id}/{execution_id}/rollback
# ---------------------------------------------------------------------------


@router.post(
    "/{repository_id}/{execution_id}/rollback",
    response_model=RollbackResponse,
    status_code=status.HTTP_200_OK,
    summary="Roll back applied changes",
    description=(
        "Reverts all file modifications applied by the specified execution run. "
        "Restores modified/deleted files from pre-execution backups. "
        "Removes files created during execution. "
        "Cannot be performed if the execution has already been rolled back."
    ),
    responses={
        200: {"description": "Rollback completed (possibly partial)."},
        400: {"description": "Execution already rolled back or rollback not permitted."},
        404: {"description": "Execution or repository not found."},
        500: {"description": "Rollback error."},
    },
)
async def rollback_execution(
    repository_id: str,
    execution_id: str,
    request: Request,
    executor: CodeExecutorAgent = Depends(get_code_executor_agent),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> RollbackResponse:
    """Roll back all changes applied by an execution run."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="rollback_execution"
    )
    if (
        get_code_executor_agent not in request.app.dependency_overrides
        and Path(executor.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        executor = resolve_code_executor_agent(settings)
    try:
        return executor.rollback_execution(repository_id, execution_id)
    except (ExecutionError, RollbackError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception(
            "Error rolling back execution '%s' for repository '%s': %s",
            execution_id,
            repository_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred during rollback: {str(exc)}",
        ) from exc


@router.post(
    "/{repository_id}/{execution_id}/finalize",
    response_model=FinalizeExecutionResponse,
    status_code=status.HTTP_200_OK,
    summary="Finalize isolated execution changes to destination workspace",
    description=(
        "Synchronizes validated generated/modified files from the isolated execution "
        "workspace into the repository mirror and linked local directory after explicit confirmation."
    ),
)
async def finalize_execution(
    repository_id: str,
    execution_id: str,
    request_body: FinalizeExecutionRequest,
    request: Request,
    executor: CodeExecutorAgent = Depends(get_code_executor_agent),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> FinalizeExecutionResponse:
    """Finalize and synchronize approved execution outputs into the destination directory."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="finalize_execution"
    )
    if (
        get_code_executor_agent not in request.app.dependency_overrides
        and Path(executor.settings.WORKSPACE_DIR).resolve() != Path(settings.WORKSPACE_DIR).resolve()
    ):
        executor = resolve_code_executor_agent(settings)
    try:
        return executor.finalize_execution(
            repository_id=repository_id,
            execution_id=execution_id,
            finalize_request=request_body,
            actor=actor,
        )
    except (ExecutionError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception(
            "Error finalizing execution '%s' for repository '%s': %s",
            execution_id,
            repository_id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred during finalization: {str(exc)}",
        ) from exc

