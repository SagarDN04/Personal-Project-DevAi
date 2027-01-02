"""Phase 7 regression suite for execution workspace lifecycle, pre-execution validation,
non-mutating task evidence, test framework detection, and quality gate reporting.

Uses temporary directories and isolated fixtures; never touches real user workspaces.
"""

import json
import os
import shutil
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.agents.code_executor_agent import CodeExecutorAgent, ExecutionError
from app.agents.code_generation_agent import CodeGenerationAgent
from app.agents.quality_gate import QualityGate
from app.agents.repository_tools import WorkspaceToolRegistry
from app.agents.supervisor_agent import SupervisorAgent
from app.agents.test_command_detector import TestCommandDetector
from app.agents.test_runner_agent import TestRunnerAgent
from app.core.config import Settings
from app.schemas.execution_schema import ExecutionRequest, ExecutionStatus, TaskExecutionStatus
from app.schemas.planning_schema import (
    ExecutionPlanResponse,
    PlannedTask,
    PlanningRequest,
    RequestClassification,
    RiskAssessment,
)
from app.schemas.validation_schema import (
    ParsedTestResult,
    QualityGateDecision,
    TestFramework,
)
from app.services.code_indexer import CodeIndexer
from app.services.llm_service import LLMService
from app.services.repository_context_engine import RepositoryContextEngine
from app.services.sandbox_manager import SandboxResult, SandboxUnavailableError


def _make_approved_analysis_plan(
    settings: Settings,
    repo_id: str,
    tasks: list[PlannedTask],
    *,
    user_request: str = "Analyze complete repository architecture",
    request_type: str = "ANALYSIS",
) -> ExecutionPlanResponse:
    mock_llm = MagicMock(spec=LLMService)
    supervisor = SupervisorAgent(settings=settings, llm_service=mock_llm)
    indexer = CodeIndexer(settings=settings)
    repo_idx = indexer.index_repository(repo_id)

    plan_id = str(uuid.uuid4())
    plan = ExecutionPlanResponse(
        plan_id=plan_id,
        repository_id=repo_id,
        user_request=user_request,
        classification=RequestClassification(
            request_type=request_type,
            summary=user_request,
            confidence=0.95,
        ),
        repository_analysis={
            "existing_architecture": "Indexed repository workspace",
            "total_files": repo_idx.total_files_indexed,
            "indexed_languages": repo_idx.indexed_languages,
            "file_paths": [f.file_path for f in repo_idx.files],
        },
        tasks=tasks,
        execution_order=[[t.task_id] for t in tasks],
        risk_assessment=RiskAssessment(overall_risk_level="LOW"),
        approval_status="APPROVED",
        created_at="2026-01-01T00:00:00+00:00",
        approved_at="2026-01-01T00:01:00+00:00",
    )
    supervisor._save_plan(repo_id, plan)
    return plan


def _build_executor(settings: Settings, *, test_runner: TestRunnerAgent | None = None) -> CodeExecutorAgent:
    mock_llm = MagicMock(spec=LLMService)
    mock_llm._settings = Settings(WORKSPACE_DIR=settings.WORKSPACE_DIR, GROQ_API_KEY="")
    supervisor = SupervisorAgent(settings=settings, llm_service=mock_llm)
    code_gen = CodeGenerationAgent(llm_service=mock_llm)
    runner = test_runner or TestRunnerAgent(settings=settings, llm_service=mock_llm)
    return CodeExecutorAgent(
        settings=settings,
        supervisor=supervisor,
        code_gen_agent=code_gen,
        test_runner=runner,
    )


# ---------------------------------------------------------------------------
# 1. Normal populated React/TypeScript repository
# ---------------------------------------------------------------------------


def test_populated_react_typescript_repository_execution_and_vitest_detection(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id / "web-portal"
    (repo_dir / "src" / "components").mkdir(parents=True)
    (repo_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "web-portal",
                "scripts": {"test": "vitest run"},
                "devDependencies": {"vitest": "^1.6.0", "react": "^18.2.0"},
            }
        ),
        encoding="utf-8",
    )
    (repo_dir / "src" / "App.tsx").write_text(
        "export function App() { return <div>DevPilot Portal</div> }\n",
        encoding="utf-8",
    )
    (repo_dir / "src" / "App.test.tsx").write_text(
        "import { App } from './App';\n", encoding="utf-8"
    )

    plan = _make_approved_analysis_plan(
        settings,
        repo_id,
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Inspect Frontend Architecture",
                description="Inspect React components and dependencies.",
                assigned_agent="Code Analyst",
                target_files=["web-portal/src/App.tsx", "web-portal/package.json"],
                expected_outcome="Verified frontend structure and dependencies.",
            )
        ],
    )
    executor = _build_executor(settings)
    res = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    assert res.status == ExecutionStatus.COMPLETED
    assert res.workspace_init_status == "INITIALIZED"
    assert res.files_discovered >= 3
    assert res.files_inspected >= 1
    assert res.files_created == []
    assert res.files_modified == []
    assert res.task_results[0].status == TaskExecutionStatus.COMPLETED
    assert len(res.task_results[0].accessed_files) >= 1

    detector = TestCommandDetector()
    fw, _cmd, root = detector.detect_with_root(tmp_path / repo_id / "executions" / res.execution_id)
    assert fw == TestFramework.VITEST
    assert root.name == "web-portal"


