"""Regression and cross-stack execution engine tests for DevPilot AI bug fixes.

Covers all Phase 7 scenarios (1-15) and Phase 8 real-world stack workflows without
modifying source files on read-only tasks or relying on hardcoded project paths.
"""

import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.agents.code_executor_agent import CodeExecutorAgent
from app.agents.code_generation_agent import CodeGenerationAgent
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.task_router import TaskRouter
from app.core.config import Settings, get_settings
from app.main import app
from app.schemas.execution_schema import ExecutionRequest, ExecutionStatus, TaskExecutionStatus
from app.schemas.planning_schema import PlannedTask, PlanningRequest
from app.services.code_indexer import CodeIndexer
from app.services.llm_service import LLMService
from app.services.repository_service import RepositoryService


def _zip_from_dict(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _snapshot_tree(root: Path) -> dict[str, str]:
    ignore = {"executions", "plans", "validations", "_rollback", "devpilot_analysis.json", "code_index.json", "symbols.json", "dependency_graph.json"}
    snap: dict[str, str] = {}
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(seg in ignore for seg in rel.split("/")):
            continue
        snap[rel] = p.read_text(encoding="utf-8", errors="replace")
    return snap


def test_task_router_reclassifies_mislabeled_analysis_tasks():
    """Even if an LLM labels 'Inspect Repository Structure' as 'Developer Agent', TaskRouter routes it as ANALYSIS."""
    router = TaskRouter()
    t = PlannedTask(
        task_id="TASK-01",
        title="Inspect Repository Structure",
        description="List workspace files and read README.md to understand project layout.",
        assigned_agent="Developer Agent",
        target_files=["README.md"],
        dependencies=[],
        expected_outcome="Overview of repository structure",
    )
    assigned = router.assign_agent(t)
    assert t.task_type == "ANALYSIS"
    assert assigned == "Code Analyst"


def test_read_only_analysis_tasks_never_call_patch_generation(tmp_path: Path):
    """Tasks 1-6 (listing, README, backend/frontend architecture, APIs, DB models) run via tools and return COMPLETED."""
    settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="gsk_mock_key_1234567890")
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = settings

    # LLM Planner intentionally emits a mixed/mislabeled TASK-01 ('Developer Agent') + analysis tasks!
    def _planner_side_effect(prompt, system_prompt="", **kwargs):
        return json.dumps([
            {
                "task_id": "TASK-01",
                "title": "Inspect Repository Structure",
                "description": "List files and read README.md without editing anything.",
                "assigned_agent": "Developer Agent",
                "target_files": ["README.md"],
                "dependencies": [],
                "expected_outcome": "File inventory",
            },
            {
                "task_id": "TASK-02",
                "title": "Analyze Backend Architecture and APIs",
                "description": "Inspect FastAPI endpoints and SQLAlchemy models.",
                "task_type": "ANALYSIS",
                "assigned_agent": "Code Analyst",
                "target_files": ["backend/main.py"],
                "dependencies": [],
                "expected_outcome": "Backend API & DB report",
            },
            {
                "task_id": "TASK-03",
                "title": "Analyze Frontend Architecture",
                "description": "Inspect React UI components and dependencies.",
                "task_type": "ANALYSIS",
                "assigned_agent": "Code Analyst",
                "target_files": ["frontend/src/App.tsx"],
                "dependencies": [],
                "expected_outcome": "Frontend summary",
            },
        ])

    mock_llm.generate_response.side_effect = _planner_side_effect

    # Track real tool-loop messages & tool_calls for TASK-01..03
    def _chat_completion_side_effect(messages, tools=None, **kwargs):
        has_tool_reply = any(m.get("role") == "tool" for m in messages)
        if not has_tool_reply and tools:
            return SimpleNamespace(
                content="",
                tool_calls=[
                    SimpleNamespace(
                        id="tc_1",
                        function=SimpleNamespace(name="inspect_api", arguments="{}"),
                    ),
                    SimpleNamespace(
                        id="tc_2",
                        function=SimpleNamespace(name="inspect_database", arguments="{}"),
                    ),
                ],
            )
        assert has_tool_reply  # Tool outputs genuinely reached the LLM!
        return SimpleNamespace(
            content="Grounded analysis: verified `/api/health` and `Item` model from workspace tools.",
            tool_calls=[],
        )

    mock_llm.generate_chat_completion.side_effect = _chat_completion_side_effect

    svc = RepositoryService(settings=settings, llm_service=mock_llm)
    zbytes = _zip_from_dict({
        "README.md": "# Portal App\nMulti-stack sample.\n",
        "backend/requirements.txt": "fastapi\nsqlalchemy\npytest\n",
        "backend/main.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/api/health')\ndef health(): return {'ok': True}\n",
        "backend/models.py": "class Item(Base):\n    __tablename__ = 'items'\n",
        "frontend/package.json": json.dumps({"dependencies": {"react": "^18.0.0"}}),
        "frontend/src/App.tsx": "export function App() { return null }\n",
    })
    repo_id = svc.process_zip_upload("portal.zip", zbytes)["repository_id"]
    CodeIndexer(settings=settings).index_repository(repo_id, force_reindex=True)

    supervisor = SupervisorAgent(settings=settings, llm_service=mock_llm, code_indexer=CodeIndexer(settings=settings))
    plan = supervisor.create_plan(repo_id, PlanningRequest(request="Analyze the complete repository architecture"))
    assert plan.classification.request_type == "ANALYSIS"
    supervisor.approve_plan(repo_id, plan.plan_id)

    mock_gen = MagicMock(spec=CodeGenerationAgent)
    mock_gen.llm_service = mock_llm
    mock_gen.generate_changes.side_effect = AssertionError("Analysis tasks must NEVER call CodeGenerationAgent.generate_changes!")

    executor = CodeExecutorAgent(settings=settings, supervisor=supervisor, code_gen_agent=mock_gen)
    before_snap = _snapshot_tree(tmp_path / repo_id)
    result = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))
    after_snap = _snapshot_tree(tmp_path / repo_id)

    assert result.status == ExecutionStatus.COMPLETED
    assert result.completed_tasks == 3
    assert result.failed_tasks == 0
    assert result.files_created == [] and result.files_modified == [] and result.files_deleted == []
    assert before_snap == after_snap
    for task_res in result.task_results:
        assert task_res.status == TaskExecutionStatus.COMPLETED
        assert task_res.task_type == "ANALYSIS"
        assert task_res.output_summary and "/api/health" in task_res.output_summary
        assert len(task_res.accessed_files) > 0
        tool_names = {t["tool"] for t in task_res.tools_used}
        assert {"list_files", "inspect_project", "inspect_api", "inspect_database"}.issubset(tool_names)


