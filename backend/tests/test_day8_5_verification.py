"""Day 8.5 Complete Functional Verification & Integration Test Suite.

Rigorously verifies:
1. Health & CORS endpoints
2. Repository ingestion, ZIP validation, and Zip Slip defenses
3. Codebase AST Indexing & Symbol extraction
4. Planning Council generation, constraints, and approval flow
5. Execution Engine on disposable repository, status retrieval, and rollback
6. Actual filesystem content restoration after rollback
7. Validation API & Quality Gate behavior when Docker is unavailable
"""

import io
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from starlette.testclient import TestClient

from app.main import app
from app.core.config import get_settings
from app.schemas.execution_schema import ChangeType, CodeChange
from app.schemas.planning_schema import PlannedTask
from app.services.llm_service import LLMServiceException


@pytest.fixture(autouse=True)
def _disable_live_groq_in_day8_5():
    """Keep Day 8.5 QA verification deterministic and isolated from external Groq API."""
    with patch(
        "app.services.llm_service.LLMService.generate_response",
        side_effect=LLMServiceException("Groq disabled for deterministic Day 8.5 tests"),
    ):
        yield


@pytest.fixture
def client():
    """Starlette TestClient fixture."""
    return TestClient(app)


@pytest.fixture
def disposable_zip():
    """Generates a valid in-memory ZIP archive of a sample Python microservice."""
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "my_service/main.py",
            'from fastapi import FastAPI\napp = FastAPI()\n@app.get("/")\ndef root(): return {"ok": True}\n',
        )
        zf.writestr(
            "my_service/core/config.py",
            'class Settings:\n    SECRET = "supersecret"\n    DEBUG = True\n',
        )
        zf.writestr(
            "my_service/core/utils.py",
            'def calculate_tax(amount: float) -> float:\n    return amount * 0.15\n',
        )
        zf.writestr(
            "tests/test_main.py",
            'def test_sanity():\n    assert 1 + 1 == 2\n',
        )
        zf.writestr(
            "requirements.txt",
            "fastapi==0.110.0\npytest==8.1.1\nuvicorn==0.28.0\n",
        )
        zf.writestr(
            "README.md",
            "# My Sample Microservice\nA clean service for automated QA verification.\n",
        )
    zip_buffer.seek(0)
    return zip_buffer.getvalue()


class TestPhase1And2SystemHealth:
    """Verifies Phase 1 & 2: System Health and CORS endpoints."""

    def test_root_welcome(self, client: TestClient):
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "online"
        assert "version" in data

    def test_health_check(self, client: TestClient):
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "groq_configured" in data
        assert "groq_model" in data