# ---------------------------------------------------------------------------
# 2. Normal populated Python/FastAPI repository
# ---------------------------------------------------------------------------


def test_populated_python_fastapi_repository_discovery_and_pytest_detection(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    (repo_dir / "app" / "api").mkdir(parents=True)
    (repo_dir / "tests").mkdir()
    (repo_dir / "requirements.txt").write_text("fastapi>=0.110.0\npytest>=8.0.0\n", encoding="utf-8")
    (repo_dir / "app" / "main.py").write_text(
        "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/health')\ndef health():\n    return {'ok': True}\n",
        encoding="utf-8",
    )
    (repo_dir / "tests" / "test_health.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )

    plan = _make_approved_analysis_plan(
        settings,
        repo_id,
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Analyze FastAPI Routes",
                description="Inspect backend API endpoints and requirements.",
                assigned_agent="Code Analyst",
                target_files=["app/main.py", "requirements.txt"],
                expected_outcome="Documented FastAPI routes and dependencies.",
            )
        ],
    )
    executor = _build_executor(settings)
    res = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    assert res.status == ExecutionStatus.COMPLETED
    assert res.files_discovered >= 3
    assert res.files_inspected >= 2
    assert "app/main.py" in res.task_results[0].accessed_files
    assert TestCommandDetector().detect(tmp_path / repo_id / "executions" / res.execution_id)[0] == TestFramework.PYTEST


# ---------------------------------------------------------------------------
# 3. Java/Maven repository (wrapped folder + working_subdir propagation)
# ---------------------------------------------------------------------------