def test_documentation_and_implementation_outcomes_and_error_diagnostics(tmp_path: Path):
    """Verify NO_CHANGES_REQUIRED, empty/malformed LLM errors, documentation output, genuine edits, and partial failure."""
    settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    svc = RepositoryService(settings=settings, llm_service=LLMService(settings=settings))
    zbytes = _zip_from_dict({
        "README.md": "# Lib\n",
        "calc.py": "def add(a, b):\n    return a + b\n",
    })
    repo_id = svc.process_zip_upload("lib.zip", zbytes)["repository_id"]
    CodeIndexer(settings=settings).index_repository(repo_id, force_reindex=True)

    supervisor = SupervisorAgent(settings=settings, llm_service=LLMService(settings=settings), code_indexer=CodeIndexer(settings=settings))

    # 1. Documentation plan produces completed doc task with zero source edits
    doc_plan = supervisor.create_plan(repo_id, PlanningRequest(request="Generate documentation for README"))
    supervisor.approve_plan(repo_id, doc_plan.plan_id)
    ex_doc = CodeExecutorAgent(settings=settings, supervisor=supervisor, code_gen_agent=CodeGenerationAgent(settings=settings, llm_service=LLMService(settings=settings)))
    doc_res = ex_doc.execute_plan(repo_id, doc_plan.plan_id, ExecutionRequest(confirm_execution=True))
    assert doc_res.status == ExecutionStatus.COMPLETED
    assert doc_res.files_modified == []
    assert any(r.task_type == "DOCUMENTATION" and r.status == TaskExecutionStatus.COMPLETED for r in doc_res.task_results)

    # 2. Mixed Implementation: NO_CHANGES_REQUIRED, Genuine Edit, Empty LLM, Malformed JSON, and independent survival
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = settings

    def _gen_responses(prompt, system_prompt="", **kwargs):
        if "Task: T_NOOP " in prompt:
            return json.dumps([{"no_changes_required": True, "reason": "add() already exists and meets spec."}])
        if "Task: T_EDIT " in prompt:
            return json.dumps([{
                "task_id": "T_EDIT",
                "change_type": "CREATE",
                "target_file": "sub.py",
                "unified_diff": "",
                "new_content": "def sub(a, b):\n    return a - b\n",
                "explanation": "Add sub",
                "expected_result": "sub.py created",
                "validation_notes": [],
            }])
        if "Task: T_EMPTY " in prompt:
            return "   "
        if "Task: T_MALFORMED " in prompt:
            return "{not valid json array"
        return "[]"

    mock_llm.generate_response.side_effect = _gen_responses
    gen = CodeGenerationAgent(settings=settings, llm_service=mock_llm)
    executor = CodeExecutorAgent(settings=settings, supervisor=supervisor, code_gen_agent=gen)

    plan = supervisor.create_plan(repo_id, PlanningRequest(request="Implement math helpers"))
    plan.tasks = [
        PlannedTask(task_id="T_NOOP", title="Verify add helper", description="Check add", assigned_agent="Developer Agent", task_type="IMPLEMENTATION", target_files=["calc.py"], dependencies=[], expected_outcome="ok"),
        PlannedTask(task_id="T_EDIT", title="Add sub helper", description="Create sub", assigned_agent="Developer Agent", task_type="IMPLEMENTATION", target_files=["sub.py"], dependencies=[], expected_outcome="ok"),
        PlannedTask(task_id="T_EMPTY", title="Empty LLM test", description="Create x", assigned_agent="Developer Agent", task_type="IMPLEMENTATION", target_files=["x.py"], dependencies=[], expected_outcome="ok"),
        PlannedTask(task_id="T_MALFORMED", title="Malformed JSON test", description="Create y", assigned_agent="Developer Agent", task_type="IMPLEMENTATION", target_files=["y.py"], dependencies=[], expected_outcome="ok"),
        PlannedTask(task_id="T_BLOCKED_AFTER_EMPTY", title="Followup", description="Uses x", assigned_agent="Developer Agent", task_type="IMPLEMENTATION", target_files=["z.py"], dependencies=["T_EMPTY"], expected_outcome="ok"),
    ]
    plan.execution_order = [["T_NOOP", "T_EDIT", "T_EMPTY", "T_MALFORMED"], ["T_BLOCKED_AFTER_EMPTY"]]
    plan.approval_status = "APPROVED"
    supervisor._save_plan(repo_id, plan)

    exec_res = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))
    assert exec_res.status == ExecutionStatus.PARTIALLY_COMPLETED
    by_id = {r.task_id: r for r in exec_res.task_results}
    assert by_id["T_NOOP"].status == TaskExecutionStatus.NO_CHANGES_REQUIRED
    assert "already exists" in (by_id["T_NOOP"].output_summary or "")
    assert by_id["T_EDIT"].status == TaskExecutionStatus.COMPLETED
    assert exec_res.files_created == ["sub.py"]
    assert by_id["T_EMPTY"].status == TaskExecutionStatus.FAILED and "Empty LLM response" in (by_id["T_EMPTY"].error_message or "")
    assert by_id["T_MALFORMED"].status == TaskExecutionStatus.FAILED and "Malformed LLM response" in (by_id["T_MALFORMED"].error_message or "")
    assert by_id["T_BLOCKED_AFTER_EMPTY"].status == TaskExecutionStatus.SKIPPED


