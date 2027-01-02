"""Validation & Quality Gate API routes for DevPilot AI — Day 6.

Endpoints:
  POST  /api/validation/{repository_id}/{execution_id}/run
        Run automated tests for a completed execution inside a Docker sandbox.

  GET   /api/validation/{repository_id}/{validation_id}
        Retrieve validation status (lightweight).

  GET   /api/validation/{repository_id}/{execution_id}/report
        Retrieve full validation report for a completed execution.

Error codes:
  400 — Ineligible execution status or duplicate validation.
  404 — Repository, execution, or validation not found.
  503 — Docker sandbox unavailable (returned as BLOCKED in body for POST;
        503 for GET of non-existent record).
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status

from app.agents.test_runner_agent import (
    TestRunnerAgent,
    ValidationError,
    get_validation_runner,
)
from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.security import ActorContext, authorize_route_repository_access, get_current_actor
from app.models.entities import ValidationHistoryRecord
from app.schemas.validation_schema import (
    ValidationRecord,
    ValidationReportResponse,
    ValidationRequest,
    ValidationResponse,
    ValidationStatusResponse,
    QualityGateDecision,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/validation",
    tags=["Validation & Quality Gate"],
)


def _record_to_response(record: ValidationRecord) -> ValidationResponse:
    return ValidationResponse(
        validation_id=record.validation_id,
        repository_id=record.repository_id,
        execution_id=record.execution_id,
        quality_gate_decision=record.quality_gate_decision,
        framework=record.framework,
        parsed_result=record.parsed_result,
        execution_status=record.execution_status,
        execution_scope=record.execution_scope,
        duration_seconds=record.duration_seconds,
        created_at=record.created_at,
        completed_at=record.completed_at,
        message=_decision_message(record.quality_gate_decision, record.execution_status),
        llm_explanation=record.llm_explanation,
        blocked_reason=record.blocked_reason,
        timed_out=record.timed_out,
        oom_killed=record.oom_killed,
    )


def _decision_message(decision: QualityGateDecision, execution_status=None) -> str:
    if execution_status and getattr(execution_status, "value", execution_status) == "PARTIALLY_COMPLETED":
        return "Quality gate incomplete — partial execution cannot be verified as fully successful."
    messages = {
        QualityGateDecision.PASSED: "Quality gate passed — all tests passed.",
        QualityGateDecision.FAILED: "Quality gate failed — test failures or errors detected.",
        QualityGateDecision.BLOCKED: "Quality gate blocked — Docker sandbox unavailable.",
        QualityGateDecision.INCOMPLETE: "Quality gate incomplete — no test evidence found.",
    }
    return messages.get(decision, "Validation complete.")


@router.post(
    "/{repository_id}/{execution_id}/run",
    response_model=ValidationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Run Automated Tests",
    description=(
        "Execute the test suite for a completed or partially-completed execution "
        "inside a Docker sandbox and evaluate the quality gate. "
        "Requires Docker to be running. If Docker is unavailable, the response "
        "quality_gate_decision will be BLOCKED."
    ),
)
async def run_validation(
    repository_id: str,
    execution_id: str,
    body: Optional[ValidationRequest] = None,
    runner: TestRunnerAgent = Depends(get_validation_runner),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> ValidationResponse:
    """Trigger sandbox test execution for the given execution workspace."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="run_validation"
    )
    notes = body.run_notes if body else None
    logger.info(
        "POST /api/validation/%s/%s/run", repository_id, execution_id
    )

    try:
        record = runner.run_validation(
            repository_id=repository_id,
            execution_id=execution_id,
            notes=notes,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except Exception as exc:
        logger.exception("Unexpected error in run_validation: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred during validation.",
        )

    return _record_to_response(record)


@router.get(
    "/{repository_id}/history",
    status_code=status.HTTP_200_OK,
    summary="List validation history for an owned repository",
)
async def list_validation_history(
    repository_id: str,
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> list:
    """Return persisted validation history rows for the authorized repository."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="list_validation_history"
    )
    with get_db_session(settings) as session:
        rows = (
            session.query(ValidationHistoryRecord)
            .filter(ValidationHistoryRecord.repository_id == repository_id)
            .order_by(ValidationHistoryRecord.created_at.desc())
            .all()
        )
        return [
            {
                "validation_id": r.id,
                "repository_id": r.repository_id,
                "execution_id": r.execution_id,
                "decision": r.decision,
                "framework": r.framework,
                "passed": r.passed,
                "failed": r.failed,
                "errors": r.errors,
                "duration_seconds": r.duration_seconds,
                "created_at": r.created_at,
                "completed_at": r.completed_at,
            }
            for r in rows
        ]


@router.get(
    "/{repository_id}/{validation_id}",
    response_model=ValidationStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Validation Status",
    description="Retrieve a lightweight status summary for a completed validation run.",
)
async def get_validation_status(
    repository_id: str,
    validation_id: str,
    runner: TestRunnerAgent = Depends(get_validation_runner),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> ValidationStatusResponse:
    """Return lightweight status for the given validation_id."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="get_validation_status"
    )
    try:
        record = runner.get_validation(repository_id, validation_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )

    return ValidationStatusResponse(
        validation_id=record.validation_id,
        repository_id=record.repository_id,
        execution_id=record.execution_id,
        quality_gate_decision=record.quality_gate_decision,
        framework=record.framework,
        execution_status=record.execution_status,
        execution_scope=record.execution_scope,
        exit_code=record.exit_code,
        timed_out=record.timed_out,
        oom_killed=record.oom_killed,
        duration_seconds=record.duration_seconds,
        created_at=record.created_at,
        completed_at=record.completed_at,
    )


@router.get(
    "/{repository_id}/{execution_id}/report",
    response_model=ValidationReportResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Validation Report",
    description=(
        "Retrieve the full validation report for a given execution, "
        "including sandbox output, parsed test counts, and quality gate decision."
    ),
)
async def get_validation_report(
    repository_id: str,
    execution_id: str,
    runner: TestRunnerAgent = Depends(get_validation_runner),
    actor: ActorContext = Depends(get_current_actor),
    settings: Settings = Depends(get_settings),
) -> ValidationReportResponse:
    """Return the full validation report for the given execution_id."""
    authorize_route_repository_access(
        repository_id=repository_id, actor=actor, settings=settings, action="get_validation_report"
    )
    try:
        record = runner.get_report_for_execution(repository_id, execution_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )

    return ValidationReportResponse(
        validation_id=record.validation_id,
        repository_id=record.repository_id,
        execution_id=record.execution_id,
        framework=record.framework,
        command=record.command,
        execution_status=record.execution_status,
        execution_scope=record.execution_scope,
        exit_code=record.exit_code,
        timed_out=record.timed_out,
        oom_killed=record.oom_killed,
        stdout=record.stdout,
        stderr=record.stderr,
        parsed_result=record.parsed_result,
        quality_gate_decision=record.quality_gate_decision,
        llm_explanation=record.llm_explanation,
        run_notes=record.run_notes,
        duration_seconds=record.duration_seconds,
        docker_image=record.docker_image,
        blocked_reason=record.blocked_reason,
        created_at=record.created_at,
        completed_at=record.completed_at,
    )

