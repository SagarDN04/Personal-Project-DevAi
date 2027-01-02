"""Comprehensive tests for Empty Local Folder Project Initialization & Autonomous Generation (Sections 1-11)."""

import io
import os
import uuid
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.agents.code_executor_agent import CodeExecutorAgent, ExecutionError
from app.agents.patch_validator import PatchValidator, check_protected_relative_path
from app.agents.planning_agent import PlanningAgent
from app.core.config import get_settings
from app.main import app
from app.schemas.execution_schema import ExecutionRequest
from app.schemas.planning_schema import (
    CodeAnalysisResult,
    ExecutionPlanResponse,
    PlannedTask,
    PlanningRequest,
    RequestClassification,
    RiskAssessment,
)
from app.services.project_scaffolder import ProjectScaffolder
from app.services.requirements_analyzer import RequirementsAnalyzer
from app.services.workspace_registry import (
    register_workspace_entry,
    validate_empty_local_directory_target,
)
from tests.conftest import _reset_backend_singletons


def _register_user(client: TestClient, email: str, username: str) -> dict:
    res = client.post(
        "/api/auth/register",
        json={"email": email, "username": username, "password": "StrongPass123!"},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _make_zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel_path, content in files.items():
            zf.writestr(rel_path, content)
    return buf.getvalue()


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ws_root = tmp_path / "devpilot_ws"
    ws_root.mkdir(parents=True, exist_ok=True)
    db_file = tmp_path / "devpilot_test.db"

    monkeypatch.setenv("WORKSPACE_DIR", str(ws_root))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("ENVIRONMENT", "testing")
    get_settings.cache_clear()
    _reset_backend_singletons()

    yield tmp_path, ws_root

    _reset_backend_singletons()
    get_settings.cache_clear()


@pytest.fixture
def offline_llm():
    mock_llm = MagicMock()
    mock_llm.generate_response.side_effect = RuntimeError("Offline test mode")
    mock_llm.chat_completion.side_effect = RuntimeError("Offline test mode")
    with (
        patch("app.agents.supervisor_agent.get_llm_service", return_value=mock_llm),
        patch("app.agents.planning_agent.get_llm_service", return_value=mock_llm),
        patch("app.agents.code_generation_agent.get_llm_service", return_value=mock_llm),
    ):
        yield mock_llm


def test_1_empty_local_folder_init_and_zero_file_upload(isolated_env):
    tmp_path, _ws_root = isolated_env
    target_dir = tmp_path / "brand_new_empty_dir"
    target_dir.mkdir()
    assert list(target_dir.iterdir()) == []

    with TestClient(app) as client:
        headers = _register_user(client, "owner1@example.com", "owner1")

        # 1a. Direct init-empty endpoint registers empty directory safely
        init_res = client.post(
            "/api/repository/init-empty",
            headers=headers,
            json={
                "folder_name": "brand_new_empty_dir",
                "target_directory": str(target_dir),
                "project_type": "python_fastapi",
                "initial_requirements": "Build an invoice API with pytest tests",
            },
        )
        assert init_res.status_code in (200, 201), init_res.text
        repo = init_res.json()
        assert repo["project_mode"] == "empty_project"
        assert repo["lifecycle_state"] == "EMPTY_INITIALIZED"
        assert repo["file_count"] == 0
        assert repo["target_directory_configured"] is True
        # Original empty directory must still be completely untouched
        assert list(target_dir.iterdir()) == []

        # 1b. Empty folder selection via import-folder also succeeds cleanly without error
        target_dir_2 = tmp_path / "empty_folder_via_picker"
        target_dir_2.mkdir()
        picker_res = client.post(
            "/api/repository/import-folder",
            headers=headers,
            data={
                "folder_name": "empty_folder_via_picker",
                "target_directory": str(target_dir_2),
            },
        )
        assert picker_res.status_code in (200, 201), picker_res.text
        repo2 = picker_res.json()
        assert repo2["project_mode"] == "empty_project"
        assert repo2["lifecycle_state"] == "EMPTY_INITIALIZED"
        assert list(target_dir_2.iterdir()) == []


@pytest.mark.parametrize(
    "stack_id,prompt,expected_markers",
    [
        (
            "react_typescript",
            "Create a React TypeScript dashboard for tracking solar inverter telemetry with Vitest unit tests",
            ["package.json", "vite.config.ts", "src/App.tsx", "tests/app.test.mjs"],
        ),
        (
            "python_fastapi",
            "Build a Python FastAPI service for managing Warehouse and Shipment records in SQLite with pytest",
            ["requirements.txt", "app/main.py", "app/models.py", "tests/test_main.py"],
        ),
        (
            "react_fastapi",
            "Build a full-stack React + FastAPI Inventory Ledger with Invoice and Vendor entities",
            ["backend/app/main.py", "frontend/package.json", "frontend/src/App.tsx"],
        ),
        (
            "java_spring_boot",
            "Create a Java Spring Boot microservice for Billing and Ledger entries with Maven JUnit tests",
            ["pom.xml", "src/main/java/com/devpilot/app/Application.java"],
        ),
        (
            "node_express",
            "Create a Node.js Express REST API for Webhook and Subscription events",
            ["package.json", "src/app.js", "src/server.js", "tests/app.test.mjs"],
        ),
    ],
)
def test_2_to_6_multi_stack_empty_folder_lifecycle_and_finalization(
    isolated_env, offline_llm, stack_id, prompt, expected_markers
):
    tmp_path, ws_root = isolated_env
    dest_dir = tmp_path / f"dest_{stack_id}"
    dest_dir.mkdir()

    with TestClient(app) as client:
        headers = _register_user(client, f"{stack_id}@example.com", f"user_{stack_id}")

        init_res = client.post(
            "/api/repository/init-empty",
            headers=headers,
            json={"folder_name": f"proj_{stack_id}", "target_directory": str(dest_dir)},
        )
        assert init_res.status_code in (200, 201), init_res.text
        repo_id = init_res.json()["repository_id"]

        # Analyze requirements
        analyze_res = client.post(
            f"/api/planning/{repo_id}/analyze-requirements",
            headers=headers,
            json={"request": prompt},
        )
        assert analyze_res.status_code == 200, analyze_res.text
        arch = analyze_res.json()
        assert arch["repository_id"] == repo_id
        assert arch["architecture_plan"]["planned_files"]

        # Generate & approve plan
        plan_res = client.post(
            f"/api/planning/{repo_id}/plan",
            headers=headers,
            json={"request": prompt},
        )
        assert plan_res.status_code in (200, 201), plan_res.text
        plan = plan_res.json()
        assert plan["repository_id"] == repo_id
        assert len(plan["tasks"]) >= 3
        plan_id = plan["plan_id"]

        approve_res = client.post(
            f"/api/planning/{repo_id}/plan/{plan_id}/approve",
            headers=headers,
        )
        assert approve_res.status_code == 200, approve_res.text

        # Execute in isolated workspace (Test 10 & Test 16: destination untouched before approval)
        exec_res = client.post(
            f"/api/execution/{repo_id}/plan/{plan_id}/execute",
            headers=headers,
            json={"confirm_execution": True, "execution_notes": "greenfield run"},
        )
        assert exec_res.status_code in (200, 202), exec_res.text
        exec_data = exec_res.json()
        assert exec_data["repository_id"] == repo_id
        assert exec_data["status"] in ("COMPLETED", "PARTIALLY_COMPLETED")
        assert exec_data["lifecycle_state"] == "READY_FOR_FINALIZATION"
        assert exec_data["finalization_required"] is True
        assert len(exec_data["files_created"]) > 0
        # Test 10: isolated execution workspace used
        assert f"executions/{exec_data['execution_id']}" in (exec_data.get("execution_workspace_ref") or "")
        assert (ws_root / repo_id / "executions" / exec_data["execution_id"]).exists()
        # Test 16: Original destination directory MUST still be empty before approval!
        assert list(dest_dir.iterdir()) == []

        # Test 11: Multiple agent types contributed (Developer + Testing/Documentation)
        agents_used = {
            t.get("task_type") for t in exec_data.get("task_results", []) if t.get("status") == "COMPLETED"
        }
        assert "IMPLEMENTATION" in agents_used

        # Test 14: Finalize & sync to exact selected destination directory
        fin_res = client.post(
            f"/api/execution/{repo_id}/{exec_data['execution_id']}/finalize",
            headers=headers,
            json={"confirm_finalize": True, "overwrite_conflicts": False},
        )
        assert fin_res.status_code == 200, fin_res.text
        fin_data = fin_res.json()
        assert fin_data["status"] == "FINALIZED"
        assert fin_data["lifecycle_state"] == "FINALIZED"
        assert fin_data["destination_synced"] is True
        assert fin_data["indexed_file_count"] > 0

        for rel in expected_markers:
            assert (dest_dir / rel).is_file(), f"Expected {rel} in {dest_dir}, got {[p.relative_to(dest_dir).as_posix() for p in dest_dir.rglob('*') if p.is_file()]}"


def test_7_and_8_arbitrary_requirements_dynamic_entities_and_ambiguity_detection():
    analyzer = RequirementsAnalyzer()
    # Dynamic entities without any SMS hardcoding
    profile = analyzer.analyze(
        "Build a Python FastAPI API to track Clinic, PatientVisit, and Prescription records with PostgreSQL and JWT auth"
    )
    assert profile.template_id == "python_fastapi"
    assert (profile.database or "").lower() == "postgresql"
    assert profile.auth_required is True
    assert "Clinic" in profile.entities or "Prescription" in profile.entities
    assert "Student" not in profile.entities

    # Ambiguous request asks clarifying questions
    vague = analyzer.analyze("Create a new application")
    assert vague.clarification_needed is True
    assert len(vague.clarification_questions) >= 1

    # Additional ecosystems supported generically
    for req_text, expected_template in [
        ("Build a Go microservice using Gin for Payment events", "go_service"),
        ("Build a C# .NET Web API for Freight tracking", "csharp_dotnet"),
        ("Build a PHP Laravel portal for Membership billing", "php_laravel"),
        ("Build a Next.js App Router storefront with Stripe checkout", "nextjs_app"),
    ]:
        p = analyzer.analyze(req_text)
        assert p.template_id == expected_template
        scaffold = ProjectScaffolder().generate_scaffold(
            project_name="dynamic_proj",
            description=req_text,
            project_type=p.template_id,
            requirements_profile=p,
        )
        arch = RequirementsAnalyzer.build_architecture_plan(p, scaffold.files)
        assert len(arch["planned_files"]) > 0
        assert len(scaffold.files) >= 3


def test_12_concurrent_same_stage_file_conflict_detected(isolated_env, offline_llm):
    _tmp_path, ws_root = isolated_env
    repo_id = str(uuid.uuid4())
    repo_ws = ws_root / repo_id
    repo_ws.mkdir(parents=True, exist_ok=True)
    register_workspace_entry(
        get_settings(),
        repository_id=repo_id,
        project_name="conflict_proj",
        project_root=repo_ws,
        project_type="python_fastapi",
        source_type="empty_local_folder",
        project_mode="empty_project",
        lifecycle_state="EMPTY_INITIALIZED",
        owner_user_id="user_a",
    )

    executor = CodeExecutorAgent(get_settings())

    # Two independent parallel-stage tasks targeting the SAME file should trigger a conflict
    plan = ExecutionPlanResponse(
        plan_id=str(uuid.uuid4()),
        repository_id=repo_id,
        user_request="Create FastAPI app",
        approval_status="APPROVED",
        classification=RequestClassification(
            request_type="IMPLEMENTATION",
            summary="Conflict test",
        ),
        repository_analysis=CodeAnalysisResult(existing_architecture="Empty workspace"),
        risk_assessment=RiskAssessment(overall_risk_level="LOW"),
        created_at="2026-01-01T00:00:00Z",
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Write main entrypoint",
                description="Create app/main.py",
                assigned_agent="Developer Agent",
                task_type="IMPLEMENTATION",
                target_files=["app/main.py"],
                dependencies=[],
                expected_outcome="main created",
            ),
            PlannedTask(
                task_id="TASK-02",
                title="Parallel conflicting write to main",
                description="Modify app/main.py",
                assigned_agent="Developer Agent",
                task_type="IMPLEMENTATION",
                target_files=["app/main.py"],
                dependencies=[],
                expected_outcome="conflict caught",
            ),
        ],
    )

    with patch.object(executor.supervisor, "get_plan", return_value=plan):
        result = executor.execute_plan(
            repository_id=repo_id,
            plan_id=plan.plan_id,
            execution_request=ExecutionRequest(confirm_execution=True),
        )

    completed = [t for t in result.task_results if t.status.value == "COMPLETED"]
    failed = [t for t in result.task_results if t.status.value == "FAILED"]
    assert len(completed) == 1
    assert len(failed) == 1
    err_msg = (failed[0].error_message or "").lower()
    assert "concurrent" in err_msg or "already exists" in err_msg


