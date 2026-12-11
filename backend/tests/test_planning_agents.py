"""Automated Test Suite for Day 4 Supervisor & Planning Multi-Agent System.

Covers:
1. Supervisor request validation
2. Request classification
3. Repository context retrieval
4. Code Analyst relevant-file extraction
5. Planning Agent task generation
6. Task dependency validation
7. Task Router assignment and execution staging
8. Risk Analyzer severity classification
9. Structured execution plan generation
10. Invalid repository handling (404)
11. Missing code index handling
12. Groq API failure handling / fallback
13. Plan retrieval (GET /plan/{id})
14. Plan approval (POST /plan/{id}/approve)
15. Approval does not execute code modifications
"""

import json
import shutil
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from app.agents.code_analyst_agent import CodeAnalystAgent
from app.agents.planning_agent import PlanningAgent
from app.agents.risk_analyzer import RiskAnalyzer
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.task_router import TaskRouter
from app.core.config import get_settings
from app.main import app
from app.schemas.code_intelligence_schema import (
    CodebaseIndexResponse,
    DependencyGraphResponse,
    FileIndexResponse,
    SymbolItem,
    SymbolResponse,
)
from app.schemas.planning_schema import (
    CodeAnalysisResult,
    PlannedTask,
    PlanningRequest,
    RepositoryContext,
)
from app.services.code_indexer import CodeIndexer
from app.services.llm_service import LLMService, LLMServiceException, get_llm_service


@pytest.fixture(autouse=True)
def _mock_external_groq_in_planning_unit_tests():
    """Keep planning regression tests deterministic and isolated from external Groq API."""
    with patch(
        "app.services.llm_service.LLMService.generate_response",
        side_effect=LLMServiceException("Mocked offline Groq for deterministic planning tests"),
    ):
        yield


@pytest.fixture
def mock_repo_workspace():
    """Create a temporary repository workspace with sample files and Day 3 indexes."""
    settings = get_settings()
    repo_id = str(uuid.uuid4())
    repo_dir = Path(settings.WORKSPACE_DIR) / repo_id
    repo_dir.mkdir(parents=True, exist_ok=True)

    # Sample source files
    (repo_dir / "app").mkdir(exist_ok=True)
    (repo_dir / "app" / "core").mkdir(exist_ok=True)

    main_py = (repo_dir / "app" / "main.py")
    main_py.write_text(
        "import os\nfrom app.core.config import Settings\ndef create_app(): return Settings()\n"
    )

    config_py = (repo_dir / "app" / "core" / "config.py")
    config_py.write_text(
        "class Settings:\n    def __init__(self):\n        self.APP_NAME = 'TestApp'\n"
    )

    req_txt = (repo_dir / "requirements.txt")
    req_txt.write_text("fastapi>=0.100.0\nuvicorn>=0.20.0\n")

    # Index the repository to generate Day 3 code intelligence
    indexer = CodeIndexer(settings)
    indexer.index_repository(repo_id)

    yield repo_id, repo_dir

    # Cleanup
    shutil.rmtree(repo_dir, ignore_errors=True)


# --- 1. Supervisor Request Validation ---
def test_supervisor_request_validation():
    supervisor = SupervisorAgent()
    with pytest.raises(ValueError):
        supervisor.create_plan(
            repository_id="fake-id",
            planning_request=PlanningRequest(request="   "),
        )
    with pytest.raises(ValueError):
        supervisor.create_plan(
            repository_id="fake-id",
            planning_request=PlanningRequest(request="ab"),
        )


# --- 2. Request Classification ---
def test_request_classification():
    supervisor = SupervisorAgent()

    c1 = supervisor.classify_request("Add JWT authentication and login endpoints")
    assert c1.request_type == "AUTHENTICATION"
    assert "auth" in c1.target_components

    c2 = supervisor.classify_request("Fix null pointer exception during user creation")
    assert c2.request_type == "BUG_FIX"

    c3 = supervisor.classify_request("Add PostgreSQL database models and migrations")
    assert c3.request_type == "DATABASE"

    c4 = supervisor.classify_request("Refactor monolithic helper file into modular classes")
    assert c4.request_type == "REFACTORING"

    c5 = supervisor.classify_request("Optimize response caching to reduce query latency")
    assert c5.request_type == "PERFORMANCE"

    c6 = supervisor.classify_request("Create a new analytics reporting endpoint")
    assert c6.request_type == "FEATURE_ADDITION"


