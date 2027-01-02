"""Section 5 regression suite for Student Management System local folder & ZIP ingestion,
diagnostics, hidden configs, unusual filenames, malicious paths, and partial failures.

Uses temporary fixtures only; never reads or modifies real user workspaces.
"""

import io
import json
import uuid
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.agents.code_executor_agent import CodeExecutorAgent
from app.agents.code_generation_agent import CodeGenerationAgent
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.test_runner_agent import TestRunnerAgent
from app.core.config import Settings, get_settings
from app.core.database import get_db_session, reset_database_cache
from app.main import app
from app.models.entities import RepositoryRecord
from app.schemas.execution_schema import ExecutionRequest, ExecutionStatus
from app.schemas.planning_schema import (
    ExecutionPlanResponse,
    PlannedTask,
    RequestClassification,
    RiskAssessment,
)
from app.services.code_indexer import CodeIndexer
from app.services.llm_service import LLMService, get_llm_service
from app.services.repository_service import RepositoryService
from app.services.workspace_registry import get_workspace_entry


def _isolated_settings(tmp_path: Path, **extra) -> Settings:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_file = (tmp_path / "devpilot.db").as_posix()
    reset_database_cache()
    return Settings(WORKSPACE_DIR=ws_dir, DATABASE_URL=f"sqlite:///{db_file}", **extra)


def _create_sms_fixture(root: Path) -> dict[str, bytes]:
    """Create a realistic Student Management System fixture on disk and return source byte map."""
    sms_files: dict[str, bytes] = {
        "README.md": b"# Student Management System\nFull-stack React + FastAPI + SQLAlchemy + SQLite app.\n",
        ".gitignore": b"node_modules/\n.venv/\n.env\n*.db\n",
        ".env.example": b"DATABASE_URL=sqlite:///./students.db\n",
        ".github/workflows/ci.yml": b"name: SMS CI\non: [push]\n",
        ".eslintrc.json": b'{"root": true}\n',
        "frontend/package.json": json.dumps(
            {
                "name": "sms-frontend",
                "dependencies": {"react": "^18.2.0"},
                "devDependencies": {"typescript": "^5.4.0", "vitest": "^1.5.0"},
                "scripts": {"test": "vitest run"},
            }
        ).encode("utf-8"),
        "frontend/src/App.tsx": b"import { StudentsPage } from './pages/StudentsPage';\nexport function App() { return <StudentsPage />; }\n",
        "frontend/src/pages/StudentsPage.tsx": b"export function StudentsPage() { return <h1>Students</h1>; }\n",
        "frontend/src/pages/[id].tsx": b"export function StudentDetail() { return <div>Student Detail</div>; }\n",
        "backend/requirements.txt": b"fastapi>=0.110.0\nsqlalchemy>=2.0.0\npytest>=8.0.0\n",
        "backend/app/__init__.py": b"",
        "backend/app/core/database.py": b"from sqlalchemy import create_engine\nengine = create_engine('sqlite:///./students.db')\n",
        "backend/app/models/student.py": b"from sqlalchemy import Column, Integer, String\nclass Student:\n    __tablename__ = 'students'\n    id = Column(Integer, primary_key=True)\n    name = Column(String)\n",
        "backend/app/main.py": b"from fastapi import FastAPI\napp = FastAPI()\n@app.get('/api/students')\ndef list_students():\n    return []\n",
        "backend/tests/test_students.py": b"def test_students_smoke():\n    assert True\n",
        "docs/Student Profile (v2).md": b"# Student Profile Specification\n",
        # Ignored / secret entries to verify selective exclusion:
        "frontend/node_modules/pkg/index.js": b"module.exports = 1;\n",
        "backend/.venv/lib/site.py": b"# venv\n",
        ".env": b"SECRET_KEY=real-secret\n",
    }
    for rel, raw in sms_files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    return sms_files


def _post_folder(client: TestClient, folder_name: str, entries: list[tuple[str, bytes]], skipped_ignored: int = 0):
    data: dict[str, object] = {"folder_name": folder_name}
    if skipped_ignored > 0:
        data["skipped_ignored_count"] = str(skipped_ignored)
    if entries:
        data["relative_paths"] = [rel for rel, _ in entries]
        files = [("files", (Path(rel).name, raw, "application/octet-stream")) for rel, raw in entries]
        return client.post("/api/repository/import-folder", data=data, files=files)
    return client.post("/api/repository/import-folder", data=data)


