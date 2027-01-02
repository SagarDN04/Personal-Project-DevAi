"""Pydantic schemas for Day 5 Code Generation & Safe Patch Execution Engine.

Defines models for code changes, patch validation, task execution results,
execution lifecycle management, and rollback tracking.
"""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class ChangeType(str, Enum):
    """Type of change applied to a file during code generation."""

    CREATE = "CREATE"
    MODIFY = "MODIFY"
    DELETE = "DELETE"


class ExecutionStatus(str, Enum):
    """Lifecycle states of an execution run."""

    PENDING = "PENDING"
    GENERATING = "GENERATING"
    VALIDATING = "VALIDATING"
    APPLYING = "APPLYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    ROLLING_BACK = "ROLLING_BACK"
    ROLLED_BACK = "ROLLED_BACK"


class TaskExecutionStatus(str, Enum):
    """Per-task execution state."""

    PENDING = "PENDING"
    GENERATING = "GENERATING"
    VALIDATING = "VALIDATING"
    APPLYING = "APPLYING"
    COMPLETED = "COMPLETED"
    NO_CHANGES_REQUIRED = "NO_CHANGES_REQUIRED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"


class ValidationStatus(str, Enum):
    """Result of patch validation."""

    VALID = "VALID"
    INVALID = "INVALID"
    REJECTED = "REJECTED"


# ---------------------------------------------------------------------------
# Code Change — Output of CodeGenerationAgent
# ---------------------------------------------------------------------------


class CodeChange(BaseModel):
    """Represents a generated code change for a single task."""

    task_id: str = Field(..., description="Task ID from the approved execution plan.")
    change_type: ChangeType = Field(..., description="CREATE, MODIFY, or DELETE.")
    target_file: str = Field(
        ...,
        description="Relative path of the target file within the repository workspace.",
    )
    unified_diff: str = Field(
        default="",
        description="Unified diff string (+/-) for MODIFY operations; empty for CREATE/DELETE.",
    )
    new_content: Optional[str] = Field(
        None,
        description="Full file content for CREATE operations; None for MODIFY/DELETE.",
    )
    explanation: str = Field(..., description="Human-readable explanation of the change.")
    expected_result: str = Field(..., description="What this change is expected to achieve.")
    validation_notes: List[str] = Field(
        default_factory=list,
        description="Notes for reviewers validating correctness of this change.",
    )
    generated_at: str = Field(..., description="ISO 8601 timestamp of generation.")

    model_config = {
        "json_schema_extra": {
            "example": {
                "task_id": "TASK-02",
                "change_type": "CREATE",
                "target_file": "app/core/security.py",
                "unified_diff": "",
                "new_content": "import jwt\n\ndef create_token(data): ...",
                "explanation": "Creates JWT utility module.",
                "expected_result": "Token creation and verification functions available.",
                "validation_notes": ["Ensure SECRET_KEY loaded from environment."],
                "generated_at": "2026-01-01T00:00:00+00:00",
            }
        }
    }


# ---------------------------------------------------------------------------
# Patch Validation
# ---------------------------------------------------------------------------


class PatchValidationResult(BaseModel):
    """Structured result of validating a generated code change."""

    task_id: str = Field(..., description="Task ID associated with this change.")
    target_file: str = Field(..., description="Relative file path being validated.")
    change_type: ChangeType
    status: ValidationStatus = Field(..., description="VALID, INVALID, or REJECTED.")
    rejection_reason: Optional[str] = Field(
        None,
        description="Human-readable reason for rejection (None when status is VALID).",
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="Non-fatal warnings for reviewer attention.",
    )
    resolved_path: Optional[str] = Field(
        None,
        description="Absolute resolved path after path traversal check (not exposed externally).",
    )
    validated_at: str = Field(..., description="ISO 8601 validation timestamp.")


# ---------------------------------------------------------------------------
# Task Execution Result
# ---------------------------------------------------------------------------


class TaskExecutionResult(BaseModel):
    """Per-task execution outcome recorded by CodeExecutorAgent."""

    task_id: str = Field(..., description="Corresponding planned task ID.")
    task_title: str = Field(default="", description="Human-readable task title.")
    task_type: Optional[str] = Field(default=None, description="Classified task type (ANALYSIS, DOCUMENTATION, PLANNING, IMPLEMENTATION, TESTING, VALIDATION).")
    status: TaskExecutionStatus = Field(..., description="Per-task execution status.")
    changes_applied: List[str] = Field(
        default_factory=list,
        description="Relative file paths that were successfully created/modified/deleted.",
    )
    output_summary: Optional[str] = Field(
        default=None,
        description="Structured findings, analysis report, or documentation summary produced by non-mutating or doc tasks.",
    )
    accessed_files: List[str] = Field(
        default_factory=list,
        description="Repository-relative paths actually inspected while running this task.",
    )
    tools_used: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Controlled repository tool invocations executed for this task.",
    )
    validation_results: List[PatchValidationResult] = Field(
        default_factory=list,
        description="Validation details for each generated change.",
    )
    error_message: Optional[str] = Field(
        None, description="Error detail if the task failed."
    )
    started_at: Optional[str] = Field(None, description="ISO 8601 task start timestamp.")
    completed_at: Optional[str] = Field(None, description="ISO 8601 task completion timestamp.")


# ---------------------------------------------------------------------------
# Execution Request & Response
# ---------------------------------------------------------------------------


