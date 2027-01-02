"""Schemas for repository analysis, upload handling, and structural metadata."""

import re
from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field

UUID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def is_valid_uuid(value: str) -> bool:
    """Return True if *value* matches canonical UUID hex format (8-4-4-4-12)."""
    return isinstance(value, str) and bool(UUID_PATTERN.match(value))


class RepositoryAnalysisResponse(BaseModel):
    """Schema representing the completed analysis of an uploaded repository."""

    repository_id: str = Field(
        ...,
        description="Unique identifier assigned to the uploaded repository workspace.",
        examples=["4b6385cf-52f0-4fa4-8b63-88ec0c5b3c58"],
    )
    repository_name: str = Field(
        ...,
        description="Inferred or extracted name of the repository.",
        examples=["my-react-project"],
    )
    languages: List[str] = Field(
        default_factory=list,
        description="List of detected programming and markup languages.",
        examples=[["JavaScript", "TypeScript", "CSS"]],
    )
    frameworks: List[str] = Field(
        default_factory=list,
        description="List of detected frameworks and primary libraries.",
        examples=[["React", "Vite", "Tailwind CSS"]],
    )
    important_files: List[str] = Field(
        default_factory=list,
        description="Identified key files such as package manifests, configs, and entrypoints.",
        examples=[["package.json", "src/App.tsx", "src/main.tsx"]],
    )
    file_count: int = Field(
        default=0,
        description="Total number of relevant project files scanned.",
        examples=[42],
    )
    directory_count: int = Field(
        default=0,
        description="Total number of scanned directories.",
        examples=[8],
    )
    file_tree: Optional[str] = Field(
        default=None,
        description="Formatted hierarchical string representation of the project structure.",
    )
    summary: Optional[str] = Field(
        default=None,
        description="AI-generated repository overview and executive summary.",
        examples=["This is a modern single-page React application bundled with Vite..."],
    )
    project_overview: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Detailed structured breakdown including purpose, technologies, and architecture.",
    )
    status: str = Field(
        default="analysis_completed",
        description="Current processing status.",
        examples=["analysis_completed"],
    )
    imported_file_count: Optional[int] = Field(
        default=None,
        description="Count of files successfully written into the repository workspace.",
    )
    excluded_file_count: int = Field(
        default=0,
        description="Count of files skipped due to ignored directory or secret exclusion rules.",
    )
    failed_file_count: int = Field(
        default=0,
        description="Count of eligible files that failed during import persistence.",
    )
    indexed_file_count: Optional[int] = Field(
        default=None,
        description="Count of files indexed by CodeIndexer AST pipeline.",
    )
    workspace_init_status: str = Field(
        default="INITIALIZED",
        description="Workspace initialization state (INITIALIZED, INITIALIZED_EMPTY, or BLOCKED_*).",
    )
    import_status: str = Field(
        default="COMPLETED",
        description="Overall import workflow status.",
    )
    failure_reason: Optional[str] = Field(
        default=None,
        description="Diagnostic failure or warning reason when import/indexing encountered issues.",
    )
    project_mode: str = Field(
        default="existing_repo",
        description="Project origin mode: empty_project | existing_repo.",
    )
    lifecycle_state: str = Field(
        default="INITIALIZED",
        description="Workspace lifecycle state (EMPTY_INITIALIZED, REQUIREMENTS_ANALYZED, GENERATING_IN_SANDBOX, READY_FOR_FINALIZATION, FINALIZED, INITIALIZED).",
    )
    target_directory_configured: bool = Field(
        default=False,
        description="Whether a canonical local destination directory is linked for finalization sync.",
    )
    target_directory_label: Optional[str] = Field(
        default=None,
        description="Safe display basename of the linked destination folder (never exposes raw host prefix).",
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "repository_id": "4b6385cf-52f0-4fa4-8b63-88ec0c5b3c58",
                "repository_name": "my-project",
                "languages": ["JavaScript", "CSS"],
                "frameworks": ["React", "Vite"],
                "important_files": ["package.json", "src/App.tsx", "src/main.tsx"],
                "file_count": 12,
                "directory_count": 3,
                "summary": "DevPilot AI identified a React single-page frontend application created with Vite...",
                "status": "analysis_completed"
            }
        }
    }


class RepositoryInfoResponse(BaseModel):
    """Schema for querying existing repository metadata."""

    repository_id: str
    repository_name: str
    exists: bool
    languages: List[str] = Field(default_factory=list)
    frameworks: List[str] = Field(default_factory=list)
    file_count: int = 0
    status: str


