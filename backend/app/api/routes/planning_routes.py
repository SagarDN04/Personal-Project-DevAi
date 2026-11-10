"""Planning and Multi-Agent Orchestration API routes for DevPilot AI.

Provides endpoints for generating engineering execution plans, retrieving stored plans,
and recording user authorization/approval.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, status

from app.agents.supervisor_agent import SupervisorAgent, get_supervisor_agent
from app.schemas.planning_schema import (
    ExecutionPlanResponse,
    PlanApprovalResponse,
    PlanningRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/planning", tags=["Planning & Multi-Agent System"])


@router.post(
    "/{repository_id}/plan",
    response_model=ExecutionPlanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate multi-agent execution plan",
    description=(
        "Orchestrates the Supervisor, Code Analyst, Planning Agent, Task Router, and "
        "Risk Analyzer to decompose a user development request into a structured, "
        "dependency-ordered engineering execution plan."
    ),
    responses={
        201: {"description": "Execution plan generated and awaiting user approval.", "model": ExecutionPlanResponse},
        400: {"description": "Invalid user request or circular task dependency."},
        404: {"description": "Repository workspace not found."},
        500: {"description": "Internal error during multi-agent planning."},
    },
)
async def generate_plan(
    repository_id: str,
    request_data: PlanningRequest,
    supervisor: SupervisorAgent = Depends(get_supervisor_agent),
) -> ExecutionPlanResponse:
    """Generate structured engineering implementation plan."""
    try:
        return supervisor.create_plan(
            repository_id=repository_id,
            planning_request=request_data,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to generate plan for repository %s: %s", repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred while synthesizing execution plan: {str(exc)}",
        ) from exc


@router.get(
    "/{repository_id}/plan/{plan_id}",
    response_model=ExecutionPlanResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve execution plan",
    description="Returns a previously generated multi-agent execution plan by ID.",
    responses={
        200: {"description": "Execution plan retrieved successfully.", "model": ExecutionPlanResponse},
        404: {"description": "Execution plan or repository workspace not found."},
    },
)
async def get_plan(
    repository_id: str,
    plan_id: str,
    supervisor: SupervisorAgent = Depends(get_supervisor_agent),
) -> ExecutionPlanResponse:
    """Retrieve existing execution plan."""
    try:
        return supervisor.get_plan(repository_id=repository_id, plan_id=plan_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to retrieve plan %s for repository %s: %s", plan_id, repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve execution plan: {str(exc)}",
        ) from exc


@router.post(
    "/{repository_id}/plan/{plan_id}/approve",
    response_model=PlanApprovalResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve execution plan",
    description=(
        "Records user authorization and approval for an execution plan. "
        "Does not modify source code or execute changes in this milestone."
    ),
    responses={
        200: {"description": "Plan marked as APPROVED.", "model": PlanApprovalResponse},
        404: {"description": "Execution plan or repository workspace not found."},
    },
)
async def approve_plan(
    repository_id: str,
    plan_id: str,
    supervisor: SupervisorAgent = Depends(get_supervisor_agent),
) -> PlanApprovalResponse:
    """Approve execution plan without executing code modifications."""
    try:
        return supervisor.approve_plan(repository_id=repository_id, plan_id=plan_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to approve plan %s for repository %s: %s", plan_id, repository_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record plan approval: {str(exc)}",
        ) from exc

