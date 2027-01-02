"""Application configuration and settings management for DevPilot AI.

Loads environment variables safely using python-dotenv and Pydantic Settings.
Ensures API keys are never hardcoded and sensitive credentials remain secure.
"""

import hashlib
import tempfile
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
    MAX_FOLDER_IMPORT_FILES: int = Field(
        default=5000,
        ge=1,
        alias="MAX_FOLDER_IMPORT_FILES",
    )
    MAX_FOLDER_IMPORT_BYTES: int = Field(
        default=50 * 1024 * 1024,  # 50 MB
        ge=1,
        alias="MAX_FOLDER_IMPORT_BYTES",
    )
    BULK_DELETE_BATCH_SIZE: int = Field(
        default=50,
        ge=1,
        le=500,
        alias="BULK_DELETE_BATCH_SIZE",
    )
    BULK_DELETE_MAX_WORKERS: int = Field(
        default=4,
        ge=1,
        le=16,
        alias="BULK_DELETE_MAX_WORKERS",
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

    # Database & Multi-User Authentication Configuration
    DATABASE_URL: str = Field(default="", alias="DATABASE_URL")
    AUTH_SECRET_KEY: str = Field(default="", alias="AUTH_SECRET_KEY")
    AUTH_TOKEN_EXPIRE_MINUTES: int = Field(default=1440, ge=5, alias="AUTH_TOKEN_EXPIRE_MINUTES")
    REQUIRE_AUTH: bool = Field(default=False, alias="REQUIRE_AUTH")
    ALLOW_ANONYMOUS_LOCAL_ACCESS: bool = Field(default=True, alias="ALLOW_ANONYMOUS_LOCAL_ACCESS")

    # Concurrency & Execution Limits
    EXECUTION_MAX_WORKERS: int = Field(default=4, ge=1, le=16, alias="EXECUTION_MAX_WORKERS")
    EXECUTION_LOCK_TIMEOUT_SECONDS: float = Field(default=30.0, ge=0.0, le=300.0, alias="EXECUTION_LOCK_TIMEOUT_SECONDS")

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
    def state_dir(self) -> Path:
        """Directory for DB & auth state kept outside WORKSPACE_DIR to avoid polluting user workspaces."""
        default_ws = (BACKEND_DIR.parent / "workspace").resolve()
        current_ws = Path(self.WORKSPACE_DIR).resolve()
        if current_ws == default_ws:
            target = BACKEND_DIR / "data"
        else:
            ws_hash = hashlib.sha256(str(current_ws).encode("utf-8")).hexdigest()[:16]
            target = Path(tempfile.gettempdir()) / "devpilot_state" / ws_hash
        target.mkdir(parents=True, exist_ok=True)
        return target

    @property
    def resolved_database_url(self) -> str:
        """Return configured DATABASE_URL or state-dir SQLite database URL (never inside WORKSPACE_DIR)."""
        raw = (self.DATABASE_URL or "").strip()
        if raw:
            return raw
        db_file = (self.state_dir / "devpilot.db").as_posix()
        return f"sqlite:///{db_file}"

    @property
    def anonymous_local_enabled(self) -> bool:
        """Determine whether unauthenticated requests may access only local anonymous workspaces."""
        if self.REQUIRE_AUTH or self.ENVIRONMENT.strip().lower() == "production":
            return False
        return bool(self.ALLOW_ANONYMOUS_LOCAL_ACCESS)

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

