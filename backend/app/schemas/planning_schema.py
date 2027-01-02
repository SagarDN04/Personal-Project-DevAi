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
    selected_stack: Optional[str] = Field(
        default=None,
        description="Optional explicit stack template ID chosen/confirmed by user (e.g., react_fastapi, python_fastapi, go_service).",
    )
    clarification_answers: Dict[str, str] = Field(
        default_factory=dict,
        description="Optional answers resolving requirement ambiguities before plan generation.",
    )
    skip_clarification: bool = Field(
        default=True,
        description="If False and ambiguities remain on a greenfield project, surface clarification questions.",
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
        description="Designated agent role (e.g., 'Code Analyst', 'Planning Agent', 'Task Router', 'Risk Analyzer', 'Documentation Agent', 'Developer Agent', 'Testing Agent', 'Code Review Agent', 'Supervisor').",
        examples=["Developer Agent"],
    )
    task_type: Optional[str] = Field(
        default=None,
        description="Task execution category: ANALYSIS | DOCUMENTATION | PLANNING | IMPLEMENTATION | TESTING | VALIDATION.",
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
    requirements_profile: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Structured requirements breakdown extracted for greenfield/feature workflows.",
    )
    architecture_plan: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Generated architecture blueprint (directories, file responsibilities, dependencies).",
    )
    clarification_questions: List[str] = Field(
        default_factory=list,
        description="Optional follow-up clarification prompts when requirements contain ambiguities.",
    )


class RequirementsAnalyzeResponse(BaseModel):
    """Structured analysis & clarification questions returned before planning a new project."""

    repository_id: str
    is_empty_project: bool = False
    category: str
    complexity: str
    frontend_stack: Optional[str] = None
    backend_stack: Optional[str] = None
    database: Optional[str] = None
    orm: Optional[str] = None
    auth_required: bool = False
    auth_mechanism: Optional[str] = None
    entities: List[str] = Field(default_factory=list)
    api_features: List[str] = Field(default_factory=list)
    testing_framework: str = "pytest"
    template_id: str = "python_fastapi"
    clarification_needed: bool = False
    clarification_questions: List[str] = Field(default_factory=list)
    architecture_plan: Dict[str, Any] = Field(default_factory=dict)


class PlanApprovalResponse(BaseModel):
    """Response returned upon successfully recording plan approval."""

    plan_id: str
    repository_id: str
    status: str = Field(default="APPROVED")
    message: str = Field(
        default="Execution plan approved successfully. Ready for agent code execution in subsequent milestone."
    )
    approved_at: str

