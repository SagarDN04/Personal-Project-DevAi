"""Application configuration and settings management for DevPilot AI.

Loads environment variables safely using python-dotenv and Pydantic Settings.
Ensures API keys are never hardcoded and sensitive credentials remain secure.
"""

from functools import lru_cache
from pathlib import Path
from typing import List, Union

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Locate .env file relative to backend root: backend/.env
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ENV_PATH = BACKEND_DIR / ".env"

# Explicitly load .env if present
if ENV_PATH.exists():
    load_dotenv(dotenv_path=ENV_PATH)
else:
    load_dotenv()


class Settings(BaseSettings):
    """Central configuration class for DevPilot AI backend."""

    # Project metadata
    PROJECT_NAME: str = "DevPilot AI"
    DESCRIPTION: str = "Autonomous AI Software Engineer - Backend API and Multi-Agent Engine"
    API_VERSION: str = "0.1.0"
    ENVIRONMENT: str = Field(default="development", alias="ENVIRONMENT")

    # Server configuration
    HOST: str = Field(default="127.0.0.1", alias="HOST")
    PORT: int = Field(default=8000, alias="PORT")
    LOG_LEVEL: str = Field(default="INFO", alias="LOG_LEVEL")

    # Workspace and Upload Configuration
    WORKSPACE_DIR: Path = Field(
        default=BACKEND_DIR.parent / "workspace",
        alias="WORKSPACE_DIR",
    )
    MAX_UPLOAD_SIZE_BYTES: int = Field(
        default=50 * 1024 * 1024,  # 50 MB
        alias="MAX_UPLOAD_SIZE_BYTES",
    )
    MAX_EXTRACTED_SIZE_BYTES: int = Field(
        default=200 * 1024 * 1024,  # 200 MB
        alias="MAX_EXTRACTED_SIZE_BYTES",
    )
    IGNORED_DIRS: List[str] = Field(
        default=[
            "node_modules",
            ".git",
            "venv",
            ".venv",
            "env",
            "__pycache__",
            ".idea",
            ".vscode",
            "dist",
            "build",
            ".next",
            ".nuxt",
            ".tox",
            ".pytest_cache",
            "coverage",
            ".turbo",
            ".cache",
        ]
    )

    # Groq API configuration
    GROQ_API_KEY: str = Field(default="", alias="GROQ_API_KEY")
    GROQ_MODEL: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")

    # CORS configuration
    ALLOWED_ORIGINS: Union[List[str], str] = Field(
        default=[
            "http://localhost:3000",
            "http://localhost:5173",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
        ],
        alias="ALLOWED_ORIGINS",
    )

    model_config = SettingsConfigDict(
        env_file=str(ENV_PATH) if ENV_PATH.exists() else None,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Union[List[str], str]) -> List[str]:
        """Parse comma-separated origin strings into a list."""
        if isinstance(value, str):
            origins = [origin.strip() for origin in value.split(",") if origin.strip()]
            return origins or ["*"]
        return value

    def get_repo_workspace(self, repo_id: str) -> Path:
        """Return the isolated workspace folder path for a repository."""
        workspace = Path(self.WORKSPACE_DIR) / repo_id
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    @property
    def is_groq_configured(self) -> bool:
        """Check whether a non-empty Groq API key is configured."""
        return bool(self.GROQ_API_KEY and self.GROQ_API_KEY.strip() and not self.GROQ_API_KEY.startswith("your_"))

    @property
    def masked_groq_api_key(self) -> str:
        """Return a masked representation of the Groq API key for safe debugging."""
        if not self.GROQ_API_KEY:
            return "<NOT CONFIGURED>"
        key = self.GROQ_API_KEY.strip()
        if len(key) <= 8:
            return "***"
        return f"{key[:4]}...{key[-4:]}"

    def __repr__(self) -> str:
        """Mask sensitive keys in string representation."""
        return (
            f"Settings(PROJECT_NAME='{self.PROJECT_NAME}', "
            f"GROQ_MODEL='{self.GROQ_MODEL}', "
            f"GROQ_API_KEY='{self.masked_groq_api_key}', "
            f"ENVIRONMENT='{self.ENVIRONMENT}')"
        )


@lru_cache()
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()