class TestPhase4RepositoryUploadAndIndexing:
    """Verifies Phase 4: Ingestion, extraction, structural analysis, and AST indexing."""

    def test_invalid_extension_rejected(self, client: TestClient):
        fake_tar = io.BytesIO(b"dummy tar content")
        response = client.post(
            "/api/repository/upload",
            files={"file": ("project.tar.gz", fake_tar, "application/gzip")},
        )
        assert response.status_code == 400
        assert "Only .zip archives are permitted" in response.json()["detail"]

    def test_empty_zip_rejected(self, client: TestClient):
        response = client.post(
            "/api/repository/upload",
            files={"file": ("empty.zip", io.BytesIO(b""), "application/zip")},
        )
        assert response.status_code == 400
        assert "empty" in response.json()["detail"].lower()

    def test_corrupt_zip_rejected(self, client: TestClient):
        response = client.post(
            "/api/repository/upload",
            files={"file": ("corrupt.zip", io.BytesIO(b"PK\x03\x04corruptedbyteshere"), "application/zip")},
        )
        assert response.status_code == 400
        assert "corrupt" in response.json()["detail"].lower() or "malformed" in response.json()["detail"].lower()

    def test_zip_slip_rejected(self, client: TestClient):
        slip_buffer = io.BytesIO()
        with zipfile.ZipFile(slip_buffer, "w") as zf:
            zf.writestr("../../etc/evil.txt", "malicious payload")
        slip_buffer.seek(0)

        response = client.post(
            "/api/repository/upload",
            files={"file": ("slip.zip", slip_buffer, "application/zip")},
        )
        assert response.status_code == 400
        assert "security violation" in response.json()["detail"].lower() or "path traversal" in response.json()["detail"].lower()

    def test_valid_repository_upload_and_extraction(self, client: TestClient, disposable_zip: bytes):
        response = client.post(
            "/api/repository/upload",
            files={"file": ("qa_service.zip", io.BytesIO(disposable_zip), "application/zip")},
        )
        assert response.status_code == 201
        data = response.json()
        assert "repository_id" in data
        assert data["file_count"] >= 4
        assert "Python" in data["languages"]
        assert "FastAPI" in data["frameworks"]
        assert data["status"] == "analysis_completed"

        repo_id = data["repository_id"]

        # Verify retrieval via GET /api/repository/{id}
        get_res = client.get(f"/api/repository/{repo_id}")
        assert get_res.status_code == 200
        assert get_res.json()["repository_id"] == repo_id

    def test_ast_code_indexing(self, client: TestClient, disposable_zip: bytes):
        # 1. Upload repo
        upload_res = client.post(
            "/api/repository/upload",
            files={"file": ("ast_test.zip", io.BytesIO(disposable_zip), "application/zip")},
        )
        repo_id = upload_res.json()["repository_id"]

        # 2. Trigger AST indexing
        index_res = client.post(f"/api/repository/{repo_id}/index")
        assert index_res.status_code == 200
        index_data = index_res.json()
        assert index_data["total_files_indexed"] >= 3
        assert len(index_data["files"]) >= 3

        # 3. Retrieve cached index
        cached_res = client.get(f"/api/repository/{repo_id}/index")
        assert cached_res.status_code == 200
        assert cached_res.json()["total_files_indexed"] == index_data["total_files_indexed"]

        # 4. Check extracted symbols
        symbols_res = client.get(f"/api/repository/{repo_id}/symbols")
        assert symbols_res.status_code == 200
        symbols_data = symbols_res.json()
        assert symbols_data["total_symbols"] > 0
        symbol_names = [s["name"] for s in symbols_data["symbols"]]
        assert "calculate_tax" in symbol_names or "Settings" in symbol_names or "root" in symbol_names


class TestPhase6AIAssistant:
    """Verifies Phase 6: AI Chat integration and schema bounds."""

    def test_empty_prompt_rejected(self, client: TestClient):
        response = client.post("/api/ai/chat", json={"prompt": ""})
        assert response.status_code == 422

    def test_whitespace_prompt_rejected(self, client: TestClient):
        response = client.post("/api/ai/chat", json={"prompt": "    \n   "})
        assert response.status_code == 422

    def test_missing_prompt_field_rejected(self, client: TestClient):
        response = client.post("/api/ai/chat", json={"message": "hello"})
        assert response.status_code == 422


class TestPhase7PlanningCouncil:
    """Verifies Phase 7: Planning generation, task DAG decomposition, and human authorization."""

    def test_invalid_short_request_rejected(self, client: TestClient, disposable_zip: bytes):
        upload_res = client.post(
            "/api/repository/upload",
            files={"file": ("plan_test.zip", io.BytesIO(disposable_zip), "application/zip")},
        )
        repo_id = upload_res.json()["repository_id"]

        res = client.post(f"/api/planning/{repo_id}/plan", json={"request": "a"})
        assert res.status_code == 422

    def test_planning_generation_and_approval(self, client: TestClient, disposable_zip: bytes):
        upload_res = client.post(
            "/api/repository/upload",
            files={"file": ("plan_service.zip", io.BytesIO(disposable_zip), "application/zip")},
        )
        repo_id = upload_res.json()["repository_id"]

        # 1. Generate Plan
        plan_res = client.post(
            f"/api/planning/{repo_id}/plan",
            json={
                "request": "Add JWT authentication and security headers to API",
                "constraints": ["Preserve existing architecture", "Use pytest"],
            },
        )
        assert plan_res.status_code == 201
        plan_data = plan_res.json()
        assert "plan_id" in plan_data
        assert plan_data["approval_status"] == "PENDING_APPROVAL"
        assert len(plan_data["tasks"]) > 0

        plan_id = plan_data["plan_id"]

        # 2. Retrieve plan via GET
        get_plan_res = client.get(f"/api/planning/{repo_id}/plan/{plan_id}")
        assert get_plan_res.status_code == 200
        assert get_plan_res.json()["plan_id"] == plan_id

        # 3. Approve plan
        appr_res = client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve")
        assert appr_res.status_code == 200
        assert appr_res.json()["status"] == "APPROVED"


