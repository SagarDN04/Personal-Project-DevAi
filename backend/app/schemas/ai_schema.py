"""Data models and validation schemas for AI interactions and health endpoints."""

from typing import Optional
from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    """Request payload schema for the AI chat endpoint."""

    prompt: str = Field(
        ...,
        description="User prompt or instruction for the AI model.",
        examples=["Explain what DevPilot AI is."],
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