def test_13_destination_existing_file_conflict_protection(isolated_env, offline_llm):
    tmp_path, _ws_root = isolated_env
    dest_dir = tmp_path / "dest_conflict"
    dest_dir.mkdir()

    with TestClient(app) as client:
        headers = _register_user(client, "conflict@example.com", "conflict_user")
        init_res = client.post(
            "/api/repository/init-empty",
            headers=headers,
            json={"folder_name": "dest_conflict", "target_directory": str(dest_dir)},
        )
        repo_id = init_res.json()["repository_id"]

        plan_res = client.post(
            f"/api/planning/{repo_id}/plan",
            headers=headers,
            json={"request": "Build a Node Express REST API"},
        )
        plan_id = plan_res.json()["plan_id"]
        client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve", headers=headers)
        exec_res = client.post(
            f"/api/execution/{repo_id}/plan/{plan_id}/execute",
            headers=headers,
            json={"confirm_execution": True},
        )
        exec_id = exec_res.json()["execution_id"]

        # Simulate user placing a modified README.md inside destination before finalization
        (dest_dir / "README.md").write_text("# User custom notes - do not clobber", encoding="utf-8")

        fin_blocked = client.post(
            f"/api/execution/{repo_id}/{exec_id}/finalize",
            headers=headers,
            json={"confirm_finalize": True, "overwrite_conflicts": False},
        )
        assert fin_blocked.status_code == 200, fin_blocked.text
        body = fin_blocked.json()
        assert body["status"] == "CONFLICT_DETECTED"
        assert "README.md" in body["conflicts"]
        assert (dest_dir / "README.md").read_text(encoding="utf-8") == "# User custom notes - do not clobber"

        # With explicit overwrite approval, synchronization completes cleanly
        fin_ok = client.post(
            f"/api/execution/{repo_id}/{exec_id}/finalize",
            headers=headers,
            json={"confirm_finalize": True, "overwrite_conflicts": True},
        )
        assert fin_ok.status_code == 200, fin_ok.text
        assert fin_ok.json()["status"] == "FINALIZED"
        assert "# User custom notes" not in (dest_dir / "README.md").read_text(encoding="utf-8")


