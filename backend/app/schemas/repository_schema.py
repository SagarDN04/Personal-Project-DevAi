"""Schemas for repository analysis, upload handling, and structural metadata."""

from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field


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