def test_java_maven_wrapped_repository_detection_and_working_subdir(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    wrapped = repo_dir / "order-service"
    (wrapped / "src" / "test" / "java").mkdir(parents=True)
    (wrapped / "pom.xml").write_text("<project><modelVersion>4.0.0</modelVersion></project>", encoding="utf-8")
    (wrapped / "src" / "test" / "java" / "OrderTest.java").write_text("class OrderTest {}", encoding="utf-8")

    exec_id = str(uuid.uuid4())
    exec_dir = repo_dir / "executions" / exec_id
    shutil.copytree(wrapped, exec_dir / "order-service")
    state_file = exec_dir / "execution_state.json"
    state_file.write_text(
        json.dumps(
            {
                "execution_id": exec_id,
                "plan_id": "p1",
                "repository_id": repo_id,
                "status": "COMPLETED",
                "files_created": [],
                "files_modified": [],
                "files_deleted": [],
                "total_tasks": 1,
                "completed_tasks": 1,
                "failed_tasks": 0,
            }
        ),
        encoding="utf-8",
    )

    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = "Maven test validation summary."
    runner = TestRunnerAgent(settings=settings, llm_service=mock_llm)
    with patch("app.agents.test_runner_agent.SandboxManager") as mock_sm_cls:
        mock_sm = mock_sm_cls.return_value
        mock_sm.run.return_value = SandboxResult(
            exit_code=0,
            stdout="Tests run: 2, Failures: 0, Errors: 0, Skipped: 0\nBUILD SUCCESS",
            stderr="",
            duration_seconds=0.5,
            timed_out=False,
            docker_image="devpilot/maven-test-runner:3.9.8",
        )
        record = runner.run_validation(repo_id, exec_id)

    assert record.framework == TestFramework.MAVEN
    assert record.quality_gate_decision == QualityGateDecision.PASSED
    assert mock_sm.run.call_args.kwargs.get("working_subdir") == "order-service"

    # Also verify SandboxManager.run accepts working_subdir cleanly without NameError
    from app.services.sandbox_manager import SandboxManager

    mock_docker = MagicMock()
    container = MagicMock()
    container.id = "ctr-subdir"
    container.wait.return_value = {"StatusCode": 0}
    container.logs.return_value = iter([b"Tests run: 2, Failures: 0, Errors: 0, Skipped: 0\n"])
    mock_docker.containers.run.return_value = container
    real_sm = SandboxManager(docker_client=mock_docker, allowed_workspace_root=tmp_path)
    sb_res = real_sm.run(
        workspace_path=exec_dir,
        command=["mvn", "test", "-B"],
        framework=TestFramework.MAVEN,
        working_subdir="order-service",
    )
    assert sb_res.exit_code == 0
    assert mock_docker.containers.run.call_args.kwargs["working_dir"] == "/workspace/order-service"


# ---------------------------------------------------------------------------
# 4. Nested directory structures & 5. Hidden files/configs + *.tmp exclusion
# ---------------------------------------------------------------------------


def test_nested_directories_hidden_configs_preserved_and_secrets_tmp_excluded(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    (repo_dir / "services" / "billing" / "v1").mkdir(parents=True)
    (repo_dir / "services" / "billing" / "v1" / "invoice.py").write_text("TOTAL = 42\n", encoding="utf-8")
    (repo_dir / ".gitignore").write_text("__pycache__/\n.env\n", encoding="utf-8")
    (repo_dir / ".env.example").write_text("API_KEY=example\n", encoding="utf-8")
    (repo_dir / ".env").write_text("SECRET_KEY=top-secret\n", encoding="utf-8")
    (repo_dir / "private.pem").write_text("-----BEGIN KEY-----\n", encoding="utf-8")
    (repo_dir / "dependency_graph.json.3308.tmp").write_text("{}", encoding="utf-8")

    # Indexer and context engine must ignore *.tmp files
    idx = CodeIndexer(settings=settings).index_repository(repo_id)
    indexed_paths = {f.file_path for f in idx.files}
    assert "services/billing/v1/invoice.py" in indexed_paths
    assert "dependency_graph.json.3308.tmp" not in indexed_paths

    plan = _make_approved_analysis_plan(
        settings,
        repo_id,
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Inspect Nested Structure",
                description="Inspect nested services and config templates.",
                assigned_agent="Code Analyst",
                target_files=["services/billing/v1/invoice.py"],
                expected_outcome="Inspected nested files and templates.",
            )
        ],
    )
    executor = _build_executor(settings)
    res = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    exec_dir = repo_dir / "executions" / res.execution_id
    assert (exec_dir / "services" / "billing" / "v1" / "invoice.py").is_file()
    assert (exec_dir / ".gitignore").is_file()
    assert (exec_dir / ".env.example").is_file()
    assert not (exec_dir / ".env").exists()
    assert not (exec_dir / "private.pem").exists()
    assert not (exec_dir / "dependency_graph.json.3308.tmp").exists()
    assert "services/billing/v1/invoice.py" in res.task_results[0].accessed_files


# ---------------------------------------------------------------------------
# 6. Repository with no source files (empty repo blocked before / in execution)
# ---------------------------------------------------------------------------


def test_empty_repository_rejected_for_analysis_and_non_mutating_fails_honestly(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    repo_dir.mkdir()
    (repo_dir / "devpilot_analysis.json").write_text(json.dumps({"file_count": 0}), encoding="utf-8")

    plan = _make_approved_analysis_plan(
        settings,
        repo_id,
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Inspect Repository Structure",
                description="Inspect source structure.",
                assigned_agent="Code Analyst",
                target_files=[],
                expected_outcome="Repository structure summary.",
            )
        ],
    )
    executor = _build_executor(settings)

    with pytest.raises(ExecutionError, match="0 source or configuration files"):
        executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    # Direct non-mutating call on an empty exec_workspace must also fail honestly, never return COMPLETED
    empty_exec = repo_dir / "executions" / "empty-exec"
    empty_exec.mkdir(parents=True)
    task_res = executor._execute_non_mutating_task(
        task=plan.tasks[0],
        repository_id=repo_id,
        exec_workspace=empty_exec,
        task_type="ANALYSIS",
    )
    assert task_res.status == TaskExecutionStatus.FAILED
    assert "0 files" in (task_res.error_message or "")


# ---------------------------------------------------------------------------
# 7. Invalid repository ID & 8. Incorrect workspace path
# ---------------------------------------------------------------------------