class BulkDeleteRequest(BaseModel):
    """Request schema for bulk repository deletion."""

    repository_ids: List[str] = Field(
        ...,
        description="List of repository IDs to delete.",
        examples=[["4b6385cf-52f0-4fa4-8b63-88ec0c5b3c58", "5c7496df-63f1-5fa5-9c74-99fd1d6c4d69"]],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "repository_ids": [
                    "4b6385cf-52f0-4fa4-8b63-88ec0c5b3c58",
                    "5c7496df-63f1-5fa5-9c74-99fd1d6c4d69"
                ]
            }
        }
    }


class BulkDeleteResult(BaseModel):
    """Result for a single repository in a bulk delete operation."""

    repository_id: str
    success: bool
    message: Optional[str] = None


class BulkDeleteResponse(BaseModel):
    """Response schema for bulk repository deletion with per-repository results."""

    deleted: List[str] = Field(default_factory=list, description="Successfully deleted repository IDs.")
    failed: List[BulkDeleteResult] = Field(default_factory=list, description="Failed deletions with reasons.")
    total_requested: int = Field(..., description="Total number of unique repositories requested for deletion.")
    total_deleted: int = Field(default=0, description="Number of successfully deleted repositories.")
    total_failed: int = Field(default=0, description="Number of failed deletions.")

    model_config = {
        "json_schema_extra": {
            "example": {
                "deleted": ["4b6385cf-52f0-4fa4-8b63-88ec0c5b3c58"],
                "failed": [
                    {"repository_id": "00000000-0000-0000-0000-000000000000", "success": False, "message": "Repository workspace not found"}
                ],
                "total_requested": 2,
                "total_deleted": 1,
                "total_failed": 1
            }
        }
    }


class DeleteResponse(BaseModel):
    """Response schema for single repository deletion."""

    success: bool = Field(..., description="Whether the deletion succeeded.")
    repository_id: str = Field(..., description="The repository ID that was targeted.")
    message: str = Field(..., description="Human-readable result message.")

    model_config = {
        "json_schema_extra": {
            "example": {
                "success": True,
                "repository_id": "4b6385cf-52f0-4fa4-8b63-88ec0c5b3c58",
                "message": "Repository workspace deleted successfully"
            }
        }
    }


class ProjectTemplateInfo(BaseModel):
    """Metadata for an available autonomous project scaffold template."""

    template_id: str
    label: str
    description: str
    languages: List[str] = Field(default_factory=list)
    frameworks: List[str] = Field(default_factory=list)
    environment_steps: List[str] = Field(default_factory=list)


class CreateProjectRequest(BaseModel):
    """Request schema for autonomous project workspace creation and scaffolding."""

    project_name: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="Name of the new project workspace to create.",
        examples=["student-portal"],
    )
    description: str = Field(
        default="",
        max_length=4000,
        description="Natural-language description of the application and stack to scaffold.",
        examples=["Full-stack Student Management System using React and FastAPI with SQLite"],
    )
    project_type: Optional[str] = Field(
        default="auto",
        description="Optional template ID (e.g. 'react_typescript', 'react_fastapi', 'node_express', 'python_django', 'java_spring_boot', 'python_fastapi') or 'auto'.",
    )
    authorize_env_init: bool = Field(
        default=False,
        description="When True, creates an isolated local Python .venv without downloading external packages.",
    )
    organization_id: Optional[str] = Field(
        default=None,
        description="Optional organization ID under which this project is shared.",
    )


class CreateProjectResponse(RepositoryAnalysisResponse):
    """Response returned after autonomous workspace creation, scaffolding, and AST indexing."""

    project_type: str
    template_label: str
    created_files: List[str] = Field(default_factory=list)
    indexed_files_count: int = 0
    environment_setup: Dict[str, Any] = Field(default_factory=dict)


class InitEmptyProjectRequest(BaseModel):
    """Request schema for opening/registering an empty local directory as a new project target."""

    folder_name: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="Display name of the opened empty local folder.",
    )
    target_directory: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Optional canonical absolute local directory path for direct post-approval synchronization.",
    )
    project_type: Optional[str] = Field(
        default="auto",
        description="Optional technology stack hint.",
    )
    initial_requirements: Optional[str] = Field(
        default=None,
        max_length=4000,
        description="Optional initial project requirements entered during folder initialization.",
    )
    organization_id: Optional[str] = Field(
        default=None,
        description="Optional organization ID owning the workspace.",
    )