class ExecutionRequest(BaseModel):
    """Explicit user request to execute an approved plan."""

    confirm_execution: bool = Field(
        ...,
        description=(
            "Must be explicitly set to true. Prevents accidental execution. "
            "The plan must already be in APPROVED status before submitting this request."
        ),
    )
    execution_notes: Optional[str] = Field(
        None,
        description="Optional notes or comments attached to this execution run.",
        max_length=1000,
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "confirm_execution": True,
                "execution_notes": "Proceeding with Day 5 safe patch execution.",
            }
        }
    }


class ExecutionResponse(BaseModel):
    """Response returned when execution is initiated or completed."""

    execution_id: str = Field(..., description="Unique execution run UUID.")
    plan_id: str = Field(..., description="Approved plan this execution targets.")
    repository_id: str = Field(..., description="Target repository workspace UUID.")
    status: ExecutionStatus = Field(..., description="Overall execution lifecycle status.")
    task_results: List[TaskExecutionResult] = Field(
        default_factory=list,
        description="Per-task execution results.",
    )
    files_created: List[str] = Field(
        default_factory=list,
        description="Relative paths of files created during execution.",
    )
    files_modified: List[str] = Field(
        default_factory=list,
        description="Relative paths of files modified during execution.",
    )
    files_deleted: List[str] = Field(
        default_factory=list,
        description="Relative paths of files deleted during execution.",
    )
    total_tasks: int = Field(default=0)
    completed_tasks: int = Field(default=0)
    failed_tasks: int = Field(default=0)
    tasks_blocked: int = Field(default=0)
    tasks_skipped: int = Field(default=0)
    source_repository_ref: Optional[str] = Field(default=None, description="Safe non-sensitive source repository reference.")
    execution_workspace_ref: Optional[str] = Field(default=None, description="Safe non-sensitive execution workspace reference.")
    workspace_init_status: Optional[str] = Field(default=None, description="Workspace initialization verification state (VERIFIED / FAILED).")
    files_discovered: int = Field(default=0, description="Number of copyable project files discovered in execution workspace.")
    files_inspected: int = Field(default=0, description="Number of unique project files actually inspected by agents.")
    test_framework_detected: Optional[str] = Field(default=None)
    tests_executed: int = Field(default=0)
    tests_passed: int = Field(default=0)
    tests_failed: int = Field(default=0)
    quality_gate_verdict: Optional[str] = Field(default=None)
    lifecycle_state: Optional[str] = Field(default=None, description="Updated workspace lifecycle state.")
    finalization_required: bool = Field(default=False, description="True when execution produced isolated changes awaiting finalization sync.")
    error_message: Optional[str] = Field(None, description="Top-level error if execution aborted.")
    started_at: Optional[str] = Field(None, description="ISO 8601 execution start timestamp.")
    completed_at: Optional[str] = Field(None, description="ISO 8601 execution completion timestamp.")

    # Note: workspace_path is intentionally excluded to avoid leaking host filesystem paths.


class ExecutionStatusResponse(BaseModel):
    """Lightweight status summary for polling or retrieval."""

    execution_id: str
    plan_id: str
    repository_id: str
    status: ExecutionStatus
    total_tasks: int
    completed_tasks: int
    failed_tasks: int
    files_changed: int = Field(
        default=0, description="Total number of files created + modified + deleted."
    )
    can_rollback: bool = Field(
        default=False,
        description="Whether a rollback operation is available for this execution.",
    )
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


class RollbackResponse(BaseModel):
    """Response returned after a rollback operation."""

    execution_id: str
    plan_id: str
    repository_id: str
    rollback_status: str = Field(
        ...,
        description="ROLLED_BACK, PARTIAL_ROLLBACK, or ROLLBACK_FAILED.",
    )
    status: Optional[str] = Field(
        default=None,
        description="Alias for rollback_status for backwards compatibility.",
    )
    files_restored: List[str] = Field(
        default_factory=list,
        description="Relative paths of files restored to their pre-execution state.",
    )
    files_removed: List[str] = Field(
        default_factory=list,
        description="Relative paths of created files removed during rollback.",
    )
    errors: List[str] = Field(
        default_factory=list,
        description="Per-file rollback errors, if any.",
    )
    rolled_back_at: str = Field(..., description="ISO 8601 rollback completion timestamp.")
    message: str = Field(default="Rollback completed.")


class GeneratedFilePayload(BaseModel):
    """Relative path and UTF-8 content for browser File System Access finalization."""

    relative_path: str
    content: str


class FinalizeExecutionRequest(BaseModel):
    """Explicit confirmation to synchronize validated execution files into destination directory."""

    confirm_finalize: bool = Field(..., description="Must be True to synchronize generated files.")
    overwrite_conflicts: bool = Field(
        default=False,
        description="Must be True to overwrite existing conflicting destination files.",
    )


class FinalizeExecutionResponse(BaseModel):
    """Summary returned after finalizing or checking conflicts on destination synchronization."""

    execution_id: str
    repository_id: str
    status: str  # FINALIZED | CONFLICT_DETECTED
    lifecycle_state: str
    files_written: List[str] = Field(default_factory=list)
    conflicts: List[str] = Field(default_factory=list)
    indexed_file_count: int = 0
    destination_synced: bool = False
    target_directory_label: Optional[str] = None
    message: str = ""
    generated_files: List[GeneratedFilePayload] = Field(default_factory=list)

