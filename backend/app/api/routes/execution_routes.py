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

from fastapi import APIRouter, Depends, HTTPException, status

from app.agents.code_executor_agent import CodeExecutorAgent, ExecutionError, get_code_executor_agent
from app.agents.rollback_manager import RollbackError
from app.schemas.execution_schema import (
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatusResponse,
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
    executor: CodeExecutorAgent = Depends(get_code_executor_agent),
) -> ExecutionResponse:
    """Execute an approved plan against an isolated workspace copy."""
    try:
        return executor.execute_plan(
            repository_id=repository_id,
            plan_id=plan_id,
            execution_request=request_body,
        )
    except ExecutionError as exc:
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
    executor: CodeExecutorAgent = Depends(get_code_executor_agent),
) -> ExecutionStatusResponse:
    """Get current status and summary of an execution run."""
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
    executor: CodeExecutorAgent = Depends(get_code_executor_agent),
) -> RollbackResponse:
    """Roll back all changes applied by an execution run."""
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