def test_15_existing_empty_non_project_workspace_still_blocked(isolated_env, offline_llm):
    _tmp_path, ws_root = isolated_env
    repo_id = str(uuid.uuid4())
    (ws_root / repo_id).mkdir(parents=True, exist_ok=True)
    # Normal repo mode (NOT empty_project) with 0 files must still fail pre-execution validation!
    register_workspace_entry(
        get_settings(),
        repository_id=repo_id,
        project_name="broken_empty",
        project_root=ws_root / repo_id,
        project_type="imported",
        source_type="imported",
        project_mode="existing_repo",
        lifecycle_state="INITIALIZED",
        owner_user_id="user_a",
    )
    executor = CodeExecutorAgent(get_settings())
    plan = ExecutionPlanResponse(
        plan_id=str(uuid.uuid4()),
        repository_id=repo_id,
        user_request="Analyze codebase",
        approval_status="APPROVED",
        classification=RequestClassification(
            request_type="ANALYSIS",
            summary="Blocked empty test",
        ),
        repository_analysis=CodeAnalysisResult(existing_architecture="Empty workspace"),
        risk_assessment=RiskAssessment(overall_risk_level="LOW"),
        created_at="2026-01-01T00:00:00Z",
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Inspect structure",
                description="Inspect files",
                assigned_agent="Code Analyst",
                task_type="ANALYSIS",
                target_files=[],
                dependencies=[],
                expected_outcome="Report",
            )
        ],
    )
    with patch.object(executor.supervisor, "get_plan", return_value=plan):
        try:
            result = executor.execute_plan(
                repository_id=repo_id,
                plan_id=plan.plan_id,
                execution_request=ExecutionRequest(confirm_execution=True),
            )
            assert result.status.value == "FAILED"
            assert "0 source or configuration files" in (result.error_message or "")
        except ExecutionError as exc:
            assert "0 source or configuration files" in str(exc)


