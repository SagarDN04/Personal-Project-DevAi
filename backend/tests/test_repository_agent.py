"""Tests for Antigravity-like repository awareness, agent tools, and AI chat integration."""

import io
import json
import os
import subprocess
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.agents.repository_tools import WorkspaceToolRegistry
from app.agents.workspace_agent import WorkspaceAgent
from app.core.config import Settings, get_settings
from app.main import app
from app.schemas.validation_schema import TestFramework
from app.services.llm_service import LLMService, get_llm_service
from app.services.repository_context_engine import (
    RepositoryAccessError,
    RepositoryContextEngine,
)
from app.services.sandbox_manager import SandboxResult, SandboxUnavailableError


def _create_student_management_zip() -> io.BytesIO:
    """Build a realistic React + TypeScript + FastAPI + SQLAlchemy + SQLite repo ZIP."""
    files = {
        "student-mgmt/README.md": "# Student Management System\nFull-stack app using React, TypeScript, FastAPI, SQLAlchemy, and SQLite.\n",
        "student-mgmt/backend/requirements.txt": "fastapi>=0.115.0\nsqlalchemy>=2.0.0\npydantic>=2.8.0\npytest>=8.0.0\npasslib[bcrypt]\npyjwt\n",
        "student-mgmt/backend/.env": "SECRET_KEY=super_secret_should_never_leak\nDATABASE_URL=sqlite:///./students.db\n",
        "student-mgmt/backend/app/__init__.py": "",
        "student-mgmt/backend/app/database.py": (
            "from sqlalchemy import create_engine\n"
            "from sqlalchemy.orm import declarative_base, sessionmaker\n"
            "SQLALCHEMY_DATABASE_URL = 'sqlite:///./students.db'\n"
            "engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={'check_same_thread': False})\n"
            "SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)\n"
            "Base = declarative_base()\n"
        ),
        "student-mgmt/backend/app/models.py": (
            "from sqlalchemy import Column, ForeignKey, Integer, String\n"
            "from sqlalchemy.orm import relationship\n"
            "from app.database import Base\n\n"
            "class Student(Base):\n"
            "    __tablename__ = 'students'\n"
            "    id = Column(Integer, primary_key=True, index=True)\n"
            "    full_name = Column(String, nullable=False)\n"
            "    email = Column(String, unique=True, nullable=False)\n"
            "    enrollments = relationship('Enrollment', back_populates='student')\n\n"
            "class Course(Base):\n"
            "    __tablename__ = 'courses'\n"
            "    id = Column(Integer, primary_key=True)\n"
            "    title = Column(String, nullable=False)\n\n"
            "class Enrollment(Base):\n"
            "    __tablename__ = 'enrollments'\n"
            "    id = Column(Integer, primary_key=True)\n"
            "    student_id = Column(Integer, ForeignKey('students.id'), nullable=False)\n"
            "    course_id = Column(Integer, ForeignKey('courses.id'), nullable=False)\n"
            "    student = relationship('Student', back_populates='enrollments')\n"
        ),
        "student-mgmt/backend/app/schemas.py": (
            "from pydantic import BaseModel\n\n"
            "class StudentCreate(BaseModel):\n"
            "    full_name: str\n"
            "    email: str\n\n"
            "class StudentOut(BaseModel):\n"
            "    id: int\n"
            "    full_name: str\n"
            "    email: str\n"
        ),
        "student-mgmt/backend/app/services/student_service.py": (
            "def list_all_students(db):\n"
            "    return []\n"
        ),
        "student-mgmt/backend/app/routes/auth.py": (
            "from fastapi import APIRouter, Depends\n"
            "router = APIRouter(prefix='/api/auth')\n\n"
            "def get_current_user():\n"
            "    return {'role': 'admin'}\n\n"
            "@router.post('/login')\n"
            "def login_user():\n"
            "    return {'access_token': 'jwt-token', 'token_type': 'bearer'}\n"
        ),
        "student-mgmt/backend/app/routes/students.py": (
            "from fastapi import APIRouter, Depends\n"
            "from app.routes.auth import get_current_user\n"
            "router = APIRouter(prefix='/api/students')\n\n"
            "@router.get('')\n"
            "def get_students(user=Depends(get_current_user)):\n"
            "    return []\n\n"
            "@router.post('')\n"
            "def create_student(user=Depends(get_current_user)):\n"
            "    return {'created': True}\n"
        ),
        "student-mgmt/backend/app/main.py": (
            "from fastapi import FastAPI\n"
            "from fastapi.middleware.cors import CORSMiddleware\n"
            "app = FastAPI(title='Student Management System')\n"
            "app.add_middleware(CORSMiddleware, allow_origins=['*'])\n"
        ),
        "student-mgmt/backend/tests/test_students.py": (
            "def test_student_placeholder():\n"
            "    assert 1 + 1 == 2\n"
        ),
        "student-mgmt/frontend/package.json": json.dumps(
            {
                "name": "student-mgmt-ui",
                "dependencies": {"react": "^18.3.1", "axios": "^1.7.7"},
                "devDependencies": {"vite": "^5.4.11", "typescript": "^5.6.3"},
            }
        ),
        "student-mgmt/frontend/tsconfig.json": '{"compilerOptions": {"strict": true}}',
        "student-mgmt/frontend/src/App.tsx": (
            "import { StudentList } from './components/StudentList'\n"
            "export function App() {\n"
            "  return <StudentList />\n"
            "}\n"
        ),
        "student-mgmt/frontend/src/components/StudentList.tsx": (
            "export const StudentList = () => {\n"
            "  return <div>Students</div>\n"
            "}\n"
        ),
        "student-mgmt/frontend/node_modules/fake-lib/index.js": "// excluded\n",
        "student-mgmt/backend/__pycache__/main.cpython-311.pyc": b"\x00\x01\x02",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            raw = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(path, raw)
    buf.seek(0)
    return buf


def _import_student_repo(tmp_path: Path, mock_llm_service: MagicMock) -> tuple[Settings, str]:
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm_service
    client = TestClient(app)
    resp = client.post(
        "/api/repository/upload",
        files={"file": ("student-mgmt.zip", _create_student_management_zip(), "application/zip")},
    )
    assert resp.status_code == 201, resp.text
    return test_settings, resp.json()["repository_id"]


def test_context_engine_inspects_student_management_system_and_excludes_secrets(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """RepositoryContextEngine discovers stack, endpoints, models, auth, tests and blocks secrets."""
    try:
        test_settings, repo_id = _import_student_repo(tmp_path, mock_llm_service)
        engine = RepositoryContextEngine(settings=test_settings)
        report = engine.inspect_project(repo_id)

        assert report["repository_id"] == repo_id
        assert report["repository_name"] == "student-mgmt"
        for tech in ["React", "TypeScript", "Vite", "FastAPI", "SQLAlchemy", "SQLite", "pytest"]:
            assert tech in report["technologies"], f"Missing tech: {tech}"

        endpoint_paths = {(ep["method"], ep["path"]) for ep in report["api_endpoints"]}
        assert ("POST", "/api/auth/login") in endpoint_paths
        assert ("GET", "/api/students") in endpoint_paths
        assert ("POST", "/api/students") in endpoint_paths

        model_names = {m["name"] for m in report["database_models"]}
        assert {"Student", "Course", "Enrollment"} <= model_names
        schema_names = {s["name"] for s in report["schemas"]}
        assert {"StudentCreate", "StudentOut"} <= schema_names
        comp_names = {c["name"] for c in report["frontend_components"]}
        assert {"App", "StudentList"} <= comp_names

        assert any("test_students.py" in t for t in report["test_files"])
        assert any("auth.py" in a["file"] for a in report["auth_findings"])
        assert any("allow_origins" in n["note"] for n in report["security_performance_notes"])

        # Exclusions & secrets
        assert not any("node_modules" in f for f in report["files"])
        assert not any("__pycache__" in f for f in report["files"])
        assert not any(f.endswith(".env") for f in report["files"])
        assert not any(f.endswith(".env") for f in report["accessed_files"])
        assert "backend/app/models.py" in report["accessed_files"]
    finally:
        app.dependency_overrides.clear()


def test_workspace_tools_security_read_only_and_confirmation_gates(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Tools enforce workspace confinement, secret blocking, read-only guards, and delete confirmation."""
    try:
        test_settings, repo_id = _import_student_repo(tmp_path, mock_llm_service)

        # 1. Read-only mode allows read/search/list/inspect and blocks create/edit/delete
        ro_tools = WorkspaceToolRegistry(repo_id, read_only=True, settings=test_settings)
        ro_names = {t["function"]["name"] for t in ro_tools.get_openai_tool_schemas()}
        assert {"list_files", "read_file", "search_files", "search_code", "inspect_project", "run_tests"} <= ro_names
        assert "create_file" not in ro_names
        assert "edit_file" not in ro_names
        assert "delete_file" not in ro_names

        read_res = ro_tools.execute_tool("read_file", {"path": "backend/app/models.py", "start_line": 1, "end_line": 10})
        assert read_res["ok"] is True
        assert "class Student(Base):" in read_res["result"]["content"]

        search_res = ro_tools.execute_tool("search_code", {"query": "ForeignKey"})
        assert search_res["ok"] is True
        assert any(m["path"] == "backend/app/models.py" for m in search_res["result"]["matches"])

        # Traversal & secret access blocked
        assert ro_tools.execute_tool("read_file", {"path": "../../etc/passwd"})["ok"] is False
        assert ro_tools.execute_tool("read_file", {"path": "backend/.env"})["ok"] is False

        # Write tools blocked in analysis mode
        assert ro_tools.execute_tool("create_file", {"path": "evil.py", "content": "x=1"})["ok"] is False
        assert ro_tools.execute_tool("edit_file", {"path": "README.md", "target": "Student", "replacement": "X"})["ok"] is False
        assert ro_tools.execute_tool("delete_file", {"path": "README.md", "confirm": True})["ok"] is False

        # 2. Writable mode enforces delete confirmation & safe edits
        rw_tools = WorkspaceToolRegistry(repo_id, read_only=False, settings=test_settings)
        created = rw_tools.execute_tool("create_file", {"path": "backend/app/notes.md", "content": "hello\n"})
        assert created["ok"] is True
        edited = rw_tools.execute_tool("edit_file", {"path": "backend/app/notes.md", "target": "hello", "replacement": "updated"})
        assert edited["ok"] is True

        # delete_file without confirm=True is rejected
        unconfirmed_del = rw_tools.execute_tool("delete_file", {"path": "backend/app/notes.md", "confirm": False})
        assert unconfirmed_del["ok"] is False
        confirmed_del = rw_tools.execute_tool("delete_file", {"path": "backend/app/notes.md", "confirm": True})
        assert confirmed_del["ok"] is True

        # 3. Terminal command tool blocks non-allowlisted / shell commands and runs allowlisted via SandboxManager
        blocked_cmd = rw_tools.execute_tool("run_terminal_command", {"command": "rm -rf / && whoami"})
        assert blocked_cmd["ok"] is False
        assert "blocked" in blocked_cmd["error"].lower()

        fake_sandbox = MagicMock()
        fake_sandbox.run.return_value = SandboxResult(
            exit_code=0,
            stdout="1 passed in 0.12s",
            stderr="",
            duration_seconds=0.12,
            timed_out=False,
        )
        sb_tools = WorkspaceToolRegistry(
            repo_id, read_only=False, settings=test_settings, sandbox_manager=fake_sandbox
        )
        test_run = sb_tools.execute_tool("run_tests", {})
        assert test_run["ok"] is True
        assert "1 passed" in test_run["result"]["stdout"]
        fake_sandbox.run.assert_called_once()

        cmd_run = sb_tools.execute_tool("run_terminal_command", {"command": "pytest"})
        assert cmd_run["ok"] is True

        # Docker offline -> fail closed without host fallback
        offline_sandbox = MagicMock()
        offline_sandbox.run.side_effect = SandboxUnavailableError("Docker offline")
        off_tools = WorkspaceToolRegistry(
            repo_id, read_only=True, settings=test_settings, sandbox_manager=offline_sandbox
        )
        off_res = off_tools.execute_tool("run_tests", {})
        assert off_res["ok"] is False
        assert "docker offline" in off_res["error"].lower()
    finally:
        app.dependency_overrides.clear()


def test_workspace_tools_block_symlink_and_ntfs_junction_reads(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Reading a symlink or NTFS junction inside a workspace is blocked."""
    try:
        test_settings, repo_id = _import_student_repo(tmp_path, mock_llm_service)
        outside = tmp_path / "outside_dir"
        outside.mkdir()
        secret = outside / "host_secret.txt"
        secret.write_text("TOP_SECRET", encoding="utf-8")

        project_root = tmp_path / repo_id / "student-mgmt"
        link_dir = project_root / "escaped_link"
        created = False
        if os.name == "nt":
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_dir), str(outside)],
                capture_output=True,
                text=True,
            )
            created = res.returncode == 0
        else:
            os.symlink(outside, link_dir, target_is_directory=True)
            created = True

        if created:
            tools = WorkspaceToolRegistry(repo_id, read_only=True, settings=test_settings)
            res = tools.execute_tool("read_file", {"path": "escaped_link/host_secret.txt"})
            assert res["ok"] is False
    finally:
        app.dependency_overrides.clear()


