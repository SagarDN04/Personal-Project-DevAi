"""Data models and validation schemas for AI interactions and health endpoints."""

from typing import List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


class ChatHistoryMessage(BaseModel):
    """Single prior conversation turn for multi-turn workspace context."""

    role: Literal["user", "assistant"]
    content: str


class ToolExecutionTrace(BaseModel):
    """Structured audit summary of a workspace tool invocation."""

    tool: str
    ok: bool
    detail: Optional[str] = None


class ChatRequest(BaseModel):
    """Request payload schema for the AI chat endpoint."""

    prompt: str = Field(
        ...,
        description="User prompt or instruction for the AI model.",
        examples=["Explain what DevPilot AI is."],
    )
    repository_id: Optional[str] = Field(
        default=None,
        description="Active repository workspace UUID for repository-aware inspection and tool execution.",
    )
    active_file: Optional[str] = Field(
        default=None,
        description="Optional workspace-relative path of the file currently open in the editor.",
    )
    mode: Literal["auto", "analyze", "code"] = Field(
        default="auto",
        description="Execution mode: 'auto' classifies intent, 'analyze' enforces read-only tools, 'code' enables file edits/tests.",
    )
    history: List[ChatHistoryMessage] = Field(
        default_factory=list,
        description="Optional recent conversation turns.",
    )
    confirm_destructive: bool = Field(
        default=False,
        description="Explicit user confirmation for destructive file operations such as delete_file.",
    )

    @field_validator("prompt")
    @classmethod
    def validate_non_empty_prompt(cls, value: str) -> str:
        """Ensure the prompt is not empty or composed solely of whitespace."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Prompt cannot be empty or contain only whitespace.")
        return stripped

    model_config = {
        "json_schema_extra": {
            "example": {
                "prompt": "Explain what DevPilot AI is."
            }
        }
    }


class ChatResponse(BaseModel):
    """Response payload schema for the AI chat endpoint."""

    response: str = Field(
        ...,
        description="The AI-generated response text.",
        examples=[
            "DevPilot AI is an AI-powered autonomous software engineering platform that uses multiple specialized AI agents..."
        ],
    )
    model: Optional[str] = Field(
        default=None,
        description="The LLM model identifier used to generate the response.",
        examples=["openai/gpt-oss-120b"],
    )
    repository_id: Optional[str] = Field(
        default=None,
        description="Active repository workspace UUID if repository-aware execution ran.",
    )
    mode_used: Optional[str] = Field(
        default=None,
        description="Mode applied for the request ('analyze' or 'code').",
    )
    accessed_files: List[str] = Field(
        default_factory=list,
        description="Workspace-relative file paths actually read/inspected during this turn.",
    )
    modified_files: List[str] = Field(
        default_factory=list,
        description="Workspace-relative file paths created, edited, or deleted during this turn.",
    )
    tools_used: List[ToolExecutionTrace] = Field(
        default_factory=list,
        description="Audit list of workspace tools invoked during this turn.",
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "response": "DevPilot AI is an AI-powered autonomous software engineering platform...",
                "model": "openai/gpt-oss-120b"
            }
        }
    }


class HealthResponse(BaseModel):
    """Response schema for backend health check."""

    status: str = Field(..., description="Overall health status", examples=["healthy"])
    app: str = Field(..., description="Application name", examples=["DevPilot AI"])
    version: str = Field(..., description="Application version", examples=["0.1.0"])
    groq_configured: bool = Field(..., description="Whether Groq API key is configured", examples=[True])
    groq_model: str = Field(..., description="Active Groq model identifier", examples=["openai/gpt-oss-120b"])

