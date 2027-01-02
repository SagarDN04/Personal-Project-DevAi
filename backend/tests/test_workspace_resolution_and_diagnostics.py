"""Section 6 regression suite for canonical workspace resolution, registry sync,
stale-entry recovery, hidden config discovery, excluded-only detection,
pre-execution diagnostics, and multi-user isolation.

Uses temporary test fixtures; never modifies or deletes user workspaces.
"""

import io
import json
import shutil
import uuid
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.agents.code_executor_agent import CodeExecutorAgent, ExecutionError
from app.agents.code_generation_agent import CodeGenerationAgent
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.test_runner_agent import TestRunnerAgent
from app.core.config import Settings, get_settings
from app.core.database import get_db_session, reset_database_cache
from app.core.security import ActorContext, create_access_token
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
from app.services.repository_context_engine import RepositoryContextEngine
from app.services.repository_service import RepositoryService
from app.services.workspace_registry import (
    get_workspace_entry,
    register_workspace_entry,
    resolve_canonical_workspace,
)


def _zip_from_dict(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            zf.writestr(rel, content)
    return buf.getvalue()


def _isolated_settings(tmp_path: Path, **extra) -> Settings:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_file = (tmp_path / "devpilot.db").as_posix()
    reset_database_cache()
    return Settings(WORKSPACE_DIR=ws_dir, DATABASE_URL=f"sqlite:///{db_file}", **extra)


def _create_approved_analysis_plan(
    settings: Settings,
    repo_id: str,
    target_files: list[str],
    title: str = "Inspect Repository Structure",
) -> ExecutionPlanResponse:
    mock_llm = MagicMock(spec=LLMService)
    supervisor = SupervisorAgent(settings=settings, llm_service=mock_llm)
    indexer = CodeIndexer(settings=settings)
    idx = indexer.index_repository(repo_id)

    plan = ExecutionPlanResponse(
        plan_id=str(uuid.uuid4()),
        repository_id=repo_id,
        user_request="Analyze repository architecture and configuration",
        classification=RequestClassification(
            request_type="ANALYSIS",
            summary="Repository analysis",
            confidence=0.95,
        ),
        repository_analysis={
            "existing_architecture": "Indexed repository",
            "total_files": idx.total_files_indexed,
            "indexed_languages": idx.indexed_languages,
            "file_paths": [f.file_path for f in idx.files],
        },
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title=title,
                description="Inspect discovered files cleanly.",
                assigned_agent="Code Analyst",
                target_files=target_files,
                expected_outcome="Grounded analysis summary.",
            )
        ],
        execution_order=[["TASK-01"]],
        risk_assessment=RiskAssessment(overall_risk_level="LOW"),
        approval_status="APPROVED",
        created_at="2026-01-01T00:00:00+00:00",
        approved_at="2026-01-01T00:01:00+00:00",
    )
    supervisor._save_plan(repo_id, plan)
    return plan


def _build_executor(settings: Settings) -> CodeExecutorAgent:
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = Settings(WORKSPACE_DIR=settings.WORKSPACE_DIR, GROQ_API_KEY="")
    return CodeExecutorAgent(
        settings=settings,
        supervisor=SupervisorAgent(settings=settings, llm_service=mock_llm),
        code_gen_agent=CodeGenerationAgent(llm_service=mock_llm),
        test_runner=TestRunnerAgent(settings=settings, llm_service=mock_llm),
    )


# ---------------------------------------------------------------------------
# 1. Existing populated repository (without prior registry entry)
# ---------------------------------------------------------------------------