# --- 3. Repository Context Retrieval ---
def test_repository_context_retrieval(mock_repo_workspace):
    repo_id, _ = mock_repo_workspace
    supervisor = SupervisorAgent()

    ctx = supervisor.retrieve_repository_context(repo_id)
    assert ctx.repository_id == repo_id
    assert ctx.total_files >= 2
    assert "Python" in ctx.languages
    assert any("main.py" in f for f in ctx.indexed_files)
    assert any("config.py" in f for f in ctx.indexed_files)


# --- 4. Code Analyst Relevant-File Extraction ---
def test_code_analyst_relevant_file_extraction(mock_repo_workspace):
    repo_id, _ = mock_repo_workspace
    analyst = CodeAnalystAgent()
    indexer = CodeIndexer()

    code_index = indexer.get_index(repo_id)
    symbols = indexer.get_symbols(repo_id)
    deps = indexer.get_dependencies(repo_id)

    ctx = RepositoryContext(
        repository_id=repo_id,
        repository_name=code_index.repository_name,
        languages=code_index.indexed_languages,
        total_files=code_index.total_files_indexed,
        indexed_files=[f.file_path for f in code_index.files],
        high_centrality_files=["app/core/config.py"],
    )

    res = analyst.analyze(
        user_request="Add JWT authentication settings to config",
        repo_context=ctx,
        code_index=code_index,
        symbols=symbols,
        dependencies=deps,
    )

    assert any("config.py" in f for f in res.relevant_files)
    assert len(res.potential_changes) > 0
    assert "Settings" in " ".join(res.relevant_symbols)


# --- 5. Planning Agent Task Generation ---
def test_planning_agent_task_generation(mock_repo_workspace):
    repo_id, _ = mock_repo_workspace
    planner = PlanningAgent()
    indexer = CodeIndexer()

    code_index = indexer.get_index(repo_id)
    ctx = RepositoryContext(
        repository_id=repo_id,
        repository_name=code_index.repository_name,
        languages=code_index.indexed_languages,
        total_files=code_index.total_files_indexed,
        indexed_files=[f.file_path for f in code_index.files],
    )
    analysis = CodeAnalysisResult(
        relevant_files=["app/core/config.py", "app/main.py"],
        relevant_symbols=["Settings"],
        existing_architecture="FastAPI service",
        potential_changes=["Update config"],
        technical_observations=["Use Pydantic"],
    )

    tasks = planner.generate_plan(
        user_request="Add JWT authentication to FastAPI service",
        constraints=["Use PyJWT"],
        repo_context=ctx,
        analysis_result=analysis,
    )

    assert len(tasks) >= 4
    task_ids = [t.task_id for t in tasks]
    assert "TASK-01" in task_ids
    assert tasks[0].assigned_agent in ["Code Analyst", "Developer Agent"]
    assert len(tasks[0].validation_criteria) > 0

    # Test deterministic task generator directly: test authoring -> Developer Agent, test execution -> Testing Agent
    det_tasks = planner._generate_deterministic_tasks("Add JWT authentication", ctx, analysis)
    assert len(det_tasks) >= 6
    assert det_tasks[0].assigned_agent == "Code Analyst"
    author_tasks = [t for t in det_tasks if "Author" in t.title]
    exec_test_tasks = [t for t in det_tasks if t.assigned_agent == "Testing Agent"]
    assert author_tasks and all(t.assigned_agent == "Developer Agent" for t in author_tasks)
    assert exec_test_tasks and all(
        any(a.task_id in t.dependencies for a in author_tasks) for t in exec_test_tasks
    )

    generic_tasks = planner._generate_deterministic_tasks("Refactor calculator helpers", ctx, analysis)
    gen_author = [t for t in generic_tasks if "tests/test_feature.py" in t.target_files and t.assigned_agent == "Developer Agent"]
    gen_exec = [t for t in generic_tasks if t.assigned_agent == "Testing Agent"]
    assert len(gen_author) == 1
    assert len(gen_exec) == 1
    assert gen_author[0].task_id in gen_exec[0].dependencies


