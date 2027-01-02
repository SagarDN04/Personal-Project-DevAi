"""Pydantic schemas for Day 6 Automated Testing, Sandbox Execution & Quality Gate.

Defines all models for test framework detection, sandbox results, test output
parsing, quality gate decisions, and validation records.

Note: ValidationStatus in execution_schema.py refers to patch-validation status.
      The enums here refer to quality-gate outcomes after running tests in Docker.
"""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.schemas.execution_schema import ExecutionStatus


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class TestFramework(str, Enum):
    """Supported test frameworks that DevPilot can detect and execute."""

    __test__ = False

    PYTEST = "pytest"
    DJANGO = "django"
    UNITTEST = "unittest"
    NPM_TEST = "npm_test"
    JEST = "jest"
    VITEST = "vitest"
    MAVEN = "maven"
    GRADLE = "gradle"
    GO_TEST = "go_test"
    DOTNET_TEST = "dotnet_test"
    PHPUNIT = "phpunit"
    UNKNOWN = "unknown"


class QualityGateDecision(str, Enum):
    """Outcome of the quality gate evaluation after sandbox test execution.

    PASSED     - Zero exit code AND parsed evidence of ≥1 passed test, 0 failures.
    FAILED     - Non-zero exit code OR parsed failures/errors > 0.
    BLOCKED    - Docker unavailable, sandbox security failure, or container error.
    INCOMPLETE - No test suite found, unparseable output, or zero exit code with
                 no parsed test evidence.
    """

    PASSED = "PASSED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    INCOMPLETE = "INCOMPLETE"


# ---------------------------------------------------------------------------
# Sandbox / Execution Models
# ---------------------------------------------------------------------------


class ParsedTestResult(BaseModel):
    """Parsed numeric test result extracted from sandbox stdout/stderr."""

    passed: int = Field(default=0, ge=0, description="Number of tests that passed.")
    failed: int = Field(default=0, ge=0, description="Number of tests that failed.")
    errors: int = Field(default=0, ge=0, description="Number of test errors.")
    skipped: int = Field(default=0, ge=0, description="Number of tests skipped.")
    is_complete: bool = Field(
        default=False,
        description=(
            "True when at least one numeric result was successfully parsed from output. "
            "False means the output could not be parsed (treat as INCOMPLETE)."
        ),
    )


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class ValidationRequest(BaseModel):
    """Optional body for POST /{repository_id}/{execution_id}/run."""

    run_notes: Optional[str] = Field(
        None,
        max_length=500,
        description="Optional notes attached to this validation run.",
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "run_notes": "Post-Day-5 execution quality check."
            }
        }
    }


# ---------------------------------------------------------------------------
# Validation Record (persisted + returned)
# ---------------------------------------------------------------------------