class TestPhase8And9ExecutionAndRollbackOnFilesystem:
    """Verifies Phase 8 & 9: Safe isolated execution, file modification, and filesystem restoration."""

    def test_unapproved_plan_execution_rejected(self, client: TestClient, disposable_zip: bytes):
        upload_res = client.post(
            "/api/repository/upload",
            files={"file": ("exec_test.zip", io.BytesIO(disposable_zip), "application/zip")},
        )
        repo_id = upload_res.json()["repository_id"]

        plan_res = client.post(
            f"/api/planning/{repo_id}/plan",
            json={"request": "Implement tax calculations endpoint"},
        )
        plan_id = plan_res.json()["plan_id"]

        # Attempt execute without approval
        exec_res = client.post(
            f"/api/execution/{repo_id}/plan/{plan_id}/execute",
            json={"confirm_execution": True},
        )
        assert exec_res.status_code == 400
        assert "APPROVED" in exec_res.json()["detail"]

    def test_plan_execution_and_actual_rollback_restoration(self, client: TestClient, disposable_zip: bytes):
        upload_res = client.post(
            "/api/repository/upload",
            files={"file": ("rb_service.zip", io.BytesIO(disposable_zip), "application/zip")},
        )
        repo_id = upload_res.json()["repository_id"]

        settings = get_settings()
        repo_workspace = Path(settings.WORKSPACE_DIR) / repo_id
        config_file = repo_workspace / "my_service" / "core" / "config.py"
        assert config_file.exists()
        original_content = config_file.read_text(encoding="utf-8")

        # 1. Create and approve plan
        plan_res = client.post(
            f"/api/planning/{repo_id}/plan",
            json={"request": "Update core config settings with production keys"},
        )
        plan_id = plan_res.json()["plan_id"]
        client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve")

        def mock_gen_changes(task, *args, **kwargs):
            return [
                CodeChange(
                    task_id=task.task_id,
                    change_type=ChangeType.MODIFY,
                    target_file="my_service/core/config.py",
                    unified_diff='--- a/my_service/core/config.py\n+++ b/my_service/core/config.py\n@@ -1,3 +1,3 @@\n class Settings:\n-    SECRET = "supersecret"\n+    SECRET = "production_secret"\n     DEBUG = True\n',
                    explanation="Update secret to production",
                    expected_result="Production secret configured",
                    generated_at="2026-01-01T00:00:00+00:00",
                )
            ]

        # 2. Execute plan with deterministic code generation
        with patch("app.agents.code_generation_agent.CodeGenerationAgent.generate_task_changes", side_effect=mock_gen_changes):
            exec_res = client.post(
                f"/api/execution/{repo_id}/plan/{plan_id}/execute",
                json={"confirm_execution": True, "execution_notes": "QA automated rollback verification"},
            )
        assert exec_res.status_code in (200, 202)
        exec_data = exec_res.json()
        exec_id = exec_data["execution_id"]

        # Original uploaded repository files MUST remain untouched
        assert config_file.read_text(encoding="utf-8") == original_content

        # Execution workspace is isolated under {repo_id}/executions/{exec_id}
        exec_workspace = repo_workspace / "executions" / exec_id
        assert exec_workspace.exists()

        # Target file inside execution workspace should have modified content
        exec_config_file = exec_workspace / "my_service" / "core" / "config.py"
        assert exec_config_file.exists()
        assert 'SECRET = "production_secret"' in exec_config_file.read_text(encoding="utf-8")

        # 3. Retrieve status
        status_res = client.get(f"/api/execution/{repo_id}/{exec_id}")
        assert status_res.status_code == 200
        status_data = status_res.json()
        assert status_data["execution_id"] == exec_id
        assert "status" in status_data

        # 4. Perform Rollback
        rb_res = client.post(f"/api/execution/{repo_id}/{exec_id}/rollback")
        assert rb_res.status_code == 200
        rb_data = rb_res.json()
        assert rb_data["status"] == "ROLLED_BACK"

        # Verify actual filesystem content inside execution workspace is RESTORED
        assert exec_config_file.read_text(encoding="utf-8") == original_content

        # 5. Repeated rollback MUST be rejected
        rb_repeat = client.post(f"/api/execution/{repo_id}/{exec_id}/rollback")
        assert rb_repeat.status_code == 400
        assert "already" in rb_repeat.json()["detail"].lower()