# --- 6. Task Dependency Validation ---
def test_task_dependency_validation():
    router = TaskRouter()

    # Invalid prerequisite task ID
    invalid_tasks = [
        PlannedTask(
            task_id="TASK-01",
            title="Step 1",
            description="desc",
            assigned_agent="Developer Agent",
            expected_outcome="done",
            dependencies=["TASK-99"],  # Does not exist
        )
    ]
    with pytest.raises(ValueError) as exc:
        router.validate_and_stage_tasks(invalid_tasks)
    assert "non-existent" in str(exc.value)

    # Circular task dependency
    circular_tasks = [
        PlannedTask(
            task_id="TASK-01",
            title="Step 1",
            description="desc",
            assigned_agent="Developer Agent",
            expected_outcome="done",
            dependencies=["TASK-02"],
        ),
        PlannedTask(
            task_id="TASK-02",
            title="Step 2",
            description="desc",
            assigned_agent="Developer Agent",
            expected_outcome="done",
            dependencies=["TASK-01"],
        ),
    ]
    with pytest.raises(ValueError) as exc:
        router.validate_and_stage_tasks(circular_tasks)
    assert "Circular dependency" in str(exc.value)

    # Self-dependency
    self_dep_tasks = [
        PlannedTask(
            task_id="TASK-01",
            title="Self step",
            description="desc",
            assigned_agent="Developer Agent",
            expected_outcome="done",
            dependencies=["TASK-01"],
        )
    ]
    with pytest.raises(ValueError, match="depend on itself"):
        router.validate_and_stage_tasks(self_dep_tasks)

    # Duplicate task_id
    dup_tasks = [
        PlannedTask(
            task_id="TASK-01",
            title="First",
            description="desc",
            assigned_agent="Developer Agent",
            expected_outcome="done",
            dependencies=[],
        ),
        PlannedTask(
            task_id="TASK-01",
            title="Duplicate",
            description="desc",
            assigned_agent="Developer Agent",
            expected_outcome="done",
            dependencies=[],
        ),
    ]
    with pytest.raises(ValueError, match="Duplicate task_id"):
        router.validate_and_stage_tasks(dup_tasks)


# --- 7. Task Router Assignment and Staging ---
def test_task_router_assignment():
    router = TaskRouter()

    t1 = PlannedTask(
        task_id="TASK-01",
        title="Inspect user modules",
        description="Scan existing user files",
        assigned_agent="",
        expected_outcome="done",
        dependencies=[],
    )
    t2 = PlannedTask(
        task_id="TASK-02",
        title="Implement JWT token generator",
        description="Write token creation functions",
        assigned_agent="",
        expected_outcome="done",
        dependencies=["TASK-01"],
    )
    t3 = PlannedTask(
        task_id="TASK-03",
        title="Write unit tests for authentication",
        description="Verify token expiration and 401 response",
        assigned_agent="",
        expected_outcome="done",
        dependencies=["TASK-02"],
    )

    tasks, stages = router.validate_and_stage_tasks([t1, t2, t3])

    assert tasks[0].assigned_agent == "Code Analyst"
    assert tasks[1].assigned_agent == "Developer Agent"
    assert tasks[2].assigned_agent == "Testing Agent"

    assert len(stages) == 3
    assert stages[0] == ["TASK-01"]
    assert stages[1] == ["TASK-02"]
    assert stages[2] == ["TASK-03"]


# --- 8. Risk Analyzer Severity Classification ---
def test_risk_analyzer_severity_classification():
    analyzer = RiskAnalyzer()

    ctx = RepositoryContext(
        repository_id="test-id",
        repository_name="test-repo",
        high_centrality_files=["app/core/config.py"],
    )
    analysis = CodeAnalysisResult(
        relevant_files=["app/core/config.py"],
        relevant_symbols=["Settings"],
        existing_architecture="Modular",
        potential_changes=["Update settings"],
        technical_observations=[],
    )
    deps = DependencyGraphResponse(
        repository_id="test-id",
        adjacency_list={"app/main.py": ["app/core/config.py"], "app/api.py": ["app/core/config.py"]},
        internal_dependencies_count=2,
    )

    risk_assessment = analyzer.analyze_risks(
        user_request="Add JWT authentication and secret keys",
        repo_context=ctx,
        analysis_result=analysis,
        dependencies=deps,
    )

    assert risk_assessment.overall_risk_level in ["HIGH", "CRITICAL"]
    categories = [r.category for r in risk_assessment.identified_risks]
    assert "SECURITY" in categories
    assert "BREAKING_CHANGE" in categories
    assert len(risk_assessment.testing_requirements) > 0


# --- 9. Structured Execution Plan Generation End-to-End ---
def test_structured_execution_plan_generation(mock_repo_workspace):
    repo_id, _ = mock_repo_workspace
    supervisor = SupervisorAgent()

    plan = supervisor.create_plan(
        repository_id=repo_id,
        planning_request=PlanningRequest(
            request="Add JWT authentication to FastAPI service",
            constraints=["Use existing config module"],
        ),
    )

    assert plan.plan_id is not None
    assert plan.repository_id == repo_id
    assert plan.classification.request_type == "AUTHENTICATION"
    assert len(plan.tasks) >= 4
    assert len(plan.execution_order) >= 1
    assert plan.risk_assessment.overall_risk_level in ["MEDIUM", "HIGH", "CRITICAL"]
    assert plan.approval_status == "PENDING_APPROVAL"