def test_workspace_agent_analyzes_student_repo_with_tool_loop_and_zero_mutations(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Autonomous analysis inspects files via LLM tool calls and never modifies project files."""
    try:
        test_settings, repo_id = _import_student_repo(tmp_path, mock_llm_service)
        models_file = tmp_path / repo_id / "student-mgmt" / "backend" / "app" / "models.py"
        before_text = models_file.read_text(encoding="utf-8")

        # Mock Groq multi-turn tool-calling sequence
        llm = MagicMock(spec=LLMService)
        llm._settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="gsk_mock_valid_key")
        llm.generate_chat_completion.side_effect = [
            SimpleNamespace(
                content="",
                tool_calls=[
                    SimpleNamespace(
                        id="call_1",
                        function=SimpleNamespace(
                            name="read_file",
                            arguments=json.dumps({"path": "backend/app/routes/students.py"}),
                        ),
                    ),
                    SimpleNamespace(
                        id="call_2",
                        function=SimpleNamespace(
                            name="read_file",
                            arguments=json.dumps({"path": "frontend/src/App.tsx"}),
                        ),
                    ),
                ],
            ),
            SimpleNamespace(
                content=(
                    "### Student Management System Analysis\n"
                    "- Backend: FastAPI (`GET /api/students`, `POST /api/students`, `POST /api/auth/login`), "
                    "SQLAlchemy models (`Student`, `Course`, `Enrollment`) with SQLite.\n"
                    "- Frontend: React + TypeScript (`App`, `StudentList`).\n"
                    "- Security: Wildcard CORS in `backend/app/main.py`.\n"
                    "- Roadmap: Restrict CORS and expand `backend/tests/test_students.py`."
                ),
                tool_calls=[],
            ),
        ]

        agent = WorkspaceAgent(settings=test_settings, llm_service=llm)
        result = agent.run(
            repository_id=repo_id,
            prompt="Analyze the complete Student Management System repository built using React, TypeScript, FastAPI, SQLAlchemy, and SQLite.",
        )

        assert result.mode_used == "analyze"
        assert result.modified_files == []
        assert "backend/app/routes/students.py" in result.accessed_files
        assert "frontend/src/App.tsx" in result.accessed_files
        assert "StudentList" in result.response
        assert "provide a directory listing" not in result.response.lower()
        assert models_file.read_text(encoding="utf-8") == before_text
    finally:
        app.dependency_overrides.clear()


def test_workspace_agent_offline_fallback_still_analyzes_real_files(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Even when Groq is unconfigured, WorkspaceAgent inspects real files and produces a grounded report."""
    try:
        test_settings, repo_id = _import_student_repo(tmp_path, mock_llm_service)
        offline_llm = LLMService(settings=Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY=""))
        agent = WorkspaceAgent(settings=test_settings, llm_service=offline_llm)

        result = agent.run(
            repository_id=repo_id,
            prompt="Analyze the complete Student Management System repository.",
        )

        assert result.mode_used == "analyze"
        assert result.modified_files == []
        assert "Student" in result.response
        assert "/api/students" in result.response
        assert "StudentList" in result.response
        assert "test_students.py" in result.response
        assert len(result.accessed_files) > 0
    finally:
        app.dependency_overrides.clear()