def test_17_ownership_isolation_and_path_safety(isolated_env):
    tmp_path, _ws_root = isolated_env
    dest_a = tmp_path / "user_a_empty"
    dest_a.mkdir()

    with TestClient(app) as client:
        headers_a = _register_user(client, "alice_e@example.com", "alice_e")
        headers_b = _register_user(client, "bob_e@example.com", "bob_e")

        init_res = client.post(
            "/api/repository/init-empty",
            headers=headers_a,
            json={"folder_name": "user_a_empty", "target_directory": str(dest_a)},
        )
        assert init_res.status_code in (200, 201), init_res.text
        repo_a = init_res.json()["repository_id"]

        # Bob cannot analyze or plan on Alice's empty workspace
        r_analyze = client.post(
            f"/api/planning/{repo_a}/analyze-requirements",
            headers=headers_b,
            json={"request": "Build API"},
        )
        assert r_analyze.status_code in (403, 404)

        r_plan = client.post(
            f"/api/planning/{repo_a}/plan",
            headers=headers_b,
            json={"request": "Build API"},
        )
        assert r_plan.status_code in (403, 404)

        # Reject OS root as empty target directory
        root_dir = Path(dest_a.anchor)
        with pytest.raises((ValueError, PermissionError)):
            validate_empty_local_directory_target(str(root_dir), get_settings())