class ValidationRecord(BaseModel):
    """Full persistent record for a completed validation run.

    Stored at: workspace/{repository_id}/validations/{validation_id}.json
    """

    validation_id: str = Field(..., description="Unique UUID for this validation run.")
    repository_id: str = Field(..., description="Repository workspace identifier.")
    execution_id: str = Field(..., description="Execution this validation targets.")
    framework: TestFramework = Field(..., description="Detected test framework.")
    command: List[str] = Field(
        default_factory=list,
        description="Exact command executed inside the Docker sandbox (allowlisted).",
    )
    exit_code: Optional[int] = Field(
        None,
        description="Container exit code; None when sandbox was blocked.",
    )
    timed_out: bool = Field(
        default=False,
        description="True when the sandbox exceeded its timeout limit.",
    )
    oom_killed: bool = Field(
        default=False,
        description="True when the sandbox container was killed by the OOM killer.",
    )
    stdout: str = Field(
        default="",
        description="Captured stdout from sandbox (truncated to 50 000 characters).",
    )
    stderr: str = Field(
        default="",
        description="Captured stderr from sandbox (truncated to 50 000 characters).",
    )
    parsed_result: ParsedTestResult = Field(
        default_factory=ParsedTestResult,
        description="Parsed numeric test counters extracted from output.",
    )
    quality_gate_decision: QualityGateDecision = Field(
        ..., description="Final quality gate outcome (never set by LLM)."
    )
    llm_explanation: Optional[str] = Field(
        None,
        description=(
            "Optional human-readable summary generated by LLM AFTER the quality gate "
            "decision is determined. This field never affects quality_gate_decision."
        ),
    )
    run_notes: Optional[str] = Field(None, description="Caller-provided notes.")
    duration_seconds: Optional[float] = Field(
        None, description="Wall-clock seconds the sandbox ran."
    )
    created_at: str = Field(..., description="ISO 8601 timestamp when validation started.")
    completed_at: Optional[str] = Field(
        None, description="ISO 8601 timestamp when validation finished."
    )
    execution_status: ExecutionStatus = Field(
        default=ExecutionStatus.COMPLETED,
        description="Status of the execution run being validated (COMPLETED or PARTIALLY_COMPLETED).",
    )
    execution_scope: str = Field(
        default="FULL",
        description="FULL for completed executions, PARTIAL for partially completed executions.",
    )
    docker_image: Optional[str] = Field(
        None, description="Docker image used for sandbox execution."
    )
    blocked_reason: Optional[str] = Field(
        None,
        description="Human-readable reason when quality_gate_decision is BLOCKED.",
    )
    planned_task_id: Optional[str] = Field(
        default=None,
        description="Planned Testing Agent task ID if executed during plan execution.",
    )
    validation_endpoint_consumed: bool = Field(
        default=True,
        description="Whether the explicit validation API/caller has already claimed this record.",
    )


# ---------------------------------------------------------------------------
# API Response Models
# ---------------------------------------------------------------------------


class ValidationResponse(BaseModel):
    """Response returned by POST /run."""

    validation_id: str
    repository_id: str
    execution_id: str
    quality_gate_decision: QualityGateDecision
    framework: TestFramework
    parsed_result: ParsedTestResult
    execution_status: ExecutionStatus = ExecutionStatus.COMPLETED
    execution_scope: str = "FULL"
    duration_seconds: Optional[float] = None
    created_at: str
    completed_at: Optional[str] = None
    message: str = Field(default="Validation complete.")
    llm_explanation: Optional[str] = None
    blocked_reason: Optional[str] = None
    timed_out: bool = False
    oom_killed: bool = False


class ValidationStatusResponse(BaseModel):
    """Lightweight response returned by GET /{repository_id}/{validation_id}."""

    validation_id: str
    repository_id: str
    execution_id: str
    quality_gate_decision: QualityGateDecision
    framework: TestFramework
    execution_status: ExecutionStatus = ExecutionStatus.COMPLETED
    execution_scope: str = "FULL"
    exit_code: Optional[int] = None
    timed_out: bool = False
    oom_killed: bool = False
    duration_seconds: Optional[float] = None
    created_at: str
    completed_at: Optional[str] = None


class ValidationReportResponse(BaseModel):
    """Full report returned by GET /{repository_id}/{execution_id}/report."""

    validation_id: str
    repository_id: str
    execution_id: str
    framework: TestFramework
    command: List[str]
    execution_status: ExecutionStatus = ExecutionStatus.COMPLETED
    execution_scope: str = "FULL"
    exit_code: Optional[int] = None
    timed_out: bool = False
    oom_killed: bool = False
    stdout: str
    stderr: str
    parsed_result: ParsedTestResult
    quality_gate_decision: QualityGateDecision
    llm_explanation: Optional[str] = None
    run_notes: Optional[str] = None
    duration_seconds: Optional[float] = None
    docker_image: Optional[str] = None
    blocked_reason: Optional[str] = None
    created_at: str
    completed_at: Optional[str] = None

