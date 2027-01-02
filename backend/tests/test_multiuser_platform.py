"""Comprehensive multi-user, multi-project, multi-stack, and concurrency tests for DevPilot AI."""

import io
import json
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.agents.code_executor_agent import CodeExecutorAgent
from app.agents.code_generation_agent import CodeGenerationAgent
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.test_command_detector import TestCommandDetector
from app.agents.workspace_agent import WorkspaceAgent
from app.core.config import Settings, get_settings
from app.core.security import ActorContext, resolve_actor_from_auth_header
from app.main import app
from app.schemas.execution_schema import ExecutionRequest, ExecutionStatus, TaskExecutionStatus
from app.schemas.planning_schema import PlanningRequest
from app.schemas.validation_schema import TestFramework
from app.services.code_indexer import CodeIndexer
from app.services.llm_service import LLMService
from app.services.repository_context_engine import (
    RepositoryAccessError,
    RepositoryContextEngine,
)
from app.services.repository_service import RepositoryService


def _make_zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _register_and_headers(client: TestClient, email: str, username: str, password: str = "StrongPass123!"):
    res = client.post(
        "/api/auth/register",
        json={"email": email, "username": username, "password": password},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]


@pytest.mark.parametrize(
    "stack_name,files,expected_langs,expected_frameworks,expected_route_substr,expected_model",
    [
        (
            "react-fastapi",
            {
                "backend/requirements.txt": "fastapi==0.115.0\nsqlalchemy==2.0.35\npytest==8.3.0\n",
                "backend/app/main.py": (
                    "from fastapi import FastAPI\napp = FastAPI()\n"
                    "@app.get('/api/items')\ndef list_items():\n    return []\n"
                ),
                "backend/app/models.py": (
                    "from sqlalchemy import Column, Integer, String\n"
                    "class Item(Base):\n    __tablename__ = 'items'\n    id = Column(Integer, primary_key=True)\n"
                ),
                "frontend/package.json": json.dumps({"dependencies": {"react": "^18.0.0", "vite": "^5.0.0"}}),
                "frontend/src/App.tsx": "export function App() { return null }\n",
                "backend/tests/test_items.py": "def test_ok(): assert True\n",
            },
            {"Python", "TypeScript"},
            {"FastAPI", "React", "SQLAlchemy"},
            "/api/items",
            "Item",
        ),
        (
            "nextjs-node",
            {
                "package.json": json.dumps({"dependencies": {"next": "14.2.0", "react": "^18.0.0", "express": "^4.19.0"}}),
                "next.config.mjs": "export default {}\n",
                "src/app/api/orders/route.ts": "export async function GET() { return new Response('ok') }\n",
                "server.js": "const express = require('express'); const app = express(); app.get('/api/ping', () => {});\n",
                "prisma/schema.prisma": "model Order {\n  id Int @id\n}\n",
                "tests/orders.test.mjs": "import test from 'node:test';\n",
            },
            {"TypeScript", "JavaScript"},
            {"Next.js", "React", "Express", "Prisma"},
            "/api/ping",
            "Order",
        ),
        (
            "django-portal",
            {
                "requirements.txt": "Django==5.0\n",
                "manage.py": "import django\n",
                "portal/models.py": "from django.db import models\nclass Article(models.Model):\n    title = models.CharField(max_length=100)\n",
                "portal/urls.py": "from django.urls import path\nurlpatterns = [path('articles/', lambda r: None)]\n",
                "portal/tests/test_models.py": "def test_article(): pass\n",
            },
            {"Python"},
            {"Django"},
            "/articles/",
            "Article",
        ),
        (
            "spring-boot-orders",
            {
                "pom.xml": "<project><dependencies><dependency><artifactId>spring-boot-starter-web</artifactId></dependency></dependencies></project>\n",
                "src/main/java/com/acme/OrderController.java": (
                    "@RequestMapping(\"/api/v1\")\npublic class OrderController {\n"
                    "  @GetMapping(\"/orders\")\n  public String getOrders() { return \"ok\"; }\n}\n"
                ),
                "src/main/java/com/acme/OrderEntity.java": "@Entity\npublic class OrderEntity {\n  private Long id;\n}\n",
                "src/test/java/com/acme/OrderControllerTest.java": "public class OrderControllerTest {}\n",
            },
            {"Java"},
            {"Spring Boot"},
            "/api/v1/orders",
            "OrderEntity",
        ),
        (
            "python-cli-only",
            {
                "pyproject.toml": "[project]\nname='py-cli'\n[tool.pytest.ini_options]\ntestpaths=['tests']\n",
                "src/cli.py": "def run_cli(arg: str) -> str:\n    return arg.upper()\n",
                "tests/test_cli.py": "from src.cli import run_cli\ndef test_cli(): assert run_cli('a') == 'A'\n",
            },
            {"Python"},
            {"pytest"},
            "",
            "",
        ),
        (
            "go-microservice",
            {
                "go.mod": "module acme/gosvc\ngo 1.22\nrequire github.com/gin-gonic/gin v1.10.0\n",
                "main.go": "package main\nimport \"github.com/gin-gonic/gin\"\nfunc setup(r *gin.Engine) { r.GET(\"/healthz\", func(c *gin.Context) {}) }\n",
                "models/account.go": "package models\ntype Account struct {\n  ID uint `gorm:\"primaryKey\"`\n}\n",
                "main_test.go": "package main\nimport \"testing\"\nfunc TestHealth(t *testing.T) {}\n",
            },
            {"Go"},
            {"Gin"},
            "/healthz",
            "Account",
        ),
    ],
)
def test_universal_repository_intelligence_and_ast_across_stacks(
    tmp_path: Path,
    stack_name: str,
    files: dict[str, str],
    expected_langs: set[str],
    expected_frameworks: set[str],
    expected_route_substr: str,
    expected_model: str,
):
    """RepositoryContextEngine, ASTParser, CodeIndexer, and TestCommandDetector work universally across stacks."""
    settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    service = RepositoryService(settings=settings, llm_service=LLMService(settings=settings))
    indexer = CodeIndexer(settings=settings)
    engine = RepositoryContextEngine(settings=settings, code_indexer=indexer)

    payload = _make_zip_bytes(files)
    meta = service.process_zip_upload(f"{stack_name}.zip", payload)
    repo_id = meta["repository_id"]

    code_idx = indexer.index_repository(repo_id, force_reindex=True)
    assert expected_langs.issubset(set(code_idx.indexed_languages))

    inspection = engine.inspect_project(repo_id)
    assert expected_frameworks.issubset(set(inspection["technologies"]))
    if expected_route_substr:
        assert any(expected_route_substr in ep["path"] for ep in inspection["api_endpoints"])
    if expected_model:
        assert any(m["name"] == expected_model for m in inspection["database_models"])

    api_view = engine.inspect_api(repo_id)
    db_view = engine.inspect_database(repo_id)
    dep_view = engine.inspect_dependencies(repo_id)
    assert "api_endpoints" in api_view
    assert "database_models" in db_view
    assert "external_dependencies" in dep_view

    fw, cmd = TestCommandDetector().detect(engine.resolve_workspace(repo_id)[1])
    assert fw != TestFramework.UNKNOWN and len(cmd) > 0


