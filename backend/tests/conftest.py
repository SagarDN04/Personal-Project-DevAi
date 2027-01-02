"""Pytest configuration and shared fixtures for DevPilot AI backend tests."""

import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

# Ensure backend directory is in sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Isolate WORKSPACE_DIR for the entire test session so pytest never pollutes
# the user's real DevPilot-AI/workspace directory with test/demo repositories.
_ORIGINAL_WORKSPACE_DIR_ENV = os.environ.get("WORKSPACE_DIR")
_TEST_WORKSPACE_ROOT = Path(tempfile.mkdtemp(prefix="devpilot_pytest_ws_"))
os.environ["WORKSPACE_DIR"] = str(_TEST_WORKSPACE_ROOT)

from app.core.config import Settings, get_settings

get_settings.cache_clear()

from app.main import app
from app.services.llm_service import LLMService, get_llm_service


def _reset_backend_singletons() -> None:
    """Clear cached service/agent singletons so settings overrides take effect cleanly."""
    import app.agents.code_executor_agent as ce_mod
    import app.agents.code_generation_agent as cg_mod
    import app.agents.supervisor_agent as sup_mod
    import app.agents.test_runner_agent as tr_mod
    import app.services.code_indexer as ci_mod
    import app.services.llm_service as llm_mod
    import app.services.repository_context_engine as rce_mod
    import app.services.repository_service as repo_mod
    import app.services.workspace_manager as wm_mod
    from app.core.database import reset_database_cache

    reset_database_cache()
    repo_mod._repository_service_instance = None
    wm_mod._workspace_manager_instance = None
    rce_mod._context_engine_instance = None
    ci_mod._code_indexer_instance = None
    sup_mod._supervisor_agent_instance = None
    cg_mod._code_gen_agent_instance = None
    ce_mod._executor_agent_instance = None
    tr_mod._runner_instance = None
    llm_mod._service_instance = None


@pytest.fixture(scope="session", autouse=True)
def _isolate_test_workspace_session():
    """Keep all pytest workspace writes isolated in a disposable temp folder."""
    os.environ["WORKSPACE_DIR"] = str(_TEST_WORKSPACE_ROOT)
    get_settings.cache_clear()
    _reset_backend_singletons()
    yield _TEST_WORKSPACE_ROOT
    _reset_backend_singletons()
    get_settings.cache_clear()
    if _ORIGINAL_WORKSPACE_DIR_ENV is None:
        os.environ.pop("WORKSPACE_DIR", None)
    else:
        os.environ["WORKSPACE_DIR"] = _ORIGINAL_WORKSPACE_DIR_ENV
    shutil.rmtree(_TEST_WORKSPACE_ROOT, ignore_errors=True)


@pytest.fixture
def client() -> TestClient:
    """Fixture providing a FastAPI TestClient."""
    return TestClient(app)


@pytest.fixture
def mock_settings() -> Settings:
    """Fixture providing test settings with mock credentials."""
    return Settings(
        GROQ_API_KEY="gsk_mock_test_key_1234567890abcdef",
        GROQ_MODEL="openai/gpt-oss-120b",
        ENVIRONMENT="testing",
    )


@pytest.fixture
def mock_llm_service() -> MagicMock:
    """Fixture providing a mocked LLMService."""
    mock = MagicMock(spec=LLMService)
    mock.generate_response.return_value = (
        "DevPilot AI is an AI-powered autonomous software engineering platform."
    )
    return mock