def test_existing_populated_repo_backfills_registry_and_executes(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = Path(settings.WORKSPACE_DIR) / repo_id / "legacy-app"
    (repo_dir / "src").mkdir(parents=True)
    (repo_dir / "src" / "main.py").write_text("print('legacy')\n", encoding="utf-8")
    (repo_dir / "README.md").write_text("# Legacy App\n", encoding="utf-8")

    # Simulate pre-existing DB record without workspaces_registry.json entry
    svc = RepositoryService(settings=settings, llm_service=MagicMock(spec=LLMService))
    svc._upsert_repository_record(
        repo_id=repo_id,
        workspace_dir=Path(settings.WORKSPACE_DIR) / repo_id,
        project_root=repo_dir,
        scan_data={"repository_name": "legacy-app", "file_count": 2, "languages": ["Python"], "frameworks": [], "summary": "Legacy"},
        owner_user_id=None,
        organization_id=None,
        project_type="imported",
        source_type="upload",
    )
    assert get_workspace_entry(settings, repo_id) is None

    plan = _create_approved_analysis_plan(settings, repo_id, ["src/main.py"])
    res = _build_executor(settings).execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    assert res.status == ExecutionStatus.COMPLETED
    assert res.files_discovered >= 2
    assert res.files_inspected >= 1
    assert res.source_repository_ref == f"workspace/{repo_id}/legacy-app"
    entry = get_workspace_entry(settings, repo_id)
    assert entry is not None
    assert entry["workspace_rel_path"] == f"{repo_id}/legacy-app"


# ---------------------------------------------------------------------------
# 2. Newly imported local folder & 3. ZIP-imported repository
# ---------------------------------------------------------------------------


def test_local_folder_and_zip_imports_register_reconcile_and_execute(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = _isolated_settings(tmp_path, GROQ_API_KEY="")
    mock_llm.generate_response.return_value = "Summary"

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm
    client = TestClient(app)

    try:
        # Local folder import
        imp = client.post(
            "/api/repository/import-folder",
            data={"folder_name": "folder-svc", "relative_paths": ["app/api.py", "README.md"]},
            files=[
                ("files", ("api.py", b"def ping():\n    return 'pong'\n", "text/x-python")),
                ("files", ("README.md", b"# Folder Service\n", "text/markdown")),
            ],
        )
        assert imp.status_code == 201
        folder_id = imp.json()["repository_id"]
        entry = get_workspace_entry(settings, folder_id)
        assert entry is not None
        assert entry["source_type"] == "folder_import"
        assert entry["workspace_rel_path"] == f"{folder_id}/folder-svc"

        plan = _create_approved_analysis_plan(settings, folder_id, ["app/api.py"])
        exe = client.post(
            f"/api/execution/{folder_id}/plan/{plan.plan_id}/execute",
            json={"confirm_execution": True},
        )
        assert exe.status_code == 202
        body = exe.json()
        assert body["files_discovered"] >= 2
        assert body["files_inspected"] >= 1
        assert body["source_repository_ref"] == f"workspace/{folder_id}/folder-svc"

        # ZIP import + delete cleanup
        zip_bytes = _zip_from_dict(
            {"zip-app/index.ts": "export const v = 1;\n", "zip-app/README.md": "# Zip App\n"}
        )
        up = client.post(
            "/api/repository/upload",
            files={"file": ("zip-app.zip", zip_bytes, "application/zip")},
        )
        assert up.status_code == 201
        zip_id = up.json()["repository_id"]
        zip_entry = get_workspace_entry(settings, zip_id)
        assert zip_entry is not None
        assert zip_entry["source_type"] == "zip_upload"

        zip_plan = _create_approved_analysis_plan(settings, zip_id, ["index.ts"])
        zip_exe = client.post(
            f"/api/execution/{zip_id}/plan/{zip_plan.plan_id}/execute",
            json={"confirm_execution": True},
        )
        assert zip_exe.status_code == 202
        assert zip_exe.json()["files_discovered"] >= 2
        assert zip_exe.json()["files_inspected"] >= 1

        del_resp = client.delete(f"/api/repository/{zip_id}")
        assert del_resp.status_code == 200
        assert get_workspace_entry(settings, zip_id) is None
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Repository with nested folders
# ---------------------------------------------------------------------------


def test_nested_folders_discovered_and_inspected(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    repo_id = str(uuid.uuid4())
    root = Path(settings.WORKSPACE_DIR) / repo_id / "nested-app"
    (root / "src" / "modules" / "auth").mkdir(parents=True)
    (root / "src" / "modules" / "auth" / "service.py").write_text("def login():\n    return True\n", encoding="utf-8")
    (root / "src" / "modules" / "billing" / "core").mkdir(parents=True)
    (root / "src" / "modules" / "billing" / "core" / "charge.py").write_text("def charge():\n    return 100\n", encoding="utf-8")

    plan = _create_approved_analysis_plan(settings, repo_id, ["src/modules/auth/service.py"])
    res = _build_executor(settings).execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    assert res.status == ExecutionStatus.COMPLETED
    assert res.files_discovered >= 2
    assert res.files_inspected >= 1
    assert "src/modules/auth/service.py" in res.task_results[0].accessed_files


# ---------------------------------------------------------------------------
# 5. Repository with hidden configuration files
# ---------------------------------------------------------------------------


def test_repository_with_only_hidden_configuration_files_is_discovered_and_analyzed(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    repo_id = str(uuid.uuid4())
    root = Path(settings.WORKSPACE_DIR) / repo_id / "config-repo"
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".github" / "workflows" / "ci.yml").write_text("name: CI\non: [push]\n", encoding="utf-8")
    (root / ".gitignore").write_text("node_modules/\n.env\n", encoding="utf-8")
    (root / ".env.example").write_text("PORT=8000\n", encoding="utf-8")
    (root / ".eslintrc.json").write_text('{"root": true}\n', encoding="utf-8")
    # Real secret must still be excluded
    (root / ".env").write_text("DB_PASS=secret\n", encoding="utf-8")

    plan = _create_approved_analysis_plan(settings, repo_id, [".gitignore", ".env.example"])
    res = _build_executor(settings).execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    assert res.status == ExecutionStatus.COMPLETED
    assert res.files_discovered == 4
    assert res.files_inspected >= 2
    exec_root = Path(settings.WORKSPACE_DIR) / repo_id / "executions" / res.execution_id / "config-repo"
    assert (exec_root / ".github" / "workflows" / "ci.yml").is_file()
    assert (exec_root / ".env.example").is_file()
    assert not (exec_root / ".env").exists()


# ---------------------------------------------------------------------------
# 6. Repository with only excluded directories -> diagnostic includes counts
# ---------------------------------------------------------------------------


def test_repository_with_only_excluded_directories_blocked_with_diagnostic(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = _isolated_settings(tmp_path, GROQ_API_KEY="")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm

    repo_id = str(uuid.uuid4())
    root = Path(settings.WORKSPACE_DIR) / repo_id / "excluded-only"
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (root / "dist").mkdir()
    (root / "dist" / "bundle.js").write_text("console.log(1);\n", encoding="utf-8")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "mod.cpython-311.pyc").write_bytes(b"\x00\x01")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    plan = _create_approved_analysis_plan(settings, repo_id, [])
    client = TestClient(app)

    try:
        resp = client.post(
            f"/api/execution/{repo_id}/plan/{plan.plan_id}/execute",
            json={"confirm_execution": True},
        )
        assert resp.status_code == 400
        payload = resp.json()
        assert "0 source or configuration files" in payload["detail"]
        diag = payload["diagnostic"]
        assert diag["repository_id"] == repo_id
        assert diag["workspace_init_status"] == "BLOCKED_EMPTY_WORKSPACE"
        assert diag["source_directory_exists"] is True
        assert diag["file_discovery_count"] == 0
        assert diag["excluded_file_count"] == 4
        assert diag["path_validation"] == "VALID"
        assert str(tmp_path) not in json.dumps(payload)
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 7. Missing source directory
# ---------------------------------------------------------------------------


def test_missing_source_directory_returns_diagnostic(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    executor = _build_executor(settings)
    repo_id = str(uuid.uuid4())
    plan = ExecutionPlanResponse(
        plan_id="p1",
        repository_id=repo_id,
        user_request="Analyze",
        classification=RequestClassification(request_type="ANALYSIS", summary="Analyze"),
        repository_analysis={"existing_architecture": "None"},
        tasks=[],
        risk_assessment=RiskAssessment(overall_risk_level="LOW"),
        approval_status="APPROVED",
        created_at="2026-01-01T00:00:00+00:00",
    )

    with pytest.raises(ExecutionError) as exc_info:
        executor._pre_validate_execution(
            repository_id=repo_id,
            plan=plan,
            source_repo_path=Path(settings.WORKSPACE_DIR) / repo_id,
            task_types_by_id={},
            is_non_mutating_plan=True,
            has_implementation_tasks=False,
        )
    assert exc_info.value.diagnostic["workspace_init_status"] == "BLOCKED_MISSING_SOURCE"
    assert exc_info.value.diagnostic["source_directory_exists"] is False
    assert exc_info.value.diagnostic["path_validation"] == "MISSING"


# ---------------------------------------------------------------------------
# 8. Stale workspace registry entry
# ---------------------------------------------------------------------------


def test_stale_workspace_registry_and_db_path_recovered_safely(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    repo_id = str(uuid.uuid4())
    actual_dir = Path(settings.WORKSPACE_DIR) / repo_id / "real-project"
    actual_dir.mkdir(parents=True)
    (actual_dir / "server.py").write_text("PORT = 8080\n", encoding="utf-8")

    # Write stale registry & DB pointing to nonexistent subfolder inside repo_id
    stale_dir = Path(settings.WORKSPACE_DIR) / repo_id / "stale-old-name"
    register_workspace_entry(
        settings,
        repository_id=repo_id,
        project_name="real-project",
        project_root=stale_dir,
        project_type="imported",
        source_type="folder_import",
    )
    svc = RepositoryService(settings=settings, llm_service=MagicMock(spec=LLMService))
    svc._upsert_repository_record(
        repo_id=repo_id,
        workspace_dir=Path(settings.WORKSPACE_DIR) / repo_id,
        project_root=actual_dir,
        scan_data={"repository_name": "real-project", "file_count": 1, "languages": ["Python"], "frameworks": [], "summary": "S"},
        owner_user_id=None,
        organization_id=None,
        project_type="imported",
        source_type="folder_import",
    )
    with get_db_session(settings) as session:
        rec = session.get(RepositoryRecord, repo_id)
        rec.workspace_rel_path = f"{repo_id}/stale-old-name"

    resolution = resolve_canonical_workspace(settings, repo_id, reconcile_stale=True)
    assert resolution.reconciled_stale is True
    assert resolution.path_validation == "RECOVERED_FROM_STALE"
    assert resolution.project_root == actual_dir.resolve()
    assert get_workspace_entry(settings, repo_id)["workspace_rel_path"] == f"{repo_id}/real-project"

    # Execution now discovers and inspects server.py cleanly
    plan = _create_approved_analysis_plan(settings, repo_id, ["server.py"])
    res = _build_executor(settings).execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))
    assert res.status == ExecutionStatus.COMPLETED
    assert res.files_discovered >= 1
    assert res.files_inspected >= 1


# ---------------------------------------------------------------------------
# 9. Incorrect repository ID (never substitutes another workspace)
# ---------------------------------------------------------------------------


def test_incorrect_repository_id_never_substitutes_other_repo(tmp_path: Path):
    settings = _isolated_settings(tmp_path)
    real_id = str(uuid.uuid4())
    real_dir = Path(settings.WORKSPACE_DIR) / real_id / "app"
    real_dir.mkdir(parents=True)
    (real_dir / "main.py").write_text("print(1)\n", encoding="utf-8")

    wrong_id = str(uuid.uuid4())
    with pytest.raises(FileNotFoundError):
        resolve_canonical_workspace(settings, wrong_id)

    with pytest.raises(ValueError, match="Invalid repository ID format"):
        resolve_canonical_workspace(settings, "../escape")


# ---------------------------------------------------------------------------
# 10. Multi-user repository isolation (authorization + no path leakage)
# ---------------------------------------------------------------------------


def test_multiuser_repository_isolation_blocks_cross_user_execution_and_leaks(tmp_path: Path):
    settings = _isolated_settings(
        tmp_path,
        ALLOW_ANONYMOUS_LOCAL_ACCESS=False,
        AUTH_SECRET_KEY="test-secret-key-for-multiuser-isolation-check",
    )
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = settings
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_service] = lambda: mock_llm
    client = TestClient(app)

    try:
        alice_reg = client.post(
            "/api/auth/register",
            json={"email": "alice-iso@example.com", "username": "alice_iso", "password": "Password123!"},
        )
        assert alice_reg.status_code == 201
        alice_tok = alice_reg.json()["access_token"]

        bob_reg = client.post(
            "/api/auth/register",
            json={"email": "bob-iso@example.com", "username": "bob_iso", "password": "Password123!"},
        )
        assert bob_reg.status_code == 201
        bob_tok = bob_reg.json()["access_token"]

        imp = client.post(
            "/api/repository/import-folder",
            headers={"Authorization": f"Bearer {alice_tok}"},
            data={"folder_name": "alice-private", "relative_paths": ["secret_logic.py"]},
            files=[("files", ("secret_logic.py", b"VAL = 99\n", "text/x-python"))],
        )
        assert imp.status_code == 201
        alice_repo_id = imp.json()["repository_id"]

        plan = _create_approved_analysis_plan(settings, alice_repo_id, ["secret_logic.py"])

        # Bob is blocked at route + engine ownership boundary with 403 and zero host path leakage
        bob_exec = client.post(
            f"/api/execution/{alice_repo_id}/plan/{plan.plan_id}/execute",
            headers={"Authorization": f"Bearer {bob_tok}"},
            json={"confirm_execution": True},
        )
        assert bob_exec.status_code == 403
        assert str(tmp_path) not in bob_exec.text
    finally:
        app.dependency_overrides.clear()