def test_multi_user_isolation_and_organization_sharing(tmp_path: Path):
    """Users only see and operate on owned or shared-organization repositories."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        headers_a, user_a = _register_and_headers(client, "alice@example.com", "Alice")
        headers_b, user_b = _register_and_headers(client, "bob@example.com", "Bob")

        # Alice creates a project
        res_a = client.post(
            "/api/repository/create",
            json={"project_name": "alice-service", "description": "Python FastAPI app", "project_type": "python_fastapi"},
            headers=headers_a,
        )
        assert res_a.status_code == 201, res_a.text
        repo_a = res_a.json()["repository_id"]

        # Bob creates an independent project
        res_b = client.post(
            "/api/repository/create",
            json={"project_name": "bob-frontend", "description": "React TypeScript dashboard", "project_type": "react_typescript"},
            headers=headers_b,
        )
        assert res_b.status_code == 201, res_b.text
        repo_b = res_b.json()["repository_id"]

        # Repository list isolation
        list_a = client.get("/api/repository", headers=headers_a).json()
        list_b = client.get("/api/repository", headers=headers_b).json()
        list_anon = client.get("/api/repository").json()
        assert [r["repository_id"] for r in list_a] == [repo_a]
        assert [r["repository_id"] for r in list_b] == [repo_b]
        assert list_anon == []

        # Bob and anonymous callers are strictly denied access to Alice's repository across all APIs
        for forbidden_headers in (headers_b, {}):
            expected_status = 403 if forbidden_headers else 401
            assert client.get(f"/api/repository/{repo_a}", headers=forbidden_headers).status_code == expected_status
            assert client.get(f"/api/repository/{repo_a}/file?path=README.md", headers=forbidden_headers).status_code == expected_status
            assert client.get(f"/api/repository/{repo_a}/index", headers=forbidden_headers).status_code == expected_status
            assert client.post(
                "/api/ai/chat",
                json={"prompt": "Inspect this repo", "repository_id": repo_a, "mode": "analyze"},
                headers=forbidden_headers,
            ).status_code == expected_status
            assert client.post(
                f"/api/planning/{repo_a}/plan",
                json={"request": "Add endpoint"},
                headers=forbidden_headers,
            ).status_code == expected_status
            assert client.delete(f"/api/repository/{repo_a}", headers=forbidden_headers).status_code == expected_status

        # Bob's agent invocation at service layer also enforces ownership
        actor_b = resolve_actor_from_auth_header(headers_b["Authorization"], test_settings)
        agent = WorkspaceAgent(settings=test_settings, llm_service=LLMService(settings=test_settings))
        with pytest.raises(RepositoryAccessError):
            agent.run(repository_id=repo_a, prompt="Read README.md", actor=actor_b)

        # Conversation history isolation & organization sharing
        org_res = client.post("/api/auth/organizations", json={"name": "Shared Team"}, headers=headers_a)
        assert org_res.status_code == 201
        org_id = org_res.json()["organization_id"]

        add_m = client.post(
            f"/api/auth/organizations/{org_id}/members",
            json={"email": "bob@example.com", "role": "member"},
            headers=headers_a,
        )
        assert add_m.status_code == 200

        shared_res = client.post(
            "/api/repository/create",
            json={
                "project_name": "team-api",
                "description": "Shared FastAPI API",
                "project_type": "python_fastapi",
                "organization_id": org_id,
            },
            headers=headers_a,
        )
        assert shared_res.status_code == 201
        shared_repo = shared_res.json()["repository_id"]

        # Both Alice and Bob can list & chat on shared_repo, while chat histories stay isolated per user!
        assert any(r["repository_id"] == shared_repo for r in client.get("/api/repository", headers=headers_b).json())
        client.post("/api/ai/chat", json={"prompt": "Alice question", "repository_id": shared_repo, "mode": "analyze"}, headers=headers_a)
        client.post("/api/ai/chat", json={"prompt": "Bob question", "repository_id": shared_repo, "mode": "analyze"}, headers=headers_b)

        hist_a = client.get(f"/api/ai/history/{shared_repo}", headers=headers_a).json()
        hist_b = client.get(f"/api/ai/history/{shared_repo}", headers=headers_b).json()
        assert any("Alice question" in m["text"] for m in hist_a)
        assert all("Bob question" not in m["text"] for m in hist_a)
        assert any("Bob question" in m["text"] for m in hist_b)
        assert all("Alice question" not in m["text"] for m in hist_b)

        # Workspace deletion removes repo and prevents stale listing
        del_b = client.delete(f"/api/repository/{repo_b}", headers=headers_b)
        assert del_b.status_code == 200
        assert not (tmp_path / repo_b).exists()
        assert client.get(f"/api/repository/{repo_b}", headers=headers_b).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_analysis_only_execution_avoids_patch_generation_and_concurrent_projects_run_safely(tmp_path: Path):
    """Analysis-only plans complete without patch generation; concurrent executions across repos stay isolated; task retries recover."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="", EXECUTION_MAX_WORKERS=4)
    supervisor = SupervisorAgent(
        settings=test_settings,
        llm_service=LLMService(settings=test_settings),
        code_indexer=CodeIndexer(settings=test_settings),
    )

    repo_svc = RepositoryService(settings=test_settings, llm_service=LLMService(settings=test_settings))
    zip_one = _make_zip_bytes({"app.py": "def hello():\n    return 'one'\n", "README.md": "# Repo One\n"})
    zip_two = _make_zip_bytes({"mod_a.py": "def a():\n    return 1\n", "mod_b.py": "def b():\n    return 2\n"})
    repo1 = repo_svc.process_zip_upload("repo_one.zip", zip_one)["repository_id"]
    repo2 = repo_svc.process_zip_upload("repo_two.zip", zip_two)["repository_id"]
    CodeIndexer(settings=test_settings).index_repository(repo1, force_reindex=True)
    CodeIndexer(settings=test_settings).index_repository(repo2, force_reindex=True)

    # 1. Analysis-only plan executes cleanly without calling CodeGenerationAgent (no zero-actionable-changes error)
    analysis_plan = supervisor.create_plan(
        repository_id=repo1,
        planning_request=PlanningRequest(request="Analyze the complete repository architecture and audit security"),
    )
    assert analysis_plan.classification.request_type == "ANALYSIS"
    supervisor.approve_plan(repo1, analysis_plan.plan_id)

    mock_gen = MagicMock(spec=CodeGenerationAgent)
    mock_gen.generate_changes.side_effect = AssertionError("Analysis-only tasks must never call patch generation!")
    executor = CodeExecutorAgent(
        settings=test_settings,
        supervisor=supervisor,
        code_gen_agent=mock_gen,
    )
    analysis_exec = executor.execute_plan(
        repository_id=repo1,
        plan_id=analysis_plan.plan_id,
        execution_request=ExecutionRequest(confirm_execution=True),
    )
    assert analysis_exec.status == ExecutionStatus.COMPLETED
    assert analysis_exec.failed_tasks == 0
    assert analysis_exec.files_created == [] and analysis_exec.files_modified == []
    assert mock_gen.generate_changes.call_count == 0

    # 2. Implementation plan with retry recovery & concurrent execution across different repos
    mock_llm = MagicMock(spec=LLMService)
    retry_attempts = {"TASK-RETRY": 0}

    def _llm_side_effect(prompt, system_prompt="", **kwargs):
        if "Task: TASK-A " in prompt:
            return json.dumps([{
                "task_id": "TASK-A",
                "change_type": "CREATE",
                "target_file": "out_a.py",
                "unified_diff": "",
                "new_content": "VAL_A = 10\n",
                "explanation": "Create out_a",
                "expected_result": "done",
                "validation_notes": [],
            }])
        if "Task: TASK-RETRY " in prompt:
            retry_attempts["TASK-RETRY"] += 1
            if retry_attempts["TASK-RETRY"] == 1:
                return "[]"  # First attempt returns zero actionable changes -> automatic retry!
            return json.dumps([{
                "task_id": "TASK-RETRY",
                "change_type": "CREATE",
                "target_file": "out_retry.py",
                "unified_diff": "",
                "new_content": "VAL_RETRY = 42\n",
                "explanation": "Recovered on retry",
                "expected_result": "done",
                "validation_notes": [],
            }])
        return json.dumps([{
            "task_id": "TASK-DEV",
            "change_type": "CREATE",
            "target_file": "extra.py",
            "unified_diff": "",
            "new_content": "EXTRA = True\n",
            "explanation": "Create extra",
            "expected_result": "done",
            "validation_notes": [],
        }])

    mock_llm.generate_response.side_effect = _llm_side_effect
    real_gen = CodeGenerationAgent(settings=test_settings, llm_service=mock_llm)
    real_executor = CodeExecutorAgent(
        settings=test_settings,
        supervisor=supervisor,
        code_gen_agent=real_gen,
    )

    # Custom parallel stage plan on repo2 (TASK-A and TASK-RETRY run in the same stage!)
    from app.schemas.planning_schema import PlannedTask

    p2 = supervisor.create_plan(repo2, PlanningRequest(request="Add feature outputs"))
    p2.tasks = [
        PlannedTask(task_id="TASK-A", title="Create out_a", description="Create out_a", assigned_agent="Developer Agent", target_files=["out_a.py"], dependencies=[], expected_outcome="ok"),
        PlannedTask(task_id="TASK-RETRY", title="Create out_retry", description="Create out_retry", assigned_agent="Developer Agent", target_files=["out_retry.py"], dependencies=[], expected_outcome="ok"),
    ]
    p2.execution_order = [["TASK-A", "TASK-RETRY"]]
    p2.approval_status = "APPROVED"
    supervisor._save_plan(repo2, p2)

    p1_impl = supervisor.create_plan(repo1, PlanningRequest(request="Add helper file"))
    p1_impl.tasks = [
        PlannedTask(task_id="TASK-DEV", title="Create extra", description="Create extra", assigned_agent="Developer Agent", target_files=["extra.py"], dependencies=[], expected_outcome="ok"),
    ]
    p1_impl.execution_order = [["TASK-DEV"]]
    p1_impl.approval_status = "APPROVED"
    supervisor._save_plan(repo1, p1_impl)

    # Execute repo1 and repo2 concurrently on separate worker threads
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(
            real_executor.execute_plan,
            repo1,
            p1_impl.plan_id,
            ExecutionRequest(confirm_execution=True),
        )
        f2 = pool.submit(
            real_executor.execute_plan,
            repo2,
            p2.plan_id,
            ExecutionRequest(confirm_execution=True),
        )
        res1 = f1.result(timeout=15)
        res2 = f2.result(timeout=15)

    assert res1.status == ExecutionStatus.COMPLETED
    assert res1.files_created == ["extra.py"]
    assert res2.status == ExecutionStatus.COMPLETED
    assert sorted(res2.files_created) == ["out_a.py", "out_retry.py"]
    assert retry_attempts["TASK-RETRY"] == 2
    assert not (tmp_path / repo1 / "out_a.py").exists()
    assert not (tmp_path / repo2 / "extra.py").exists()


def test_concurrent_indexing_same_and_multiple_repositories(tmp_path: Path):
    """Concurrent indexing of the same or different repos never corrupts JSON artifacts."""
    settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    svc = RepositoryService(settings=settings, llm_service=LLMService(settings=settings))
    indexer = CodeIndexer(settings=settings)
    repos = [
        svc.process_zip_upload(f"p{i}.zip", _make_zip_bytes({"main.py": f"def f{i}(): return {i}\n"}))["repository_id"]
        for i in range(4)
    ]
    targets = repos + [repos[0], repos[1]]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda rid: indexer.index_repository(rid, force_reindex=True), targets))
    assert all(r.total_files_indexed == 1 for r in results)