# --- 10. Invalid Repository Handling (404) ---
def test_invalid_repository_handling(client: TestClient):
    resp = client.post(
        "/api/planning/non-existent-repo-9999/plan",
        json={"request": "Add authentication"},
    )
    assert resp.status_code == 404
    assert "does not exist" in resp.json()["detail"].lower()


# --- 11. Missing Code Index Handling ---
def test_missing_code_index_handling(mock_repo_workspace):
    repo_id, repo_dir = mock_repo_workspace
    # Delete code_index.json to test on-demand index regeneration
    index_file = repo_dir / "code_index.json"
    if index_file.exists():
        index_file.unlink()

    supervisor = SupervisorAgent()
    plan = supervisor.create_plan(
        repository_id=repo_id,
        planning_request=PlanningRequest(request="Add login endpoints"),
    )
    assert plan is not None
    assert len(plan.tasks) > 0


# --- 12. Groq API Failure Handling / Fallback ---
def test_groq_api_failure_handling(mock_repo_workspace):
    repo_id, _ = mock_repo_workspace

    # Mock LLMService to simulate API failure
    failing_llm = MagicMock(spec=LLMService)
    failing_llm._settings = MagicMock()
    failing_llm._settings.is_groq_configured = True
    failing_llm.generate_response.side_effect = Exception("Groq upstream connection timeout")

    supervisor = SupervisorAgent(llm_service=failing_llm)
    plan = supervisor.create_plan(
        repository_id=repo_id,
        planning_request=PlanningRequest(request="Add JWT authentication"),
    )

    # Verify fallback planner produced valid plan without crashing
    assert plan is not None
    assert plan.approval_status == "PENDING_APPROVAL"
    assert len(plan.tasks) >= 4


# --- 13. Plan Retrieval (GET /plan/{id}) ---
def test_plan_retrieval(client: TestClient, mock_repo_workspace):
    repo_id, _ = mock_repo_workspace

    # 1. Create plan
    post_resp = client.post(
        f"/api/planning/{repo_id}/plan",
        json={"request": "Add database models"},
    )
    assert post_resp.status_code == 201
    plan_data = post_resp.json()
    plan_id = plan_data["plan_id"]

    # 2. Retrieve plan
    get_resp = client.get(f"/api/planning/{repo_id}/plan/{plan_id}")
    assert get_resp.status_code == 200
    retrieved = get_resp.json()
    assert retrieved["plan_id"] == plan_id
    assert retrieved["classification"]["request_type"] == "DATABASE"

    # 3. Non-existent plan returns 404
    missing_resp = client.get(f"/api/planning/{repo_id}/plan/fake-plan-uuid")
    assert missing_resp.status_code == 404


# --- 14. Plan Approval (POST /plan/{id}/approve) ---
def test_plan_approval(client: TestClient, mock_repo_workspace):
    repo_id, _ = mock_repo_workspace

    # 1. Create plan
    post_resp = client.post(
        f"/api/planning/{repo_id}/plan",
        json={"request": "Refactor utility module"},
    )
    plan_id = post_resp.json()["plan_id"]

    # 2. Approve plan
    approve_resp = client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve")
    assert approve_resp.status_code == 200
    appr_data = approve_resp.json()
    assert appr_data["plan_id"] == plan_id
    assert appr_data["status"] == "APPROVED"
    assert appr_data["approved_at"] is not None

    # 3. Retrieve plan to verify status is now APPROVED
    get_resp = client.get(f"/api/planning/{repo_id}/plan/{plan_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["approval_status"] == "APPROVED"


# --- 15. Approval Does Not Execute Code Modifications ---
def test_approval_does_not_execute_code_modifications(client: TestClient, mock_repo_workspace):
    repo_id, repo_dir = mock_repo_workspace

    # Record exact file states before plan and approval
    main_py = repo_dir / "app" / "main.py"
    config_py = repo_dir / "app" / "core" / "config.py"
    req_txt = repo_dir / "requirements.txt"

    main_before = main_py.read_text()
    config_before = config_py.read_text()
    req_before = req_txt.read_text()

    # Create plan
    post_resp = client.post(
        f"/api/planning/{repo_id}/plan",
        json={"request": "Add JWT authentication to FastAPI service"},
    )
    plan_id = post_resp.json()["plan_id"]

    # Approve plan
    client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve")

    # Assert source files remain 100% UNCHANGED (Strict Day 4 restriction!)
    assert main_py.read_text() == main_before
    assert config_py.read_text() == config_before
    assert req_txt.read_text() == req_before