def test_workspace_agent_coding_mode_edits_file_and_runs_tests(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """Autonomous coding mode edits files safely, runs tests in sandbox, and reports changes."""
    try:
        test_settings, repo_id = _import_student_repo(tmp_path, mock_llm_service)
        service_file = tmp_path / repo_id / "student-mgmt" / "backend" / "app" / "services" / "student_service.py"

        llm = MagicMock(spec=LLMService)
        llm._settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="gsk_mock_valid_key")
        llm.generate_chat_completion.side_effect = [
            SimpleNamespace(
                content="",
                tool_calls=[
                    SimpleNamespace(
                        id="call_edit",
                        function=SimpleNamespace(
                            name="edit_file",
                            arguments=json.dumps(
                                {
                                    "path": "backend/app/services/student_service.py",
                                    "target": "def list_all_students(db):\n    return []",
                                    "replacement": "def list_all_students(db):\n    return []\n\ndef count_students(db):\n    return 0",
                                }
                            ),
                        ),
                    ),
                    SimpleNamespace(
                        id="call_test",
                        function=SimpleNamespace(name="run_tests", arguments="{}"),
                    ),
                ],
            ),
            SimpleNamespace(
                content="Added `count_students` to `backend/app/services/student_service.py` and executed tests.",
                tool_calls=[],
            ),
        ]

        with patch("app.agents.repository_tools.SandboxManager") as mock_sb_cls:
            mock_sb_cls.return_value.run.return_value = SandboxResult(
                exit_code=0,
                stdout="1 passed",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            )
            agent = WorkspaceAgent(settings=test_settings, llm_service=llm)
            result = agent.run(
                repository_id=repo_id,
                prompt="Implement count_students in backend/app/services/student_service.py and run tests.",
            )

        assert result.mode_used == "code"
        assert "backend/app/services/student_service.py" in result.modified_files
        assert "def count_students(db):" in service_file.read_text(encoding="utf-8")
        assert any(t["tool"] == "run_tests" and t["ok"] is True for t in result.tools_used)
    finally:
        app.dependency_overrides.clear()