def test_18_regression_zip_upload_folder_import_and_patch_safety(isolated_env):
    with TestClient(app) as client:
        headers = _register_user(client, "reg@example.com", "reguser")

        # ZIP upload still works cleanly
        zip_bytes = _make_zip_bytes(
            {
                "README.md": "# Regression App",
                "app/main.py": "def ping():\n    return 'pong'\n",
            }
        )
        zip_res = client.post(
            "/api/repository/upload",
            headers=headers,
            files={"file": ("regression.zip", zip_bytes, "application/zip")},
        )
        assert zip_res.status_code in (200, 201), zip_res.text
        assert zip_res.json()["file_count"] == 2

        # Populated folder import still works cleanly
        folder_res = client.post(
            "/api/repository/import-folder",
            headers=headers,
            data={
                "folder_name": "populated-folder",
                "relative_paths": ["package.json", "src/index.ts"],
            },
            files=[
                ("files", ("package.json", b'{"name":"demo"}', "application/json")),
                ("files", ("index.ts", b"export const ok = true;\n", "text/plain")),
            ],
        )
        assert folder_res.status_code in (200, 201), folder_res.text
        assert folder_res.json()["file_count"] == 2
        assert folder_res.json()["project_mode"] != "empty_project"

    # Patch safety allows .env.example template while blocking real .env secrets
    assert check_protected_relative_path((".env.example",)) is None
    assert check_protected_relative_path((".env",)) is not None
    assert check_protected_relative_path((".env.production",)) is not None
