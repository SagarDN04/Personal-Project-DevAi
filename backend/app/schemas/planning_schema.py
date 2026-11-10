"""Pydantic schemas for the DevPilot AI Supervisor & Planning Multi-Agent System."""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator


class RequestClassification(BaseModel):
    """Schema representing the classification of a user development request."""

    request_type: str = Field(
        ...,
        description="Categorized request type (e.g., 'AUTHENTICATION', 'FEATURE_ADDITION', 'BUG_FIX', 'REFACTORING', 'DATABASE', 'PERFORMANCE').",
        examples=["AUTHENTICATION"],
    )
    summary: str = Field(
        ...,
        description="Concise summary of the classified user intent.",
        examples=["Add JWT authentication and token verification to API."],
    )
    target_components: List[str] = Field(
        default_factory=list,
        description="Key architectural components targeted by the request.",
        examples=[["auth", "api", "config"]],
    )


class PlanningRequest(BaseModel):
    """Request payload for generating an engineering execution plan."""

    request: str = Field(
        ...,
        description="User software engineering task or feature request.",
        examples=["Add JWT authentication to my FastAPI project."],
    )
    constraints: List[str] = Field(
        default_factory=list,
        description="Optional technical constraints or design requirements to follow.",
        examples=[
            [
                "Preserve existing API functionality",
                "Use the existing project architecture",
            ]
        ],
    )

    @field_validator("request")
    @classmethod
    def validate_request_not_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped or len(stripped) < 3:
            raise ValueError("Development request cannot be empty or fewer than 3 characters.")
        return stripped

    model_config = {
        "json_schema_extra": {
            "example": {
                "request": "Add JWT authentication to my FastAPI project",
                "constraints": [
                    "Preserve existing API functionality",
                    "Use the existing project architecture"
                ]
            }
        }
    }


class RepositoryContext(BaseModel):
    """Context summary extracted from repository metadata and Day 3 code intelligence."""

    repository_id: str
    repository_name: str
    languages: List[str] = Field(default_factory=list)
    frameworks: List[str] = Field(default_factory=list)
    total_files: int = 0
    indexed_files: List[str] = Field(default_factory=list)
    symbols_summary: Dict[str, int] = Field(default_factory=dict)
    high_centrality_files: List[str] = Field(
        default_factory=list,
        description="Files with the highest number of dependent incoming references.",
    )


class CodeAnalysisResult(BaseModel):
    """Structured analysis produced by the Code Analyst Agent."""

    relevant_files: List[str] = Field(
        default_factory=list,
        description="Actual project files directly or indirectly relevant to the request.",
    )
    relevant_symbols: List[str] = Field(
        default_factory=list,
        description="Existing classes, functions, or methods pertinent to the request.",
    )
    existing_architecture: str = Field(
        ...,
        description="Overview of current architecture and conventions relevant to the task.",
    )
    potential_changes: List[str] = Field(
        default_factory=list,
        description="Specific changes or additions proposed across target files.",
    )
    technical_observations: List[str] = Field(
        default_factory=list,
        description="Observations regarding code style, dependencies, and entry points.",
    )


class PlannedTask(BaseModel):
    """Schema representing an individual planned engineering task."""

    task_id: str = Field(..., description="Unique task identifier (e.g., 'TASK-01').", examples=["TASK-01"])
    title: str = Field(..., description="Short task title.", examples=["Configure JWT settings"])
    description: str = Field(..., description="Detailed technical description of the task.")
    assigned_agent: str = Field(
        ...,
        description="Designated agent role (e.g., 'Code Analyst', 'Planning Agent', 'Task Router', 'Risk Analyzer', 'Developer Agent', 'Testing Agent', 'Supervisor').",
        examples=["Developer Agent"],
    )
    priority: str = Field(
        default="MEDIUM",
        description="Priority level: 'LOW', 'MEDIUM', 'HIGH', or 'CRITICAL'.",
        examples=["HIGH"],
    )
    target_files: List[str] = Field(
        default_factory=list,
        description="Files created, modified, or verified by this task.",
        examples=[["app/core/config.py"]],
    )
    dependencies: List[str] = Field(
        default_factory=list,
        description="IDs of prerequisite tasks that must complete before this task.",
        examples=[[]],
    )
    estimated_complexity: str = Field(
        default="MEDIUM",
        description="Complexity estimate: 'LOW', 'MEDIUM', or 'HIGH'.",
        examples=["LOW"],
    )
    expected_outcome: str = Field(..., description="Specific verifiable deliverable of the task.")
    validation_criteria: List[str] = Field(
        default_factory=list,
        description="Concrete acceptance criteria to verify completion.",
    )


class RiskItem(BaseModel):
    """Schema representing an identified technical, architectural, or security risk."""

    risk_id: str = Field(..., description="Unique risk identifier (e.g., 'RISK-01').")
    category: str = Field(
        ...,
        description="Risk category: 'SECURITY', 'BREAKING_CHANGE', 'DEPENDENCY', 'DATABASE', 'CONFIGURATION', or 'PERFORMANCE'.",
    )
    description: str = Field(..., description="Description of the potential hazard or impact.")
    severity: str = Field(
        ...,
        description="Risk severity: 'LOW', 'MEDIUM', 'HIGH', or 'CRITICAL'.",
    )
    affected_files: List[str] = Field(default_factory=list, description="Files associated with this risk.")
    suggested_mitigation: str = Field(..., description="Actionable mitigation to neutralize the risk.")


class RiskAssessment(BaseModel):
    """Structured assessment produced by the Risk Analyzer Agent."""

    overall_risk_level: str = Field(
        default="LOW",
        description="Overall project risk severity: 'LOW', 'MEDIUM', 'HIGH', or 'CRITICAL'.",
    )
    identified_risks: List[RiskItem] = Field(default_factory=list)
    testing_requirements: List[str] = Field(default_factory=list)
    security_precautions: List[str] = Field(default_factory=list)


class ExecutionPlanResponse(BaseModel):
    """Full execution plan generated by the multi-agent planning system."""

    plan_id: str = Field(..., description="Unique execution plan UUID.")
    repository_id: str = Field(..., description="Target repository workspace UUID.")
    user_request: str = Field(..., description="Original user prompt / request.")
    classification: RequestClassification
    repository_analysis: CodeAnalysisResult
    tasks: List[PlannedTask] = Field(default_factory=list)
    execution_order: List[List[str]] = Field(
        default_factory=list,
        description="Topologically sorted execution stages containing task IDs that can execute in order.",
    )
    risk_assessment: RiskAssessment
    approval_status: str = Field(
        default="PENDING_APPROVAL",
        description="Approval state: 'PENDING_APPROVAL', 'APPROVED', or 'REJECTED'.",
    )
    created_at: str = Field(..., description="ISO 8601 creation timestamp.")
    approved_at: Optional[str] = Field(None, description="ISO 8601 approval timestamp if approved.")
    approval_notes: Optional[str] = Field(None, description="User notes recorded during approval.")


class PlanApprovalResponse(BaseModel):
    """Response returned upon successfully recording plan approval."""

    plan_id: str
    repository_id: str
    status: str = Field(default="APPROVED")
    message: str = Field(
        default="Execution plan approved successfully. Ready for agent code execution in subsequent milestone."
    )
    approved_at: str