def test_invalid_repository_id_and_incorrect_workspace_path_rejected(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    executor = _build_executor(settings)

    with pytest.raises(ExecutionError, match="Invalid repository_id"):
        executor._get_source_repo_path("../escape")

    missing_id = str(uuid.uuid4())
    with pytest.raises(FileNotFoundError):
        executor._get_source_repo_path(missing_id)

    outside_dir = tmp_path.parent / "outside-workspace"
    outside_dir.mkdir(exist_ok=True)
    try:
        with pytest.raises(ExecutionError, match="escapes configured workspace boundary"):
            executor._pre_validate_execution(
                repository_id="valid-id",
                plan=ExecutionPlanResponse(
                    plan_id="p1",
                    repository_id="valid-id",
                    user_request="Analyze",
                    classification=RequestClassification(request_type="ANALYSIS", summary="Analyze"),
                    repository_analysis={"total_files": 0, "existing_architecture": "None"},
                    tasks=[],
                    risk_assessment=RiskAssessment(overall_risk_level="LOW"),
                    approval_status="APPROVED",
                    created_at="2026-01-01T00:00:00+00:00",
                ),
                source_repo_path=outside_dir,
                task_types_by_id={},
                is_non_mutating_plan=True,
                has_implementation_tasks=False,
            )
    finally:
        shutil.rmtree(outside_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 9. Missing execution workspace & 10. Workspace copy failure
# ---------------------------------------------------------------------------


def test_missing_execution_workspace_and_copy_failure_abort_cleanly(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    repo_dir.mkdir()
    (repo_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")

    executor = _build_executor(settings)
    with pytest.raises(ExecutionError, match="was not created|0 files"):
        executor._verify_execution_workspace(
            exec_workspace=repo_dir / "executions" / "nonexistent",
            expected_source_files=1,
        )

    plan = _make_approved_analysis_plan(
        settings,
        repo_id,
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Inspect Main",
                description="Read main.py",
                assigned_agent="Code Analyst",
                target_files=["main.py"],
                expected_outcome="Read main entrypoint.",
            )
        ],
    )
    with patch("app.agents.code_executor_agent.shutil.copy2", side_effect=OSError("Disk full")):
        with pytest.raises(ExecutionError, match="workspace copy failed"):
            executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    # Partial execution directory must be cleaned up on copy failure
    exec_root = repo_dir / "executions"
    leftover = [p for p in exec_root.iterdir()] if exec_root.exists() else []
    assert leftover == []


# ---------------------------------------------------------------------------
# 11. Symlink and path traversal attempts
# ---------------------------------------------------------------------------


def test_symlink_and_path_traversal_protections_during_copy_and_tools(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    repo_dir.mkdir()
    (repo_dir / "real.py").write_text("X = 1\n", encoding="utf-8")
    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("HOST_SECRET=123\n", encoding="utf-8")

    symlink_path = repo_dir / "escape_link.txt"
    symlink_created = False
    try:
        os.symlink(outside_secret, symlink_path)
        symlink_created = True
    except OSError:
        symlink_created = False

    plan = _make_approved_analysis_plan(
        settings,
        repo_id,
        tasks=[
            PlannedTask(
                task_id="TASK-01",
                title="Inspect Safe Files",
                description="Read workspace files safely.",
                assigned_agent="Code Analyst",
                target_files=["real.py"],
                expected_outcome="Inspected safe files only.",
            )
        ],
    )
    executor = _build_executor(settings)
    res = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))
    exec_dir = repo_dir / "executions" / res.execution_id

    if symlink_created:
        assert not (exec_dir / "escape_link.txt").exists()

    registry = WorkspaceToolRegistry(
        repository_id=repo_id,
        read_only=True,
        settings=settings,
        workspace_override=exec_dir,
    )
    traversal_res = registry.execute_tool("read_file", {"path": "../../host_secret.txt"})
    assert traversal_res["ok"] is False


# ---------------------------------------------------------------------------
# 12. Docker mount failure -> BLOCKED
# 13. Missing test framework -> INCOMPLETE
# 14. Tests discovered but not executed (0 run) -> INCOMPLETE
# 15. Tests failing inside the sandbox -> FAILED
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario,setup_tests,sandbox_effect,expected_decision",
    [
        (
            "docker_mount_failure",
            True,
            SandboxUnavailableError("Docker mount failed: daemon unreachable"),
            QualityGateDecision.BLOCKED,
        ),
        (
            "missing_test_framework",
            False,
            None,
            QualityGateDecision.INCOMPLETE,
        ),
        (
            "zero_tests_executed",
            True,
            SandboxResult(
                exit_code=5,
                stdout="collected 0 items\nno tests ran in 0.01s",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
                docker_image="devpilot/python-test-runner:3.11.9",
            ),
            QualityGateDecision.INCOMPLETE,
        ),
        (
            "failing_sandbox_tests",
            True,
            SandboxResult(
                exit_code=1,
                stdout="1 failed, 2 passed in 0.12s",
                stderr="",
                duration_seconds=0.12,
                timed_out=False,
                docker_image="devpilot/python-test-runner:3.11.9",
            ),
            QualityGateDecision.FAILED,
        ),
    ],
)
def test_validation_and_quality_gate_outcomes(
    tmp_path: Path, scenario: str, setup_tests: bool, sandbox_effect, expected_decision: QualityGateDecision
):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    if setup_tests:
        (repo_dir / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        (repo_dir / "test_app.py").write_text("def test_v():\n    assert True\n", encoding="utf-8")

    exec_id = str(uuid.uuid4())
    exec_dir = repo_dir / "executions" / exec_id
    shutil.copytree(repo_dir, exec_dir, ignore=shutil.ignore_patterns("executions"))
    (exec_dir / "execution_state.json").write_text(
        json.dumps(
            {
                "execution_id": exec_id,
                "plan_id": "plan-1",
                "repository_id": repo_id,
                "status": "COMPLETED",
                "files_created": [],
                "files_modified": [],
                "files_deleted": [],
                "total_tasks": 1,
                "completed_tasks": 1,
                "failed_tasks": 0,
            }
        ),
        encoding="utf-8",
    )

    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = "Validation summary."
    runner = TestRunnerAgent(settings=settings, llm_service=mock_llm)
    with patch("app.agents.test_runner_agent.SandboxManager") as mock_sm_cls:
        if isinstance(sandbox_effect, Exception):
            mock_sm_cls.return_value.run.side_effect = sandbox_effect
        elif sandbox_effect is not None:
            mock_sm_cls.return_value.run.return_value = sandbox_effect

        record = runner.run_validation(repo_id, exec_id)

    assert record.quality_gate_decision == expected_decision, f"Failed scenario={scenario}"
    if scenario == "missing_test_framework":
        assert record.framework == TestFramework.UNKNOWN
        assert "no test files" in record.stderr.lower()
    elif scenario == "failing_sandbox_tests":
        assert record.parsed_result.failed == 1
        assert record.parsed_result.passed == 2


# ---------------------------------------------------------------------------
# 16. Zero files modified during valid 6-task analysis-only execution
# ---------------------------------------------------------------------------


def test_zero_files_modified_during_full_analysis_only_execution(tmp_path: Path):
    settings = Settings(WORKSPACE_DIR=tmp_path)
    repo_id = str(uuid.uuid4())
    repo_dir = tmp_path / repo_id
    (repo_dir / "backend").mkdir(parents=True)
    (repo_dir / "frontend").mkdir(parents=True)
    orig_main = "from fastapi import FastAPI\napp = FastAPI()\n"
    orig_pkg = json.dumps({"name": "ui", "dependencies": {"react": "^18.0.0"}})
    (repo_dir / "backend" / "main.py").write_text(orig_main, encoding="utf-8")
    (repo_dir / "frontend" / "package.json").write_text(orig_pkg, encoding="utf-8")
    (repo_dir / "README.md").write_text("# Sample System\n", encoding="utf-8")

    tasks = [
        PlannedTask(
            task_id="TASK-01",
            title="Inspect Repository Structure",
            description="List files and inspect project overview.",
            assigned_agent="Code Analyst",
            target_files=["README.md"],
            expected_outcome="Overview of repository structure.",
        ),
        PlannedTask(
            task_id="TASK-02",
            title="Inspect Backend Routes",
            description="Inspect backend API endpoints.",
            assigned_agent="Code Analyst",
            target_files=["backend/main.py"],
            expected_outcome="Catalogued backend routes.",
        ),
        PlannedTask(
            task_id="TASK-03",
            title="Inspect Frontend Dependencies",
            description="Inspect frontend packages.",
            assigned_agent="Code Analyst",
            target_files=["frontend/package.json"],
            expected_outcome="Catalogued frontend packages.",
        ),
    ]
    plan = _make_approved_analysis_plan(settings, repo_id, tasks=tasks)
    executor = _build_executor(settings)
    res = executor.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))

    assert res.status == ExecutionStatus.COMPLETED
    assert res.total_tasks == 3
    assert res.completed_tasks == 3
    assert res.failed_tasks == 0
    assert res.files_discovered >= 3
    assert res.files_inspected >= 3
    assert res.files_created == []
    assert res.files_modified == []
    assert res.files_deleted == []
    # Original source files strictly untouched
    assert (repo_dir / "backend" / "main.py").read_text(encoding="utf-8") == orig_main
    assert (repo_dir / "frontend" / "package.json").read_text(encoding="utf-8") == orig_pkg