def test_ai_chat_route_with_repository_id_returns_grounded_analysis(
    tmp_path: Path, mock_llm_service: MagicMock
):
    """POST /api/ai/chat with repository_id runs repository-aware inspection and validates IDs."""
    try:
        test_settings, repo_id = _import_student_repo(tmp_path, mock_llm_service)
        app.dependency_overrides[get_settings] = lambda: test_settings
        app.dependency_overrides[get_llm_service] = lambda: LLMService(settings=test_settings)
        client = TestClient(app)

        resp = client.post(
            "/api/ai/chat",
            json={
                "prompt": "Analyze the complete Student Management System repository.",
                "repository_id": repo_id,
                "active_file": "backend/app/models.py",
                "mode": "analyze",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["repository_id"] == repo_id
        assert data["mode_used"] == "analyze"
        assert data["modified_files"] == []
        assert "backend/app/models.py" in data["accessed_files"]
        assert "Student" in data["response"]

        bad_id_resp = client.post(
            "/api/ai/chat",
            json={"prompt": "Analyze repo", "repository_id": "not-a-uuid"},
        )
        assert bad_id_resp.status_code == 400

        missing_resp = client.post(
            "/api/ai/chat",
            json={"prompt": "Analyze repo", "repository_id": str(uuid.uuid4())},
        )
        assert missing_resp.status_code == 404
    finally:
        app.dependency_overrides.clear()