def test_student_management_system_folder_import_preserves_files_diagnostics_and_origin(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = _isolated_settings(tmp_path, GROQ_API_KEY="")
    mock_llm.generate_response.return_value = "SMS architecture summary."
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm

    source_sms = tmp_path / "local_source" / "Student Management System"
    sms_snapshot = _create_sms_fixture(source_sms)

    client = TestClient(app)
    try:
        entries = [(rel, raw) for rel, raw in sms_snapshot.items()]
        resp = _post_folder(client, "Student Management System", entries)
        assert resp.status_code == 201, resp.text
        body = resp.json()

        repo_id = body["repository_id"]
        assert body["imported_file_count"] == 16  # 19 total minus 3 excluded (node_modules, .venv, .env)
        assert body["excluded_file_count"] == 3
        assert body["failed_file_count"] == 0
        assert body["file_count"] == 16
        assert body["indexed_file_count"] == 16
        assert body["workspace_init_status"] == "INITIALIZED"
        assert body["import_status"] == "COMPLETED"

        # Verify workspace disk contents & registry & DB match
        ws_project = Path(settings.WORKSPACE_DIR) / repo_id / "Student Management System"
        assert (ws_project / "frontend" / "src" / "pages" / "[id].tsx").is_file()
        assert (ws_project / "backend" / "app" / "models" / "student.py").is_file()
        assert (ws_project / "backend" / "app" / "__init__.py").is_file()
        assert (ws_project / ".github" / "workflows" / "ci.yml").is_file()
        assert (ws_project / ".env.example").is_file()
        assert (ws_project / "docs" / "Student Profile (v2).md").is_file()
        assert not (ws_project / "frontend" / "node_modules").exists()
        assert not (ws_project / "backend" / ".venv").exists()
        assert not (ws_project / ".env").exists()

        reg_entry = get_workspace_entry(settings, repo_id)
        assert reg_entry is not None
        assert reg_entry["workspace_rel_path"] == f"{repo_id}/Student Management System"

        with get_db_session(settings) as session:
            rec = session.get(RepositoryRecord, repo_id)
            assert rec is not None
            assert rec.file_count == 16
            assert rec.workspace_rel_path == f"{repo_id}/Student Management System"

        # Verify index endpoint reflects all 16 files
        idx_resp = client.get(f"/api/repository/{repo_id}/index")
        assert idx_resp.status_code == 200
        assert idx_resp.json()["total_files_indexed"] == 16

        # Execute read-only analysis workflow safely
        plan = ExecutionPlanResponse(
            plan_id=str(uuid.uuid4()),
            repository_id=repo_id,
            user_request="Analyze Student Management System architecture",
            classification=RequestClassification(request_type="ANALYSIS", summary="SMS analysis"),
            repository_analysis={"existing_architecture": "React + FastAPI + SQLAlchemy"},
            tasks=[
                PlannedTask(
                    task_id="TASK-01",
                    title="Inspect SMS Backend & Frontend",
                    description="Inspect FastAPI routes, SQLAlchemy models, and React pages.",
                    assigned_agent="Code Analyst",
                    target_files=["backend/app/main.py", "backend/app/models/student.py", "frontend/src/App.tsx"],
                    expected_outcome="Verified SMS architecture.",
                )
            ],
            risk_assessment=RiskAssessment(overall_risk_level="LOW"),
            approval_status="APPROVED",
            created_at="2026-01-01T00:00:00+00:00",
        )
        sup = SupervisorAgent(settings=settings, llm_service=mock_llm)
        sup._save_plan(repo_id, plan)
        exe = client.post(
            f"/api/execution/{repo_id}/plan/{plan.plan_id}/execute",
            json={"confirm_execution": True},
        )
        assert exe.status_code == 202, exe.text
        exe_data = exe.json()
        assert exe_data["status"] == "COMPLETED"
        assert exe_data["files_discovered"] == 16
        assert exe_data["files_inspected"] >= 3
        assert exe_data["files_created"] == []

        # Original local source folder remains byte-identical
        for rel, orig_bytes in sms_snapshot.items():
            assert (source_sms / rel).read_bytes() == orig_bytes
    finally:
        app.dependency_overrides.clear()


def test_student_management_system_zip_import_and_index(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = settings
    mock_llm.generate_response.return_value = "Zip SMS summary"
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm

    source_sms = tmp_path / "zip_src" / "sms"
    sms_snapshot = _create_sms_fixture(source_sms)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, raw in sms_snapshot.items():
            zf.writestr(f"StudentMgmt/{rel}", raw)

    client = TestClient(app)
    try:
        up = client.post(
            "/api/repository/upload",
            files={"file": ("StudentMgmt.zip", buf.getvalue(), "application/zip")},
        )
        assert up.status_code == 201, up.text
        data = up.json()
        assert data["imported_file_count"] >= 16
        assert data["indexed_file_count"] >= 16
        assert data["workspace_init_status"] == "INITIALIZED"
    finally:
        app.dependency_overrides.clear()


def test_empty_folder_vs_ignored_only_folder_and_malicious_paths(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = settings
    mock_llm.generate_response.return_value = "Summary"
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm

    client = TestClient(app)
    try:
        # 1. Genuinely empty greenfield folder succeeds with clear EMPTY_WORKSPACE status
        empty_resp = _post_folder(client, "empty-starter", [])
        assert empty_resp.status_code == 201
        assert empty_resp.json()["workspace_init_status"] == "INITIALIZED_EMPTY"
        assert empty_resp.json()["import_status"] == "EMPTY_WORKSPACE_INITIALIZED"
        assert empty_resp.json()["imported_file_count"] == 0

        # 2. Folder containing ONLY excluded files must NOT silently report success
        ignored_only = _post_folder(
            client,
            "only-ignored",
            [("node_modules/pkg/index.js", b"1"), (".env", b"KEY=1")],
        )
        assert ignored_only.status_code == 400
        assert "0 eligible files" in ignored_only.json()["detail"]

        # 3. Client skipped all ignored files -> rejected with HTTP 400
        client_skipped = _post_folder(client, "client-ignored", [], skipped_ignored=12)
        assert client_skipped.status_code == 400

        # 4. Malicious traversal paths rejected cleanly
        for bad_path in ("../escape.py", "/etc/passwd", "C:\\Windows\\win.ini", "src\\..\\secret.py"):
            bad = _post_folder(client, "bad-folder", [(bad_path, b"evil")])
            assert bad.status_code == 400
            assert "security violation" in bad.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_partial_import_failure_diagnostics(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    svc = RepositoryService(settings=settings, llm_service=MagicMock(spec=LLMService))

    real_safe_write = __import__("app.services.repository_service", fromlist=["safe_write_bytes"]).safe_write_bytes

    def _flaky_write(root, rel_path, content, **kwargs):
        if rel_path == "broken.py":
            raise OSError("Simulated write error")
        return real_safe_write(root, rel_path, content, **kwargs)

    with patch("app.services.repository_service.safe_write_bytes", side_effect=_flaky_write):
        result = svc.process_folder_import(
            folder_name="partial-app",
            file_entries=[
                ("ok.py", b"X = 1\n"),
                ("broken.py", b"Y = 2\n"),
            ],
        )

    assert result["imported_file_count"] == 1
    assert result["failed_file_count"] == 1
    assert result["import_status"] == "PARTIAL_COMPLETED"
    assert "broken.py" in (result["failure_reason"] or "")


def test_large_field_count_folder_import_over_1200_files(tmp_path: Path):
    settings = _isolated_settings(
        tmp_path,
        MAX_FOLDER_IMPORT_FILES=2000,
        MAX_FOLDER_IMPORT_BYTES=20 * 1024 * 1024,
    )
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = settings
    mock_llm.generate_response.return_value = "Large import summary"
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm

    entries = [(f"pkg/mod_{i}.py", f"VAL = {i}\n".encode("utf-8")) for i in range(1100)]
    client = TestClient(app)
    try:
        resp = _post_folder(client, "large-sms", entries)
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["imported_file_count"] == 1100
        assert data["indexed_file_count"] == 1100
    finally:
        app.dependency_overrides.clear()