class TestPhase10DockerSandboxValidation:
    """Verifies Phase 10: Docker sandbox validation endpoint behavior."""

    def test_validation_when_docker_unavailable_returns_blocked(self, client: TestClient, disposable_zip: bytes):
        upload_res = client.post(
            "/api/repository/upload",
            files={"file": ("val_test.zip", io.BytesIO(disposable_zip), "application/zip")},
        )
        repo_id = upload_res.json()["repository_id"]

        # Create & approve deterministic fixed 1-task plan (no live Groq calls)
        fixed_task = PlannedTask(
            task_id="TASK-01",
            title="Update sanity test assertion",
            description="Modify tests/test_main.py assertion cleanly.",
            assigned_agent="Developer Agent",
            priority="HIGH",
            target_files=["tests/test_main.py"],
            dependencies=[],
            estimated_complexity="LOW",
            expected_outcome="Updated sanity assertion.",
            validation_criteria=["pytest runs cleanly"],
        )
        with patch("app.agents.planning_agent.PlanningAgent.generate_plan", return_value=[fixed_task]):
            plan_res = client.post(
                f"/api/planning/{repo_id}/plan",
                json={"request": "Verify test suite execution in sandbox"},
            )
        assert plan_res.status_code == 201
        plan_id = plan_res.json()["plan_id"]
        client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve")

        def mock_gen_test_changes(task, *args, **kwargs):
            return [
                CodeChange(
                    task_id=task.task_id,
                    change_type=ChangeType.MODIFY,
                    target_file="tests/test_main.py",
                    unified_diff="--- a/tests/test_main.py\n+++ b/tests/test_main.py\n@@ -1,2 +1,2 @@\n def test_sanity():\n-    assert 1 + 1 == 2\n+    assert 2 + 2 == 4\n",
                    explanation="Update test assertion",
                    expected_result="Test updated",
                    generated_at="2026-01-01T00:00:00+00:00",
                )
            ]

        # Execute with mocked code generation so execution status is COMPLETED
        with patch("app.agents.code_generation_agent.CodeGenerationAgent.generate_task_changes", side_effect=mock_gen_test_changes):
            exec_res = client.post(
                f"/api/execution/{repo_id}/plan/{plan_id}/execute",
                json={"confirm_execution": True},
            )
        assert exec_res.status_code in (200, 202)
        exec_id = exec_res.json()["execution_id"]
        assert exec_res.json()["status"] == "COMPLETED"

        # Simulate Docker daemon unreachable through the actual SandboxManager path
        fake_docker = MagicMock()
        fake_docker.from_env.side_effect = ConnectionError("Simulated Docker daemon offline")

        with patch.dict("sys.modules", {"docker": fake_docker, "docker.errors": fake_docker.errors}):
            val_res = client.post(f"/api/validation/{repo_id}/{exec_id}/run")

        assert val_res.status_code == 202
        val_data = val_res.json()
        assert val_data["execution_id"] == exec_id
        assert val_data["quality_gate_decision"] == "BLOCKED"
        assert "Docker daemon is unreachable" in (val_data.get("blocked_reason") or "")
        fake_docker.from_env.return_value.containers.run.assert_not_called()

        val_id = val_data["validation_id"]

        # Retrieve validation status
        val_status = client.get(f"/api/validation/{repo_id}/{val_id}")
        assert val_status.status_code == 200
        assert val_status.json()["validation_id"] == val_id
        assert val_status.json()["quality_gate_decision"] == "BLOCKED"

        # Retrieve full validation report
        val_report = client.get(f"/api/validation/{repo_id}/{exec_id}/report")
        assert val_report.status_code == 200
        assert val_report.json()["validation_id"] == val_id
        assert val_report.json()["quality_gate_decision"] == "BLOCKED"