def test_missing_unauthorized_concurrency_and_execution_history_via_api(tmp_path: Path):
    """Test missing repo, unauthorized user, concurrent multi-project execution, and GET execution history."""
    test_settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    try:
        reg_a = client.post("/api/auth/register", json={"email": "u1@example.com", "username": "U1", "password": "Password123!"})
        reg_b = client.post("/api/auth/register", json={"email": "u2@example.com", "username": "U2", "password": "Password123!"})
        h_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
        h_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

        # Create 2 projects for User 1
        r1 = client.post("/api/repository/create", json={"project_name": "proj-one", "description": "FastAPI app", "project_type": "python_fastapi"}, headers=h_a).json()["repository_id"]
        r2 = client.post("/api/repository/create", json={"project_name": "proj-two", "description": "Go app", "project_type": "auto"}, headers=h_a).json()["repository_id"]

        p1 = client.post(f"/api/planning/{r1}/plan", json={"request": "Analyze repository files and APIs"}, headers=h_a).json()["plan_id"]
        p2 = client.post(f"/api/planning/{r2}/plan", json={"request": "Inspect repository files"}, headers=h_a).json()["plan_id"]
        assert client.post(f"/api/planning/{r1}/plan/{p1}/approve", headers=h_a).status_code == 200
        assert client.post(f"/api/planning/{r2}/plan/{p2}/approve", headers=h_a).status_code == 200

        # Missing repository -> 404
        assert client.post("/api/execution/00000000-0000-4000-8000-000000000000/plan/p/execute", json={"confirm_execution": True}, headers=h_a).status_code == 404
        # Unauthorized user -> 403
        assert client.post(f"/api/execution/{r1}/plan/{p1}/execute", json={"confirm_execution": True}, headers=h_b).status_code == 403

        # Concurrent independent executions across r1 and r2
        def _exec(rid, pid):
            return client.post(f"/api/execution/{rid}/plan/{pid}/execute", json={"confirm_execution": True}, headers=h_a)

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_1, res_2 = list(pool.map(lambda args: _exec(*args), [(r1, p1), (r2, p2)]))

        assert res_1.status_code == 202 and res_1.json()["status"] == "COMPLETED"
        assert res_2.status_code == 202 and res_2.json()["status"] == "COMPLETED"

        # Execution history endpoint returns recorded runs
        hist = client.get(f"/api/execution/{r1}/history", headers=h_a)
        assert hist.status_code == 200
        assert len(hist.json()) == 1
        assert hist.json()[0]["status"] == "COMPLETED"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "stack_name,files,expected_api_substr",
    [
        (
            "react-fastapi",
            {
                "README.md": "# React FastAPI\nFullstack sample.\n",
                "backend/requirements.txt": "fastapi\nsqlalchemy\npytest\n",
                "backend/app/main.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/api/users')\ndef users(): return []\n",
                "frontend/package.json": json.dumps({"dependencies": {"react": "^18.0.0"}}),
                "frontend/src/App.tsx": "export function App() { return null }\n",
            },
            "/api/users",
        ),
        (
            "nextjs-node",
            {
                "README.md": "# NextJS Node\nServerless & Express.\n",
                "package.json": json.dumps({"dependencies": {"next": "14.2.0", "express": "^4.19.0"}}),
                "server.js": "const express = require('express'); const app = express(); app.get('/api/status', () => {});\n",
                "src/app/api/orders/route.ts": "export async function GET() { return new Response('ok') }\n",
            },
            "/api/status",
        ),
        (
            "django",
            {
                "README.md": "# Django App\nORM & URLs.\n",
                "requirements.txt": "Django==5.0\n",
                "manage.py": "import django\n",
                "blog/urls.py": "from django.urls import path\nurlpatterns = [path('posts/', lambda r: None)]\n",
                "blog/models.py": "from django.db import models\nclass Post(models.Model):\n    pass\n",
            },
            "/posts/",
        ),
        (
            "spring-boot",
            {
                "README.md": "# Spring Boot\nREST microservice.\n",
                "pom.xml": "<project><dependencies><dependency><artifactId>spring-boot-starter-web</artifactId></dependency></dependencies></project>\n",
                "src/main/java/com/app/HelloController.java": "@RestController\n@RequestMapping(\"/api\")\npublic class HelloController { @GetMapping(\"/hello\") public String hi(){ return \"hi\"; } }\n",
            },
            "/api/hello",
        ),
        (
            "python-only",
            {
                "README.md": "# Pure Python Tool\nCLI utility.\n",
                "pyproject.toml": "[project]\nname='pytool'\n[tool.pytest.ini_options]\ntestpaths=['tests']\n",
                "tool.py": "def run(): return True\n",
                "tests/test_tool.py": "def test_run(): assert True\n",
            },
            "",
        ),
        (
            "go",
            {
                "README.md": "# Go Service\nHTTP health.\n",
                "go.mod": "module example/svc\ngo 1.22\nrequire github.com/gin-gonic/gin v1.10.0\n",
                "main.go": "package main\nfunc routes(r any) { r.GET(\"/ping\", nil) }\n",
                "main_test.go": "package main\nimport \"testing\"\nfunc TestPing(t *testing.T) {}\n",
            },
            "/ping",
        ),
    ],
)
def test_phase8_cross_stack_import_index_and_readonly_analysis_execution(
    tmp_path: Path,
    stack_name: str,
    files: dict[str, str],
    expected_api_substr: str,
):
    """Phase 8: Import, index, list files, read README, identify architecture/APIs, generate report, verify zero mutations."""
    settings = Settings(WORKSPACE_DIR=tmp_path, GROQ_API_KEY="")
    svc = RepositoryService(settings=settings, llm_service=LLMService(settings=settings))
    indexer = CodeIndexer(settings=settings)
    supervisor = SupervisorAgent(settings=settings, llm_service=LLMService(settings=settings), code_indexer=indexer)
    executor = CodeExecutorAgent(settings=settings, supervisor=supervisor, code_gen_agent=CodeGenerationAgent(settings=settings, llm_service=LLMService(settings=settings)))

    repo_id = svc.process_zip_upload(f"{stack_name}.zip", _zip_from_dict(files))["repository_id"]
    idx = indexer.index_repository(repo_id, force_reindex=True)
    assert idx.total_files_indexed == len(files)

    plan = supervisor.create_plan(repo_id, PlanningRequest(request="Inspect repository structure, read README, identify architecture and APIs, and generate analysis report"))
    assert plan.classification.request_type == "ANALYSIS"
    supervisor.approve_plan(repo_id, plan.plan_id)

    before = _snapshot_tree(tmp_path / repo_id)
    exec_res = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))
    after = _snapshot_tree(tmp_path / repo_id)

    assert exec_res.status == ExecutionStatus.COMPLETED
    assert exec_res.failed_tasks == 0
    assert exec_res.files_created == [] and exec_res.files_modified == [] and exec_res.files_deleted == []
    assert before == after

    all_accessed = {f for r in exec_res.task_results for f in r.accessed_files}
    assert any(f.lower() == "readme.md" for f in all_accessed)
    assert any(r.output_summary for r in exec_res.task_results)

    if expected_api_substr:
        from app.services.repository_context_engine import RepositoryContextEngine

        apis = RepositoryContextEngine(settings=settings, code_indexer=indexer).inspect_api(repo_id)["api_endpoints"]
        assert any(expected_api_substr in ep["path"] for ep in apis)
