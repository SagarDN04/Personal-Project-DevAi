"""Automated Test Suite for Day 5: Code Generation & Safe Patch Execution Engine.

Covers:
 1. Code generation with mocked LLM response
 2. Malformed LLM output handling
 3. Groq service failure (fallback)
 4. Valid unified diff validation
 5. Invalid unified diff (empty diff for MODIFY)
 6. Path traversal attack rejection
 7. Absolute path attack rejection
 8. Symlink escape attempt detection
 9. Protected .env file modification rejection
10. Unauthorized execution rejection (confirm_execution=False)
11. Unapproved plan rejection
12. Valid patch application (CREATE)
13. CREATE, MODIFY, DELETE operations
14. Rollback of modified files
15. Rollback of created files
16. Rollback of deleted files
17. Partial execution failure
18. Duplicate execution request rejection
19. Execution status retrieval
20. Repository isolation (original workspace unchanged)
"""

import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.agents.code_executor_agent import CodeExecutorAgent, ExecutionError
from app.agents.code_generation_agent import CodeGenerationAgent
from app.agents.patch_validator import PatchValidator
from app.agents.rollback_manager import RollbackManager, RollbackError
from app.agents.supervisor_agent import SupervisorAgent
from app.core.config import get_settings
from app.main import app
from app.schemas.execution_schema import (
    ChangeType,
    CodeChange,
    ExecutionRequest,
    ExecutionStatus,
    TaskExecutionStatus,
    ValidationStatus,
)
from app.schemas.planning_schema import (
    CodeAnalysisResult,
    ExecutionPlanResponse,
    PlannedTask,
    PlanningRequest,
    RepositoryContext,
    RequestClassification,
    RiskAssessment,
)
from app.services.code_indexer import CodeIndexer
from app.services.llm_service import LLMService, LLMServiceException


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _make_code_change(
    task_id: str = "TASK-01",
    change_type: ChangeType = ChangeType.CREATE,
    target_file: str = "app/new_module.py",
    unified_diff: str = "",
    new_content: Optional[str] = "# new file\n",
) -> CodeChange:
    return CodeChange(
        task_id=task_id,
        change_type=change_type,
        target_file=target_file,
        unified_diff=unified_diff,
        new_content=new_content,
        explanation="Test change.",
        expected_result="File exists.",
        validation_notes=[],
        generated_at=_now_iso(),
    )


def _make_planned_task(
    task_id: str = "TASK-01",
    agent: str = "Developer Agent",
    target_files: Optional[List[str]] = None,
) -> PlannedTask:
    return PlannedTask(
        task_id=task_id,
        title=f"Task {task_id}",
        description="Test task description",
        assigned_agent=agent,
        expected_outcome="Done.",
        target_files=target_files or ["app/new_module.py"],
        dependencies=[],
    )


def _make_approved_plan(
    repo_id: str,
    plan_id: Optional[str] = None,
    tasks: Optional[List[PlannedTask]] = None,
    approval_status: str = "APPROVED",
) -> ExecutionPlanResponse:
    tasks = tasks or [_make_planned_task()]
    return ExecutionPlanResponse(
        plan_id=plan_id or str(uuid.uuid4()),
        repository_id=repo_id,
        user_request="Add authentication",
        classification=RequestClassification(
            request_type="AUTHENTICATION",
            summary="Auth",
            target_components=["auth"],
        ),
        repository_analysis=CodeAnalysisResult(
            relevant_files=["app/main.py"],
            relevant_symbols=["create_app"],
            existing_architecture="FastAPI",
            potential_changes=["Add auth"],
        ),
        tasks=tasks,
        execution_order=[[t.task_id for t in tasks]],
        risk_assessment=RiskAssessment(overall_risk_level="LOW"),
        approval_status=approval_status,
        created_at=_now_iso(),
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_workspace(tmp_path):
    """Create a temporary workspace directory with sample project files."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    # Sample project files
    (ws / "app").mkdir()
    (ws / "app" / "main.py").write_text(
        "from app.utils import helper\n\ndef run():\n    helper()\n",
        encoding="utf-8",
    )
    (ws / "app" / "utils.py").write_text(
        "def helper():\n    return 'ok'\n",
        encoding="utf-8",
    )
    (ws / "requirements.txt").write_text("fastapi>=0.100.0\n", encoding="utf-8")
    return ws


@pytest.fixture
def patch_validator(tmp_workspace):
    return PatchValidator(workspace_root=tmp_workspace)


@pytest.fixture
def rollback_manager(tmp_workspace):
    return RollbackManager(workspace_root=tmp_workspace, execution_id="exec-test-001")


@pytest.fixture
def mock_repo_workspace_for_execution():
    """Full workspace fixture with plan + approved status persisted on disk."""
    settings = get_settings()
    repo_id = str(uuid.uuid4())
    repo_dir = Path(settings.WORKSPACE_DIR) / repo_id
    repo_dir.mkdir(parents=True, exist_ok=True)

    (repo_dir / "app").mkdir(exist_ok=True)
    (repo_dir / "app" / "main.py").write_text(
        "def run():\n    pass\n", encoding="utf-8"
    )
    (repo_dir / "requirements.txt").write_text("fastapi\n", encoding="utf-8")

    # Index the repo
    indexer = CodeIndexer(settings)
    indexer.index_repository(repo_id)

    # Create and persist an approved plan
    supervisor = SupervisorAgent()
    plan = supervisor.create_plan(
        repository_id=repo_id,
        planning_request=PlanningRequest(request="Add a utility helper module"),
    )
    supervisor.approve_plan(repo_id, plan.plan_id)
    # Re-load to get APPROVED status
    approved_plan = supervisor.get_plan(repo_id, plan.plan_id)

    yield repo_id, repo_dir, approved_plan

    shutil.rmtree(repo_dir, ignore_errors=True)


# ===========================================================================
# 1. Code generation with mocked LLM response
# ===========================================================================

def test_code_generation_with_mock_llm(tmp_workspace):
    """Agent successfully parses a valid mocked LLM JSON response."""
    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = json.dumps([
        {
            "task_id": "TASK-01",
            "change_type": "CREATE",
            "target_file": "app/security.py",
            "unified_diff": "",
            "new_content": "import jwt\n\ndef create_token(data: dict) -> str:\n    return jwt.encode(data, 'secret')\n",
            "explanation": "JWT utility module.",
            "expected_result": "Token creation available.",
            "validation_notes": ["Ensure SECRET_KEY from env."],
        }
    ])

    agent = CodeGenerationAgent(llm_service=mock_llm)
    task = _make_planned_task(task_id="TASK-01", target_files=["app/security.py"])
    repo_ctx = RepositoryContext(
        repository_id="test-repo",
        repository_name="test",
        total_files=2,
        indexed_files=["app/main.py"],
    )

    changes = agent.generate_changes(task, repo_ctx, str(tmp_workspace))

    assert len(changes) == 1
    assert changes[0].change_type == ChangeType.CREATE
    assert changes[0].target_file == "app/security.py"
    assert "jwt" in changes[0].new_content


# ===========================================================================
# 2. Malformed LLM output handling
# ===========================================================================

def test_malformed_llm_output_returns_empty(tmp_workspace):
    """Malformed JSON from LLM produces empty result, not a crash."""
    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = "This is not JSON at all!"

    agent = CodeGenerationAgent(llm_service=mock_llm)
    task = _make_planned_task()
    repo_ctx = RepositoryContext(
        repository_id="repo", repository_name="repo", total_files=1, indexed_files=[]
    )

    changes = agent.generate_changes(task, repo_ctx, str(tmp_workspace))
    assert changes == []  # Fallback returns empty list, no exception


# ===========================================================================
# 3. Groq service failure
# ===========================================================================

def test_groq_service_failure_returns_empty(tmp_workspace):
    """LLMServiceException produces empty changes (graceful fallback)."""
    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.side_effect = LLMServiceException(
        "Groq connection timeout", status_code=503
    )

    agent = CodeGenerationAgent(llm_service=mock_llm)
    task = _make_planned_task()
    repo_ctx = RepositoryContext(
        repository_id="repo", repository_name="repo", total_files=1, indexed_files=[]
    )

    changes = agent.generate_changes(task, repo_ctx, str(tmp_workspace))
    assert changes == []


# ===========================================================================
# 4. Valid unified diff validation
# ===========================================================================

def test_valid_unified_diff_validation(patch_validator, tmp_workspace):
    """A well-formed MODIFY change against an existing file passes validation."""
    # app/utils.py already exists in tmp_workspace
    diff = (
        "--- app/utils.py\n"
        "+++ app/utils.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def helper():\n"
        "-    return 'ok'\n"
        "+    return 'updated'\n"
        "+# comment\n"
    )
    change = _make_code_change(
        change_type=ChangeType.MODIFY,
        target_file="app/utils.py",
        unified_diff=diff,
        new_content=None,
    )

    result = patch_validator.validate(change)
    assert result.status == ValidationStatus.VALID


# ===========================================================================
# 5. Invalid unified diff (empty diff for MODIFY)
# ===========================================================================

def test_empty_unified_diff_rejected(patch_validator):
    """MODIFY change with empty diff must be rejected."""
    change = _make_code_change(
        change_type=ChangeType.MODIFY,
        target_file="app/utils.py",
        unified_diff="",
        new_content=None,
    )
    result = patch_validator.validate(change)
    assert result.status == ValidationStatus.REJECTED
    assert "empty" in result.rejection_reason.lower()


# ===========================================================================
# 6. Path traversal attack rejection
# ===========================================================================

def test_path_traversal_rejected(patch_validator):
    """Path traversal sequences in target_file must be rejected."""
    for bad_path in [
        "../../../etc/passwd",
        "app/../../secrets.txt",
        "..\\..\\Windows\\System32\\config",
    ]:
        change = _make_code_change(target_file=bad_path)
        result = patch_validator.validate(change)
        assert result.status == ValidationStatus.REJECTED, (
            f"Expected REJECTED for path: {bad_path!r}"
        )


# ===========================================================================
# 7. Absolute path attack rejection
# ===========================================================================

def test_absolute_path_rejected(patch_validator):
    """Absolute paths in target_file must always be rejected."""
    for bad_path in [
        "/etc/passwd",
        "C:\\Windows\\System32\\config",
        "/home/user/.ssh/id_rsa",
    ]:
        change = _make_code_change(target_file=bad_path)
        result = patch_validator.validate(change)
        assert result.status == ValidationStatus.REJECTED, (
            f"Expected REJECTED for absolute path: {bad_path!r}"
        )


# ===========================================================================
# 8. Symlink escape attempt detection (simulated on Windows/non-symlink hosts)
# ===========================================================================

def test_symlink_escape_detection(tmp_workspace, tmp_path):
    """Symlinks pointing outside workspace must be rejected."""
    # Create a symlink inside workspace pointing to parent directory
    external_dir = tmp_path / "external"
    external_dir.mkdir()
    (external_dir / "secret.txt").write_text("top secret", encoding="utf-8")

    link_path = tmp_workspace / "link_to_external"
    try:
        link_path.symlink_to(external_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks not supported on this OS/filesystem.")

    validator = PatchValidator(workspace_root=tmp_workspace)
    change = _make_code_change(target_file="link_to_external/secret.txt")
    result = validator.validate(change)
    # Should be REJECTED due to symlink escape
    assert result.status == ValidationStatus.REJECTED


# ===========================================================================
# 9. Protected .env file modification rejection
# ===========================================================================

def test_env_file_modification_rejected(patch_validator, tmp_workspace):
    """Any .env file must be rejected regardless of whether it exists."""
    for env_file in [".env", ".env.local", ".env.production", ".env.staging"]:
        # Place it in workspace so existence check doesn't interfere
        env_path = tmp_workspace / env_file
        env_path.write_text("SECRET=abc123\n", encoding="utf-8")

        change = _make_code_change(
            change_type=ChangeType.MODIFY,
            target_file=env_file,
            unified_diff="--- .env\n+++ .env\n@@ -1 +1 @@\n-SECRET=abc123\n+SECRET=hacked\n",
            new_content=None,
        )
        result = patch_validator.validate(change)
        assert result.status == ValidationStatus.REJECTED, (
            f"Expected REJECTED for protected file: {env_file}"
        )
        assert "protected" in result.rejection_reason.lower() or "environment" in result.rejection_reason.lower()


# ===========================================================================
# 10. Unauthorized execution rejection (confirm_execution=False)
# ===========================================================================

def test_unauthorized_execution_rejected():
    """ExecutionError raised when confirm_execution=False."""
    executor = CodeExecutorAgent()
    with pytest.raises(ExecutionError, match="not confirmed"):
        executor.execute_plan(
            repository_id="some-repo",
            plan_id="some-plan",
            execution_request=ExecutionRequest(confirm_execution=False),
        )


# ===========================================================================
# 11. Unapproved plan rejection
# ===========================================================================

def test_unapproved_plan_rejected(mock_repo_workspace_for_execution):
    """ExecutionError raised when plan.approval_status != APPROVED."""
    repo_id, repo_dir, approved_plan = mock_repo_workspace_for_execution
    supervisor = SupervisorAgent()

    # Create a NEW plan (which will be PENDING_APPROVAL)
    new_plan = supervisor.create_plan(
        repository_id=repo_id,
        planning_request=PlanningRequest(request="Add logging"),
    )
    assert new_plan.approval_status == "PENDING_APPROVAL"

    executor = CodeExecutorAgent()
    with pytest.raises(ExecutionError, match="APPROVED"):
        executor.execute_plan(
            repository_id=repo_id,
            plan_id=new_plan.plan_id,
            execution_request=ExecutionRequest(confirm_execution=True),
        )


# ===========================================================================
# 12 & 13. Valid patch application — CREATE, MODIFY, DELETE operations
# ===========================================================================

def test_create_operation(tmp_workspace, rollback_manager, patch_validator):
    """CREATE change writes new file and rollback_manager tracks it."""
    change = _make_code_change(
        change_type=ChangeType.CREATE,
        target_file="app/new_service.py",
        new_content="# New service\ndef greet(): return 'hello'\n",
    )

    result = patch_validator.validate(change)
    assert result.status == ValidationStatus.VALID

    # Apply manually
    target = tmp_workspace / "app" / "new_service.py"
    rollback_manager.record_created(change.target_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(change.new_content, encoding="utf-8")

    assert target.exists()
    assert "greet" in target.read_text()
    assert change.target_file in rollback_manager._manifest["created"]


def test_modify_operation(tmp_workspace, rollback_manager, patch_validator):
    """MODIFY change updates existing file content via diff application."""
    # app/utils.py exists; backup before modify
    rollback_manager.record_before_modify("app/utils.py")
    assert "app/utils.py" in rollback_manager._manifest["modified"]

    # Directly write new content (simulating patch application)
    target = tmp_workspace / "app" / "utils.py"
    original_content = target.read_text()
    target.write_text("def helper():\n    return 'patched'\n", encoding="utf-8")

    # Verify file changed
    assert "patched" in target.read_text()
    assert "patched" not in original_content


def test_delete_operation(tmp_workspace, rollback_manager, patch_validator):
    """DELETE change removes a file and rollback can restore it."""
    file_to_delete = tmp_workspace / "app" / "utils.py"
    assert file_to_delete.exists()
    original_content = file_to_delete.read_text()

    # Backup before delete
    rollback_manager.record_before_delete("app/utils.py")

    # Delete the file
    file_to_delete.unlink()
    assert not file_to_delete.exists()

    # Roll back — file must be restored
    result = rollback_manager.rollback()
    assert file_to_delete.exists()
    assert file_to_delete.read_text() == original_content
    assert not result["errors"]
    assert "app/utils.py" in result["files_restored"]


# ===========================================================================
# 14. Rollback of modified files
# ===========================================================================

def test_rollback_modified_files(tmp_workspace):
    """Modified files are restored to their pre-modification content."""
    mgr = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-rollback-mod")
    target = tmp_workspace / "app" / "main.py"
    original = target.read_text()

    mgr.record_before_modify("app/main.py")
    target.write_text("# MODIFIED\n", encoding="utf-8")
    assert target.read_text() == "# MODIFIED\n"

    result = mgr.rollback()
    assert target.read_text() == original
    assert "app/main.py" in result["files_restored"]
    assert not result["errors"]


# ===========================================================================
# 15. Rollback of created files
# ===========================================================================

def test_rollback_created_files(tmp_workspace):
    """Files created during execution are removed on rollback."""
    mgr = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-rollback-create")
    new_file = tmp_workspace / "app" / "brand_new.py"
    new_file.write_text("# new\n", encoding="utf-8")
    mgr.record_created("app/brand_new.py")

    assert new_file.exists()

    result = mgr.rollback()
    assert not new_file.exists()
    assert "app/brand_new.py" in result["files_removed"]
    assert not result["errors"]


# ===========================================================================
# 16. Rollback of deleted files
# ===========================================================================

def test_rollback_deleted_files(tmp_workspace):
    """Files deleted during execution are recreated on rollback."""
    mgr = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-rollback-del")
    target = tmp_workspace / "requirements.txt"
    original = target.read_text()

    mgr.record_before_delete("requirements.txt")
    target.unlink()
    assert not target.exists()

    result = mgr.rollback()
    assert target.exists()
    assert target.read_text() == original
    assert "requirements.txt" in result["files_restored"]


# ===========================================================================
# 17. Partial execution failure (some tasks fail, others succeed)
# ===========================================================================

def test_partial_execution_failure(mock_repo_workspace_for_execution):
    """Execution with mixed task results reports PARTIALLY_COMPLETED or FAILED."""
    repo_id, repo_dir, approved_plan = mock_repo_workspace_for_execution

    # Mock LLM: returns valid JSON for first call, malformed for second
    mock_llm = MagicMock(spec=LLMService)
    call_count = [0]

    def side_effect(*args, **kwargs):
        call_count[0] += 1
        if call_count[0] == 1:
            return json.dumps([{
                "task_id": approved_plan.tasks[0].task_id,
                "change_type": "CREATE",
                "target_file": "app/partial_module.py",
                "unified_diff": "",
                "new_content": "# partial\n",
                "explanation": "ok",
                "expected_result": "file created",
                "validation_notes": [],
            }])
        raise LLMServiceException("Second call fails", status_code=500)

    mock_llm.generate_response.side_effect = side_effect

    # Build executor with mock LLM
    mock_gen_agent = CodeGenerationAgent(llm_service=mock_llm)
    executor = CodeExecutorAgent(code_gen_agent=mock_gen_agent)

    # Only run if the plan has Developer Agent tasks
    developer_tasks = [t for t in approved_plan.tasks if t.assigned_agent == "Developer Agent"]
    if not developer_tasks:
        pytest.skip("No Developer Agent tasks in this plan.")

    response = executor.execute_plan(
        repository_id=repo_id,
        plan_id=approved_plan.plan_id,
        execution_request=ExecutionRequest(confirm_execution=True),
    )
    # Overall status should not be PENDING or GENERATING
    assert response.status in (
        ExecutionStatus.COMPLETED,
        ExecutionStatus.PARTIALLY_COMPLETED,
        ExecutionStatus.FAILED,
    )


# ===========================================================================
# 18. Duplicate execution request rejection
# ===========================================================================

def test_duplicate_execution_rejected(mock_repo_workspace_for_execution):
    """A second execution request for the same plan is rejected."""
    repo_id, _, approved_plan = mock_repo_workspace_for_execution

    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = json.dumps([
        {
            "task_id": approved_plan.tasks[0].task_id,
            "change_type": "CREATE",
            "target_file": "app/dup_check.py",
            "unified_diff": "",
            "new_content": "# dup check\n",
            "explanation": "ok",
            "expected_result": "file created",
            "validation_notes": [],
        }
    ])

    mock_gen_agent = CodeGenerationAgent(llm_service=mock_llm)
    executor = CodeExecutorAgent(code_gen_agent=mock_gen_agent)

    # First execution — should succeed
    executor.execute_plan(
        repository_id=repo_id,
        plan_id=approved_plan.plan_id,
        execution_request=ExecutionRequest(confirm_execution=True),
    )

    # Second execution — must be rejected
    with pytest.raises(ExecutionError, match="already exists"):
        executor.execute_plan(
            repository_id=repo_id,
            plan_id=approved_plan.plan_id,
            execution_request=ExecutionRequest(confirm_execution=True),
        )


# ===========================================================================
# 19. Execution status retrieval (GET /api/execution/{repo_id}/{exec_id})
# ===========================================================================

def test_execution_status_retrieval(mock_repo_workspace_for_execution):
    """Persisted execution state can be retrieved via get_execution_status."""
    repo_id, _, approved_plan = mock_repo_workspace_for_execution

    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = json.dumps([
        {
            "task_id": approved_plan.tasks[0].task_id,
            "change_type": "CREATE",
            "target_file": "app/status_test.py",
            "unified_diff": "",
            "new_content": "# status check\n",
            "explanation": "ok",
            "expected_result": "file created",
            "validation_notes": [],
        }
    ])

    mock_gen_agent = CodeGenerationAgent(llm_service=mock_llm)
    executor = CodeExecutorAgent(code_gen_agent=mock_gen_agent)

    exec_response = executor.execute_plan(
        repository_id=repo_id,
        plan_id=approved_plan.plan_id,
        execution_request=ExecutionRequest(confirm_execution=True),
    )

    status = executor.get_execution_status(repo_id, exec_response.execution_id)
    assert status.execution_id == exec_response.execution_id
    assert status.plan_id == approved_plan.plan_id
    assert status.repository_id == repo_id
    assert status.status == exec_response.status


# ===========================================================================
# 20. Repository isolation (original workspace unchanged)
# ===========================================================================

def test_original_repository_untouched(mock_repo_workspace_for_execution):
    """Execution must not alter files in the original repository workspace."""
    repo_id, repo_dir, approved_plan = mock_repo_workspace_for_execution

    main_py = repo_dir / "app" / "main.py"
    req_txt = repo_dir / "requirements.txt"
    before_main = main_py.read_text()
    before_req = req_txt.read_text()

    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = json.dumps([
        {
            "task_id": approved_plan.tasks[0].task_id,
            "change_type": "CREATE",
            "target_file": "app/isolation_test.py",
            "unified_diff": "",
            "new_content": "# isolation\n",
            "explanation": "ok",
            "expected_result": "file created",
            "validation_notes": [],
        }
    ])

    mock_gen_agent = CodeGenerationAgent(llm_service=mock_llm)
    executor = CodeExecutorAgent(code_gen_agent=mock_gen_agent)

    executor.execute_plan(
        repository_id=repo_id,
        plan_id=approved_plan.plan_id,
        execution_request=ExecutionRequest(confirm_execution=True),
    )

    # Original workspace files must be byte-for-byte identical
    assert main_py.read_text() == before_main, "main.py was modified in original workspace!"
    assert req_txt.read_text() == before_req, "requirements.txt was modified in original workspace!"

    # The created file must NOT exist in the original workspace
    assert not (repo_dir / "app" / "isolation_test.py").exists(), (
        "New file appeared in original workspace — isolation breach!"
    )


# ===========================================================================
# Bonus: Rollback idempotency guard
# ===========================================================================

def test_rollback_twice_raises_error(tmp_workspace):
    """A second rollback on the same execution must raise RollbackError."""
    mgr = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-double-rollback")
    new_file = tmp_workspace / "app" / "once.py"
    new_file.write_text("# once\n", encoding="utf-8")
    mgr.record_created("app/once.py")

    mgr.rollback()  # First rollback — OK

    with pytest.raises(RollbackError, match="already been rolled back"):
        mgr.rollback()  # Second rollback — must raise


# ===========================================================================
# Bonus: Task membership validation in PatchValidator
# ===========================================================================

def test_task_id_not_in_plan_rejected(patch_validator):
    """Change with a task_id not in the approved plan must be REJECTED."""
    change = _make_code_change(task_id="TASK-99", target_file="app/main.py")
    approved_ids = {"TASK-01", "TASK-02"}

    result = patch_validator.validate(change, plan_task_ids=approved_ids)
    assert result.status == ValidationStatus.REJECTED
    assert "TASK-99" in result.rejection_reason


# ===========================================================================
# Production Hardening Checks
# ===========================================================================

def test_llm_failure_not_mistaken_for_success(mock_repo_workspace_for_execution):
    """An empty change list after LLM failure reports FAILED, never COMPLETED."""
    repo_id, _, approved_plan = mock_repo_workspace_for_execution

    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.side_effect = LLMServiceException("Groq rate limit exceeded", status_code=429)

    mock_gen_agent = CodeGenerationAgent(llm_service=mock_llm)
    executor = CodeExecutorAgent(code_gen_agent=mock_gen_agent)

    developer_tasks = [t for t in approved_plan.tasks if t.assigned_agent == "Developer Agent"]
    if not developer_tasks:
        pytest.skip("No developer tasks in this plan.")

    response = executor.execute_plan(
        repository_id=repo_id,
        plan_id=approved_plan.plan_id,
        execution_request=ExecutionRequest(confirm_execution=True),
    )

    # Must be FAILED, definitely NOT COMPLETED
    assert response.status == ExecutionStatus.FAILED
    assert response.failed_tasks > 0
    dev_results = [r for r in response.task_results if r.status != TaskExecutionStatus.SKIPPED]
    assert any("Code generation failed" in (r.error_message or "") for r in dev_results)


def test_partial_execution_preserves_rollback_flow(mock_repo_workspace_for_execution):
    """When a task fails after earlier tasks succeed, status is PARTIALLY_COMPLETED and rollback works."""
    repo_id, _, approved_plan = mock_repo_workspace_for_execution

    # Setup 2 developer tasks
    t1 = _make_planned_task(task_id="TASK-T1", target_files=["app/step1.py"])
    t2 = _make_planned_task(task_id="TASK-T2", target_files=["app/step2.py"])
    approved_plan.tasks = [t1, t2]
    approved_plan.execution_order = [["TASK-T1"], ["TASK-T2"]]
    # Re-save plan
    supervisor = SupervisorAgent()
    supervisor._save_plan(repo_id, approved_plan)

    mock_llm = MagicMock(spec=LLMService)
    calls = [0]
    def side_effect(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 1:
            return json.dumps([{
                "task_id": "TASK-T1",
                "change_type": "CREATE",
                "target_file": "app/step1.py",
                "unified_diff": "",
                "new_content": "# step 1 done\n",
                "explanation": "t1",
                "expected_result": "created",
                "validation_notes": [],
            }])
        # Second task fails
        raise LLMServiceException("Task 2 LLM failure")

    mock_llm.generate_response.side_effect = side_effect
    mock_gen_agent = CodeGenerationAgent(llm_service=mock_llm)
    executor = CodeExecutorAgent(code_gen_agent=mock_gen_agent)

    response = executor.execute_plan(
        repository_id=repo_id,
        plan_id=approved_plan.plan_id,
        execution_request=ExecutionRequest(confirm_execution=True),
    )

    assert response.status == ExecutionStatus.PARTIALLY_COMPLETED
    assert "app/step1.py" in response.files_created
    assert response.completed_tasks == 1
    assert response.failed_tasks == 1

    # Verify rollback successfully removes the file created by the partial run
    rollback_resp = executor.rollback_execution(repo_id, response.execution_id)
    assert rollback_resp.rollback_status == "ROLLED_BACK"
    assert "app/step1.py" in rollback_resp.files_removed


def test_rollback_storage_and_manifest_protected_from_patches(patch_validator):
    """Patches attempting to modify _rollback, manifest.json, or executions/ must be rejected."""
    for forbidden in [
        "_rollback/exec-1/manifest.json",
        "_rollback/backup.py",
        "manifest.json",
        "execution_state.json",
        ".execution.lock",
        "executions/exec-2/file.py",
    ]:
        change = _make_code_change(target_file=forbidden)
        result = patch_validator.validate(change)
        assert result.status == ValidationStatus.REJECTED, f"Expected {forbidden} to be rejected!"


def test_patch_header_mismatch_rejected(patch_validator, tmp_workspace):
    """Unified diff whose header specifies a different target than declared target_file is rejected."""
    # File exists in workspace
    diff_targeting_different_file = (
        "--- app/other_file.py\n"
        "+++ app/other_file.py\n"
        "@@ -1,2 +1,2 @@\n"
        "-old\n"
        "+new\n"
    )
    change = _make_code_change(
        change_type=ChangeType.MODIFY,
        target_file="app/utils.py",  # declared is app/utils.py, but diff targets app/other_file.py
        unified_diff=diff_targeting_different_file,
        new_content=None,
    )
    result = patch_validator.validate(change)
    assert result.status == ValidationStatus.REJECTED
    assert "mismatch" in result.rejection_reason.lower()


def test_concurrent_execution_blocked_by_lock(mock_repo_workspace_for_execution):
    """Concurrent executions on the same repository workspace are rejected by the lock."""
    repo_id, _, approved_plan = mock_repo_workspace_for_execution

    mock_llm = MagicMock(spec=LLMService)
    mock_llm.generate_response.return_value = json.dumps([{
        "task_id": approved_plan.tasks[0].task_id,
        "change_type": "CREATE",
        "target_file": "app/locked.py",
        "unified_diff": "",
        "new_content": "# locked\n",
        "explanation": "ok",
        "expected_result": "done",
        "validation_notes": [],
    }])

    mock_gen = CodeGenerationAgent(llm_service=mock_llm)
    executor = CodeExecutorAgent(code_gen_agent=mock_gen)

    # Acquire repo lock artificially to simulate a concurrent execution running
    with executor._lock_registry_mutex:
        if repo_id not in executor._active_repo_locks:
            import threading
            executor._active_repo_locks[repo_id] = threading.Lock()
        lock = executor._active_repo_locks[repo_id]

    lock.acquire()
    try:
        # A second execution on the same repository must raise ExecutionError
        with pytest.raises(ExecutionError, match="in progress"):
            executor.execute_plan(
                repository_id=repo_id,
                plan_id=approved_plan.plan_id,
                execution_request=ExecutionRequest(confirm_execution=True),
            )
    finally:
        lock.release()


def test_pre_write_symlink_and_hardlink_blocked(tmp_workspace):
    """Immediate pre-write checks block writes to protected paths and symlinks."""
    executor = CodeExecutorAgent()
    rollback_mgr = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-toctou")

    # 1. Writing directly to _rollback is blocked
    change_to_rollback = _make_code_change(target_file="_rollback/fake.txt")
    with pytest.raises(ExecutionError, match="protected"):
        executor._apply_change(
            change=change_to_rollback,
            exec_workspace=tmp_workspace,
            rollback_mgr=rollback_mgr,
            files_created=[],
            files_modified=[],
            files_deleted=[],
        )

    # 2. Hard links: if file has multiple links, modifying it is blocked
    source_file = tmp_workspace / "app" / "multi_link.txt"
    source_file.write_text("original content", encoding="utf-8")
    hard_link = tmp_workspace / "app" / "hard_link.txt"
    try:
        import os
        os.link(str(source_file), str(hard_link))
        # Now source_file has st_nlink == 2
        change_hardlink = _make_code_change(
            change_type=ChangeType.CREATE,
            target_file="app/multi_link.txt",
            new_content="overwritten",
        )
        with pytest.raises(ExecutionError, match="Hard link detected"):
            executor._apply_change(
                change=change_hardlink,
                exec_workspace=tmp_workspace,
                rollback_mgr=rollback_mgr,
                files_created=[],
                files_modified=[],
                files_deleted=[],
            )
    except (AttributeError, OSError, NotImplementedError):
        pass  # os.link might not be permitted on some filesystems


# ===========================================================================
# 17. Day 8.6 Task 2 — Cross-Platform Containment, Symlinks & TOCTOU Regression
# ===========================================================================


def test_patch_validator_valid_nested_and_new_file_creation(tmp_workspace, patch_validator):
    """Regressions 1 & 2: valid nested file modification and new nested file creation pass."""
    nested_dir = tmp_workspace / "pkg" / "sub"
    nested_dir.mkdir(parents=True)
    existing = nested_dir / "mod.py"
    existing.write_text("x = 1\n", encoding="utf-8")

    mod_change = _make_code_change(
        change_type=ChangeType.MODIFY,
        target_file="pkg/sub/mod.py",
        unified_diff="--- a/pkg/sub/mod.py\n+++ b/pkg/sub/mod.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n",
    )
    assert patch_validator.validate(mod_change).status == ValidationStatus.VALID

    create_change = _make_code_change(
        change_type=ChangeType.CREATE,
        target_file="pkg/sub/new_dir/fresh.py",
        new_content="y = 42\n",
    )
    assert patch_validator.validate(create_change).status == ValidationStatus.VALID


def test_patch_validator_rejects_sibling_prefix_workspace_root_and_windows_escapes(tmp_path):
    """Regressions 3–7: sibling prefix collisions, workspace root edits, traversal, and Windows paths blocked."""
    ws = tmp_path / "ws"
    ws.mkdir()
    sibling = tmp_path / "ws_secret"
    sibling.mkdir()
    secret_file = sibling / "secret.txt"
    secret_file.write_text("TOP_SECRET", encoding="utf-8")

    validator = PatchValidator(workspace_root=ws)

    malicious_paths = [
        "../ws_secret/secret.txt",          # sibling prefix collision + traversal
        "app/../../ws_secret/secret.txt",   # nested traversal
        ".",                                # workspace root itself
        "./",                               # workspace root with trailing slash
        "app/",                             # trailing directory slash
        "",                                 # empty
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "D:/secret.txt",
        "C:relative_drive.txt",
        "\\\\evil-server\\share\\payload.py",
        "//evil-server/share/payload.py",
        "\\\\?\\C:\\Windows\\win.ini",
        "/etc/passwd",
        "sub/\x00evil.py",
    ]
    for bad in malicious_paths:
        res = validator.validate(_make_code_change(target_file=bad))
        assert res.status == ValidationStatus.REJECTED, f"Expected REJECTED for {bad!r}"

    assert secret_file.read_text(encoding="utf-8") == "TOP_SECRET"


def test_patch_validator_cross_platform_relative_to_and_rollback(tmp_workspace):
    """Verify PatchValidator & RollbackManager use OS-agnostic containment (never hardcoded '\\')."""
    from app.agents import path_safety

    # Simulate Linux separator handling in path_safety.normalize_relative_target even on Windows
    clean_rel, parts = path_safety.normalize_relative_target("pkg/sub/file.py")
    assert clean_rel == "pkg/sub/file.py"
    assert parts == ("pkg", "sub", "file.py")

    # Simulate Linux-only absolute/Windows drive rejection
    with pytest.raises(PermissionError):
        path_safety.normalize_relative_target("C:/Windows/System32/cmd.exe")
    with pytest.raises(PermissionError):
        path_safety.normalize_relative_target("\\\\server\\share\\file.py")

    rb = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-portable")
    with pytest.raises(RollbackError):
        rb._safe_resolve("../ws_sibling/secret.txt")
    with pytest.raises(RollbackError):
        rb._safe_resolve(".")


def test_patch_validator_rejects_symlinks_deterministic(tmp_workspace, tmp_path):
    """Regressions 8–11: direct external, direct internal, parent, and broken symlinks rejected."""
    external = tmp_path / "external_secret.txt"
    external.write_text("DO_NOT_TOUCH", encoding="utf-8")
    internal = tmp_workspace / "app" / "main.py"
    internal.write_text("print('hi')\n", encoding="utf-8")

    validator = PatchValidator(workspace_root=tmp_workspace)

    # 1. Direct external / internal / broken target symlink (deterministic mock via is_symlink_or_reparse_point)
    for rel_target in ["ext_link.py", "app/internal_link.py", "broken_link.py"]:
        target_name = Path(rel_target).name
        with patch(
            "app.agents.path_safety.is_symlink_or_reparse_point",
            side_effect=lambda p, tn=target_name: p.name == tn,
        ):
            res = validator.validate(_make_code_change(target_file=rel_target))
            assert res.status == ValidationStatus.REJECTED
            assert "symlink" in (res.rejection_reason or "").lower()

    # 2. Symlinked parent directory
    with patch(
        "app.agents.path_safety.is_symlink_or_reparse_point",
        side_effect=lambda p: p.name == "linked_parent",
    ):
        res = validator.validate(_make_code_change(target_file="linked_parent/nested.py"))
        assert res.status == ValidationStatus.REJECTED
        assert "ancestor" in (res.rejection_reason or "").lower()

    assert external.read_text(encoding="utf-8") == "DO_NOT_TOUCH"


def test_windows_ntfs_junction_parent_blocked_in_patch_and_executor(tmp_workspace, tmp_path):
    """Regression 10 & 13 (Windows): real NTFS directory junction blocked in validation, execution, rollback."""
    import os
    import subprocess

    if os.name != "nt":
        pytest.skip("Windows NTFS junction test applies only on Windows.")

    outside = tmp_path / "outside_junc_target"
    outside.mkdir()
    outside_file = outside / "target.py"
    outside_file.write_text("OUTSIDE_ORIGINAL", encoding="utf-8")

    junc = tmp_workspace / "junc_dir"
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junc), str(outside)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        pytest.skip(f"Windows denied NTFS junction creation: {proc.stderr.strip()}")

    validator = PatchValidator(workspace_root=tmp_workspace)
    res = validator.validate(_make_code_change(target_file="junc_dir/target.py"))
    assert res.status == ValidationStatus.REJECTED

    executor = CodeExecutorAgent()
    rb = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-junc")
    with pytest.raises(ExecutionError, match="Symlink"):
        executor._apply_change(
            change=_make_code_change(target_file="junc_dir/target.py"),
            exec_workspace=tmp_workspace,
            rollback_mgr=rb,
            files_created=[],
            files_modified=[],
            files_deleted=[],
        )
    assert outside_file.read_text(encoding="utf-8") == "OUTSIDE_ORIGINAL"


def test_hardlinked_targets_blocked_for_create_modify_and_delete(tmp_workspace, tmp_path):
    """Regression 14 & 20: hardlinked target rejected for CREATE overwrite, MODIFY, and DELETE."""
    import os

    ws_file = tmp_workspace / "app" / "shared.py"
    ws_file.write_text("line = 1\n", encoding="utf-8")
    external_alias = tmp_path / "external_hardlink_alias.py"
    try:
        os.link(str(ws_file), str(external_alias))
    except (AttributeError, OSError, NotImplementedError):
        pytest.skip("Hard links not supported on this filesystem.")

    validator = PatchValidator(workspace_root=tmp_workspace)
    executor = CodeExecutorAgent()
    rb = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-hardlink-all")

    for change in [
        _make_code_change(
            change_type=ChangeType.CREATE,
            target_file="app/shared.py",
            new_content="pwned\n",
        ),
        _make_code_change(
            change_type=ChangeType.MODIFY,
            target_file="app/shared.py",
            unified_diff="--- a/app/shared.py\n+++ b/app/shared.py\n@@ -1 +1 @@\n-line = 1\n+line = 2\n",
        ),
        _make_code_change(
            change_type=ChangeType.DELETE,
            target_file="app/shared.py",
            new_content=None,
        ),
    ]:
        assert validator.validate(change).status == ValidationStatus.REJECTED
        with pytest.raises(ExecutionError, match="Hard link detected"):
            executor._apply_change(
                change=change,
                exec_workspace=tmp_workspace,
                rollback_mgr=rb,
                files_created=[],
                files_modified=[],
                files_deleted=[],
            )

    assert external_alias.read_text(encoding="utf-8") == "line = 1\n"


def test_toctou_symlink_introduced_after_validation_blocked_for_create_modify_delete(tmp_workspace, tmp_path):
    """Regressions 12, 13, 15, 16, 17, 20: symlink/parent swap after validation blocked deterministically."""
    external = tmp_path / "outside_target.py"
    external.write_text("SAFE_EXTERNAL_CONTENT\n", encoding="utf-8")

    # Prepare valid files so PatchValidator initially returns VALID
    (tmp_workspace / "app" / "mod_target.py").write_text("a = 1\n", encoding="utf-8")
    (tmp_workspace / "app" / "del_target.py").write_text("b = 1\n", encoding="utf-8")

    validator = PatchValidator(workspace_root=tmp_workspace)
    executor = CodeExecutorAgent()

    create_c = _make_code_change(
        change_type=ChangeType.CREATE,
        target_file="app/create_target.py",
        new_content="evil = True\n",
    )
    modify_c = _make_code_change(
        change_type=ChangeType.MODIFY,
        target_file="app/mod_target.py",
        unified_diff="--- a/app/mod_target.py\n+++ b/app/mod_target.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n",
    )
    delete_c = _make_code_change(
        change_type=ChangeType.DELETE,
        target_file="app/del_target.py",
        new_content=None,
    )

    for c in (create_c, modify_c, delete_c):
        assert validator.validate(c).status == ValidationStatus.VALID

    # Race Condition 1: target leaf becomes a symlink right before _apply_change
    for idx, (c, leaf_name) in enumerate([
        (create_c, "create_target.py"),
        (modify_c, "mod_target.py"),
        (delete_c, "del_target.py"),
    ]):
        rb = RollbackManager(workspace_root=tmp_workspace, execution_id=f"exec-race-leaf-{idx}")
        with patch(
            "app.agents.path_safety.is_symlink_or_reparse_point",
            side_effect=lambda p, ln=leaf_name: p.name == ln,
        ):
            with pytest.raises(ExecutionError, match="Symlink"):
                executor._apply_change(
                    change=c,
                    exec_workspace=tmp_workspace,
                    rollback_mgr=rb,
                    files_created=[],
                    files_modified=[],
                    files_deleted=[],
                )

    # Race Condition 2: parent directory 'app' replaced by symlink after validation
    rb_parent = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-race-parent")
    with patch(
        "app.agents.path_safety.is_symlink_or_reparse_point",
        side_effect=lambda p: p.name == "app",
    ):
        with pytest.raises(ExecutionError, match="Symlink"):
            executor._apply_change(
                change=modify_c,
                exec_workspace=tmp_workspace,
                rollback_mgr=rb_parent,
                files_created=[],
                files_modified=[],
                files_deleted=[],
            )

    # External file untouched and un-deleted workspace files still intact
    assert external.read_text(encoding="utf-8") == "SAFE_EXTERNAL_CONTENT\n"
    assert (tmp_workspace / "app" / "mod_target.py").read_text(encoding="utf-8") == "a = 1\n"
    assert (tmp_workspace / "app" / "del_target.py").exists()


def test_rollback_rejects_symlink_and_preserves_legitimate_create_modify_delete(tmp_workspace):
    """Regressions 18 & 19: rollback restores valid changes and blocks symlink target on restore."""
    validator = PatchValidator(workspace_root=tmp_workspace)
    executor = CodeExecutorAgent()
    rb = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-rb-full")

    # Protected paths still rejected
    for prot in [".env", ".env.production", "_rollback/manifest.json", ".git/config", "id_rsa", "cert.pem"]:
        assert validator.validate(_make_code_change(target_file=prot)).status == ValidationStatus.REJECTED

    created, modified, deleted = [], [], []
    # Apply valid CREATE, MODIFY, DELETE through executor
    c_create = _make_code_change(
        change_type=ChangeType.CREATE,
        target_file="app/added.py",
        new_content="ADDED = True\n",
    )
    c_modify = _make_code_change(
        change_type=ChangeType.MODIFY,
        target_file="app/main.py",
        unified_diff="--- a/app/main.py\n+++ b/app/main.py\n@@ -1,4 +1,4 @@\n from app.utils import helper\n \n def run():\n-    helper()\n+    return 'updated'\n",
    )
    c_delete = _make_code_change(
        change_type=ChangeType.DELETE,
        target_file="app/utils.py",
        new_content=None,
    )
    for c in (c_create, c_modify, c_delete):
        assert validator.validate(c).status == ValidationStatus.VALID
        executor._apply_change(c, tmp_workspace, rb, created, modified, deleted)

    assert (tmp_workspace / "app" / "added.py").exists()
    assert "updated" in (tmp_workspace / "app" / "main.py").read_text(encoding="utf-8")
    assert not (tmp_workspace / "app" / "utils.py").exists()

    # Rollback cleanly restores all 3
    summary = rb.rollback()
    assert not summary["errors"]
    assert not (tmp_workspace / "app" / "added.py").exists()
    assert "helper()" in (tmp_workspace / "app" / "main.py").read_text(encoding="utf-8")
    assert (tmp_workspace / "app" / "utils.py").exists()

    # If a rollback restore target is substituted with a symlink, rollback records error and refuses overwrite
    rb2 = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-rb-symlink")
    executor._apply_change(c_modify, tmp_workspace, rb2, [], [], [])
    with patch(
        "app.agents.path_safety.is_symlink_or_reparse_point",
        side_effect=lambda p: p.name == "main.py",
    ):
        rb2_res = rb2.rollback()
        assert len(rb2_res["errors"]) == 1
        assert "symlink" in rb2_res["errors"][0].lower()


def test_case_insensitive_ads_and_trailing_dot_aliasing_blocked(tmp_workspace):
    """Day 8.6 Task 2.1: case-variant protected dirs/names, ADS colons, and trailing dots/spaces rejected."""
    validator = PatchValidator(workspace_root=tmp_workspace)
    executor = CodeExecutorAgent()
    rb = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-alias")

    alias_targets = [
        "_ROLLBACK/evil.txt",
        ".GIT/config",
        "NODE_MODULES/pkg.js",
        "MANIFEST.JSON",
        "ID_RSA",
        ".env.",
        ".env ",
        "_rollback./evil.txt",
        "app/main.py:$DATA",
        "app/trailing_dot.",
        "app/trailing_space ",
    ]
    for bad in alias_targets:
        change = _make_code_change(target_file=bad)
        assert validator.validate(change).status == ValidationStatus.REJECTED, f"Validator failed to reject {bad!r}"
        with pytest.raises(ExecutionError):
            executor._apply_change(change, tmp_workspace, rb, [], [], [])


def test_rollback_backup_key_collision_avoided_and_manifest_symlink_blocked(tmp_workspace):
    """Day 8.6 Task 2.1: 'a_b.py' and 'a/b.py' backups do not collide, and manifest symlink fails closed."""
    (tmp_workspace / "app" / "a_b.py").write_text("ONE_ORIGINAL\n", encoding="utf-8")
    (tmp_workspace / "app" / "a").mkdir()
    (tmp_workspace / "app" / "a" / "b.py").write_text("TWO_ORIGINAL\n", encoding="utf-8")

    rb = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-collision")
    rb.record_before_modify("app/a_b.py")
    rb.record_before_modify("app/a/b.py")

    (tmp_workspace / "app" / "a_b.py").write_text("ONE_MODIFIED\n", encoding="utf-8")
    (tmp_workspace / "app" / "a" / "b.py").write_text("TWO_MODIFIED\n", encoding="utf-8")

    summary = rb.rollback()
    assert not summary["errors"]
    assert (tmp_workspace / "app" / "a_b.py").read_text(encoding="utf-8") == "ONE_ORIGINAL\n"
    assert (tmp_workspace / "app" / "a" / "b.py").read_text(encoding="utf-8") == "TWO_ORIGINAL\n"

    with patch(
        "app.agents.path_safety.is_symlink_or_reparse_point",
        side_effect=lambda p: p.name == "manifest.json",
    ):
        with pytest.raises(RollbackError, match="Symlink"):
            RollbackManager(workspace_root=tmp_workspace, execution_id="exec-collision")


def test_execution_workspace_clone_skips_symlinks_and_rejects_traversal_ids(tmp_path):
    """Day 8.6 Task 2.1: workspace ID traversal blocked and clone filters symlinks/reparse points."""
    executor = CodeExecutorAgent()
    with pytest.raises(ExecutionError, match="Invalid"):
        executor._get_source_repo_path("../outside")
    with pytest.raises(ExecutionError, match="Invalid"):
        executor._get_execution_workspace("valid-repo", "../../outside")

    src = tmp_path / "src_repo"
    src.mkdir()
    (src / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (src / "secret_link.txt").write_text("HOST_SECRET\n", encoding="utf-8")

    with patch(
        "app.agents.code_executor_agent.CodeExecutorAgent._get_execution_workspace",
        return_value=tmp_path / "exec_ws",
    ), patch(
        "app.agents.code_executor_agent.is_symlink_or_reparse_point",
        side_effect=lambda p: p.name == "secret_link.txt",
    ):
        ws = executor._create_execution_workspace("repo-1", "exec-1", src)
        assert (ws / "ok.py").exists()
        assert not (ws / "secret_link.txt").exists()


# ===========================================================================
# 18. Day 8.6 Task 4 — Target-File Awareness, Change Rules, Dependencies,
#     Testing Agent Dispatch & Calculator E2E Regression
# ===========================================================================


def _make_calculator_repo_zip() -> bytes:
    """Build a minimal calculator Python ZIP repository matching the Day 8.5 E2E fixture."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "calc.py",
            "def add(a: float, b: float) -> float:\n"
            "    return a + b\n\n"
            "def subtract(a: float, b: float) -> float:\n"
            "    return a - b\n",
        )
        zf.writestr("pytest.ini", "[pytest]\npythonpath = .\n")
        zf.writestr("requirements.txt", "pytest>=8.0.0\n")
    buf.seek(0)
    return buf.getvalue()


def _create_workspace_repo_with_plan(
    client: TestClient,
    zip_bytes: bytes,
    tasks: List[PlannedTask],
    *,
    user_request: str = "Add multiply/divide and tests for calculator",
):
    """Upload, index, create plan (with deterministic tasks), and approve it."""
    up = client.post(
        "/api/repository/upload",
        files={"file": ("calc_repo.zip", zip_bytes, "application/zip")},
    )
    assert up.status_code == 201, up.text
    repo_id = up.json()["repository_id"]

    idx = client.post(f"/api/repository/{repo_id}/index")
    assert idx.status_code == 200, idx.text

    with patch("app.agents.planning_agent.PlanningAgent.generate_plan", return_value=tasks):
        pl = client.post(
            f"/api/planning/{repo_id}/plan",
            json={"request": user_request},
        )
    assert pl.status_code == 201, pl.text
    plan_id = pl.json()["plan_id"]

    ap = client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve")
    assert ap.status_code == 200, ap.text
    return repo_id, plan_id


def test_task4_prompt_target_file_awareness_existing_missing_created_and_deleted(tmp_workspace):
    """Phase G 1, 2, 7, 8: Existing, missing, newly created, and deleted files annotated accurately from live workspace."""
    captured_prompts: List[str] = []
    mock_llm = MagicMock(spec=LLMService)

    def _capture_prompt(prompt, system_prompt="", **kwargs):
        captured_prompts.append(prompt)
        return json.dumps([
            {
                "task_id": "TASK-01",
                "change_type": "MODIFY",
                "target_file": "app/utils.py",
                "unified_diff": "--- a/app/utils.py\n+++ b/app/utils.py\n@@ -1,2 +1,2 @@\n def helper():\n-    return 'ok'\n+    return 'v2'\n",
                "new_content": None,
                "explanation": "ok",
                "expected_result": "ok",
            }
        ])

    mock_llm.generate_response.side_effect = _capture_prompt
    gen = CodeGenerationAgent(llm_service=mock_llm)
    repo_ctx = RepositoryContext(
        repository_id="r1",
        repository_name="r1",
        total_files=3,
        indexed_files=["app/main.py", "app/utils.py", "deleted_old.py"],
    )

    # 1 & 2: Existing + Missing target files (stale indexed_file_contents ignored for missing files!)
    stale_index = {"tests/test_calc.py": "# fabricated stale content", "deleted_old.py": "stale\n"}
    task1 = _make_planned_task(
        task_id="TASK-01",
        target_files=["app/utils.py", "tests/test_calc.py", ".env"],
    )
    gen.generate_changes(task1, repo_ctx, str(tmp_workspace), indexed_file_contents=stale_index)
    p1 = captured_prompts[-1]
    assert "app/utils.py: [EXISTS in workspace" in p1
    assert "### app/utils.py [EXISTS]" in p1
    assert "def helper():" in p1
    assert "tests/test_calc.py: [DOES NOT EXIST - use CREATE if creation is intended]" in p1
    assert "# fabricated stale content" not in p1
    assert ".env: [BLOCKED PATH" in p1

    # 7: File created by earlier task becomes visible as [EXISTS] to later task
    (tmp_workspace / "tests").mkdir(exist_ok=True)
    (tmp_workspace / "tests" / "test_calc.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
    task2 = _make_planned_task(task_id="TASK-02", target_files=["tests/test_calc.py"])
    gen.generate_changes(task2, repo_ctx, str(tmp_workspace))
    p2 = captured_prompts[-1]
    assert "tests/test_calc.py: [EXISTS in workspace" in p2
    assert "def test_add():" in p2

    # 8: File deleted by earlier task is recognized as [DOES NOT EXIST] even if repo index still had it
    (tmp_workspace / "app" / "utils.py").unlink()
    task3 = _make_planned_task(task_id="TASK-03", target_files=["app/utils.py"])
    gen.generate_changes(task3, repo_ctx, str(tmp_workspace), indexed_file_contents={"app/utils.py": "old index copy\n"})
    p3 = captured_prompts[-1]
    assert "app/utils.py: [DOES NOT EXIST - use CREATE if creation is intended]" in p3
    assert "old index copy" not in p3


def test_task4_change_type_enforcement_create_modify_delete(tmp_workspace):
    """Phase G 3, 4, 5, 6: CREATE missing succeeds; MODIFY/DELETE missing & CREATE existing rejected without workspace mutation."""
    validator = PatchValidator(workspace_root=tmp_workspace)
    executor = CodeExecutorAgent()
    rb = RollbackManager(workspace_root=tmp_workspace, execution_id="exec-rules")

    # 3: Authorized CREATE for a missing target passes & writes cleanly
    create_ok = _make_code_change(
        change_type=ChangeType.CREATE,
        target_file="tests/test_new.py",
        new_content="def test_ok():\n    assert 1 == 1\n",
    )
    assert validator.validate(create_ok).status == ValidationStatus.VALID
    executor._apply_change(create_ok, tmp_workspace, rb, [], [], [])
    assert (tmp_workspace / "tests" / "test_new.py").exists()

    # 4: MODIFY on missing target is REJECTED (never becomes CREATE)
    modify_missing = _make_code_change(
        change_type=ChangeType.MODIFY,
        target_file="tests/missing_test.py",
        unified_diff="--- a/tests/missing_test.py\n+++ b/tests/missing_test.py\n@@ -1 +1 @@\n-old\n+new\n",
        new_content=None,
    )
    res_mod_missing = validator.validate(modify_missing)
    assert res_mod_missing.status == ValidationStatus.REJECTED
    assert "does not exist" in (res_mod_missing.rejection_reason or "").lower()
    assert not (tmp_workspace / "tests" / "missing_test.py").exists()

    # 5: CREATE on an existing file is REJECTED and cannot overwrite via _apply_change
    original_main = (tmp_workspace / "app" / "main.py").read_text(encoding="utf-8")
    create_existing = _make_code_change(
        change_type=ChangeType.CREATE,
        target_file="app/main.py",
        new_content="# overwritten!\n",
    )
    res_create_existing = validator.validate(create_existing)
    assert res_create_existing.status == ValidationStatus.REJECTED
    assert "already exists" in (res_create_existing.rejection_reason or "").lower()
    with pytest.raises(ExecutionError, match="already exists"):
        executor._apply_change(create_existing, tmp_workspace, rb, [], [], [])
    assert (tmp_workspace / "app" / "main.py").read_text(encoding="utf-8") == original_main

    # 6: DELETE on a missing target is REJECTED
    delete_missing = _make_code_change(
        change_type=ChangeType.DELETE,
        target_file="app/nonexistent.py",
        new_content=None,
    )
    res_del_missing = validator.validate(delete_missing)
    assert res_del_missing.status == ValidationStatus.REJECTED
    assert "does not exist" in (res_del_missing.rejection_reason or "").lower()


def test_task4_dependency_failures_transitive_blocking_independent_tasks_and_cycle_rejection(tmp_path):
    """Phase G 9, 10, 11, 12, 13, 14, 15: Dependency failure, skipped dep, transitive block, independent execution, cycle/dup rejection."""
    settings = get_settings()
    repo_id = f"task4-deps-{uuid.uuid4().hex[:8]}"
    repo_dir = Path(settings.WORKSPACE_DIR) / repo_id
    repo_dir.mkdir(parents=True, exist_ok=True)
    try:
        (repo_dir / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
        CodeIndexer(settings).index_repository(repo_id)

        # 13: Invalid / cyclic / duplicate / self dependencies rejected at execution time without mutating workspace
        supervisor = SupervisorAgent()
        bad_plans = [
            ("unknown-dep", [PlannedTask(task_id="T1", title="Bad", description="d", assigned_agent="Developer Agent", expected_outcome="ok", dependencies=["MISSING"])]),
            ("self-dep", [PlannedTask(task_id="T1", title="Self", description="d", assigned_agent="Developer Agent", expected_outcome="ok", dependencies=["T1"])]),
            ("cycle", [
                PlannedTask(task_id="T1", title="A", description="d", assigned_agent="Developer Agent", expected_outcome="ok", dependencies=["T2"]),
                PlannedTask(task_id="T2", title="B", description="d", assigned_agent="Developer Agent", expected_outcome="ok", dependencies=["T1"]),
            ]),
            ("dup-id", [
                PlannedTask(task_id="T1", title="A", description="d", assigned_agent="Developer Agent", expected_outcome="ok"),
                PlannedTask(task_id="T1", title="B", description="d", assigned_agent="Developer Agent", expected_outcome="ok"),
            ]),
        ]
        executor_check = CodeExecutorAgent()
        for label, bad_tasks in bad_plans:
            bad_plan = _make_approved_plan(repo_id, tasks=bad_tasks)
            bad_plan.execution_order = []
            supervisor._save_plan(repo_id, bad_plan)
            with pytest.raises(ExecutionError, match="dependency|Duplicate|Circular|depend on itself"):
                executor_check.execute_plan(repo_id, bad_plan.plan_id, ExecutionRequest(confirm_execution=True))

        # 9, 11, 12, 14, 15: Failed task -> blocks direct & transitive dependents (0 LLM calls, 0 file mutations),
        # while independent task continues and overall status is PARTIALLY_COMPLETED.
        t1 = _make_planned_task("T1", target_files=["missing_modify.py"])
        t2 = PlannedTask(
            task_id="T2", title="Direct dependent", description="d", assigned_agent="Developer Agent",
            expected_outcome="ok", target_files=["dep1.py"], dependencies=["T1"],
        )
        t3 = PlannedTask(
            task_id="T3", title="Transitive dependent", description="d", assigned_agent="Developer Agent",
            expected_outcome="ok", target_files=["dep2.py"], dependencies=["T2"],
        )
        t_test = PlannedTask(
            task_id="T4", title="Blocked testing", description="d", assigned_agent="Testing Agent",
            expected_outcome="ok", target_files=[], dependencies=["T3"],
        )
        t_ind = PlannedTask(
            task_id="T5", title="Independent module", description="d", assigned_agent="Developer Agent",
            expected_outcome="ok", target_files=["independent.py"], dependencies=[],
        )

        plan = _make_approved_plan(repo_id, tasks=[t1, t2, t3, t_test, t_ind])
        plan.execution_order = [["T1", "T5"], ["T2"], ["T3"], ["T4"]]
        supervisor._save_plan(repo_id, plan)

        called_task_ids: List[str] = []
        mock_llm = MagicMock(spec=LLMService)

        def _llm_side_effect(prompt, **kwargs):
            if "Task: T1 " in prompt:
                called_task_ids.append("T1")
                # T1 emits invalid MODIFY targeting a missing file -> rejected, no mutation
                return json.dumps([{
                    "task_id": "T1",
                    "change_type": "MODIFY",
                    "target_file": "missing_modify.py",
                    "unified_diff": "--- a/missing_modify.py\n+++ b/missing_modify.py\n@@ -1 +1 @@\n-a\n+b\n",
                    "new_content": None,
                    "explanation": "invalid modify",
                    "expected_result": "fail",
                }])
            if "Task: T5 " in prompt:
                called_task_ids.append("T5")
                return json.dumps([{
                    "task_id": "T5",
                    "change_type": "CREATE",
                    "target_file": "independent.py",
                    "unified_diff": "",
                    "new_content": "INDEPENDENT = True\n",
                    "explanation": "create independent module",
                    "expected_result": "created",
                }])
            called_task_ids.append("UNEXPECTED_BLOCKED_CALL")
            raise AssertionError(f"Blocked task unexpectedly invoked LLM! Prompt: {prompt[:120]}")

        mock_llm.generate_response.side_effect = _llm_side_effect
        mock_runner = MagicMock()
        exec_agent = CodeExecutorAgent(
            code_gen_agent=CodeGenerationAgent(llm_service=mock_llm),
            test_runner=mock_runner,
        )

        resp = exec_agent.execute_plan(repo_id, plan.plan_id, ExecutionRequest(confirm_execution=True))
        assert resp.status == ExecutionStatus.PARTIALLY_COMPLETED
        assert set(called_task_ids) == {"T1", "T5"}  # T2, T3 never called LLM
        mock_runner.run_task_validation.assert_not_called()  # T4 never called TestRunner

        by_id = {r.task_id: r for r in resp.task_results}
        assert by_id["T1"].status == TaskExecutionStatus.FAILED
        assert by_id["T5"].status == TaskExecutionStatus.COMPLETED
        assert by_id["T2"].status == TaskExecutionStatus.SKIPPED and "T1" in (by_id["T2"].error_message or "")
        assert by_id["T3"].status == TaskExecutionStatus.SKIPPED and "T2" in (by_id["T3"].error_message or "")
        assert by_id["T4"].status == TaskExecutionStatus.SKIPPED and "T3" in (by_id["T4"].error_message or "")

        exec_ws = repo_dir / "executions" / resp.execution_id
        assert (exec_ws / "independent.py").exists()
        assert not (exec_ws / "missing_modify.py").exists()
        assert not (exec_ws / "dep1.py").exists()
        assert not (exec_ws / "dep2.py").exists()

        # 10: Explicitly SKIPPED dependency (unsupported agent) blocks downstream task & execution cannot be COMPLETED
        t_skip = PlannedTask(
            task_id="TS1", title="Manual review", description="d", assigned_agent="Custom Unsupported Agent",
            expected_outcome="ok", dependencies=[],
        )
        t_after = PlannedTask(
            task_id="TS2", title="After skipped", description="d", assigned_agent="Developer Agent",
            expected_outcome="ok", target_files=["after.py"], dependencies=["TS1"],
        )
        skip_plan = _make_approved_plan(repo_id, tasks=[t_skip, t_after])
        skip_plan.execution_order = [["TS1"], ["TS2"]]
        supervisor._save_plan(repo_id, skip_plan)

        mock_llm.reset_mock()
        resp_skip = exec_agent.execute_plan(repo_id, skip_plan.plan_id, ExecutionRequest(confirm_execution=True))
        assert resp_skip.status == ExecutionStatus.FAILED
        assert mock_llm.generate_response.call_count == 0
        skip_by_id = {r.task_id: r for r in resp_skip.task_results}
        assert skip_by_id["TS2"].status == TaskExecutionStatus.SKIPPED
        assert "TS1" in (skip_by_id["TS2"].error_message or "")
    finally:
        shutil.rmtree(repo_dir, ignore_errors=True)


def test_task4_calculator_end_to_end_deterministic_success_and_rollback(tmp_path):
    """Phase G 16, 17, 18, 19, 20 & Phase H: Full calculator workflow (upload->index->plan->execute->validate->rollback) + failing tests."""
    from app.agents.test_runner_agent import TestRunnerAgent
    from app.schemas.validation_schema import QualityGateDecision

    client = TestClient(app)
    calc_zip = _make_calculator_repo_zip()

    tasks = [
        PlannedTask(
            task_id="TASK-01",
            title="Inspect calculator module",
            description="Review existing calc.py functions.",
            assigned_agent="Code Analyst",
            target_files=["calc.py"],
            dependencies=[],
            expected_outcome="Inspected calculator module.",
        ),
        PlannedTask(
            task_id="TASK-02",
            title="Add multiply function to calc.py",
            description="Modify existing calc.py to add multiply(a, b).",
            assigned_agent="Developer Agent",
            target_files=["calc.py"],
            dependencies=["TASK-01"],
            expected_outcome="calc.py contains multiply.",
        ),
        PlannedTask(
            task_id="TASK-03",
            title="Create unit tests in tests/test_calc.py",
            description="Create tests/test_calc.py verifying add, subtract, and multiply.",
            assigned_agent="Developer Agent",
            target_files=["tests/test_calc.py"],
            dependencies=["TASK-02"],
            expected_outcome="tests/test_calc.py created.",
        ),
        PlannedTask(
            task_id="TASK-04",
            title="Run automated test suite",
            description="Execute pytest against the updated workspace in Docker sandbox.",
            assigned_agent="Testing Agent",
            target_files=[],
            dependencies=["TASK-02", "TASK-03"],
            expected_outcome="All calculator tests pass.",
        ),
        PlannedTask(
            task_id="TASK-05",
            title="Final architectural review",
            description="Review calculator changes.",
            assigned_agent="Code Review Agent",
            target_files=["calc.py", "tests/test_calc.py"],
            dependencies=["TASK-04"],
            expected_outcome="Code review signed off.",
        ),
    ]

    seen_workspaces_in_sandbox: List[Path] = []
    sandbox_call_count = [0]

    repo_id = None
    fail_repo_id = None
    settings = get_settings()

    def _mock_llm_gen(prompt, system_prompt="", **kwargs):
        if "Task: TASK-02 " in prompt:
            assert "calc.py: [EXISTS in workspace" in prompt
            return json.dumps([{
                "task_id": "TASK-02",
                "change_type": "MODIFY",
                "target_file": "calc.py",
                "unified_diff": (
                    "--- a/calc.py\n"
                    "+++ b/calc.py\n"
                    "@@ -4,2 +4,5 @@\n"
                    " def subtract(a: float, b: float) -> float:\n"
                    "     return a - b\n"
                    "+\n"
                    "+def multiply(a: float, b: float) -> float:\n"
                    "+    return a * b\n"
                ),
                "new_content": None,
                "explanation": "Add multiply to calc.py.",
                "expected_result": "multiply added",
            }])
        if "Task: TASK-03 " in prompt:
            # Target file does not exist -> explicit annotation; modified calc.py from TASK-02 IS visible
            assert "tests/test_calc.py: [DOES NOT EXIST - use CREATE if creation is intended]" in prompt
            assert "def multiply(" in prompt
            return json.dumps([{
                "task_id": "TASK-03",
                "change_type": "CREATE",
                "target_file": "tests/test_calc.py",
                "unified_diff": "",
                "new_content": (
                    "from calc import add, subtract, multiply\n\n"
                    "def test_add():\n    assert add(2, 3) == 5\n\n"
                    "def test_subtract():\n    assert subtract(5, 2) == 3\n\n"
                    "def test_multiply():\n    assert multiply(3, 4) == 12\n"
                ),
                "explanation": "Create missing calculator test file.",
                "expected_result": "tests/test_calc.py created",
            }])
        return "Deterministic mocked summary."

    def _mock_sandbox_run(workspace_path, command, framework, execution_id=None, **kwargs):
        sandbox_call_count[0] += 1
        ws = Path(workspace_path)
        seen_workspaces_in_sandbox.append(ws)
        # 17: Test execution receives the isolated execution workspace containing BOTH edits!
        assert (ws / "tests" / "test_calc.py").is_file()
        assert "def multiply(" in (ws / "calc.py").read_text(encoding="utf-8")
        res = MagicMock()
        res.exit_code = 0
        res.timed_out = False
        res.oom_killed = False
        res.stdout = "============ 3 passed in 0.10s ============\n"
        res.stderr = ""
        res.duration_seconds = 0.1
        res.docker_image = "devpilot/python-test-runner:3.11.9"
        return res

    try:
        with patch("app.services.llm_service.LLMService.generate_response", side_effect=_mock_llm_gen), \
             patch("app.agents.test_runner_agent.SandboxManager") as MockSB:
            repo_id, plan_id = _create_workspace_repo_with_plan(client, calc_zip, tasks)
            repo_dir = Path(settings.WORKSPACE_DIR) / repo_id
            MockSB.return_value.run.side_effect = _mock_sandbox_run

            exec_res = client.post(
                f"/api/execution/{repo_id}/plan/{plan_id}/execute",
                json={"confirm_execution": True, "execution_notes": "Phase H deterministic E2E"},
            )
            assert exec_res.status_code == 202, exec_res.text
            exec_data = exec_res.json()
            assert exec_data["status"] == "COMPLETED"
            assert "calc.py" in exec_data["files_modified"]
            assert "tests/test_calc.py" in exec_data["files_created"]
            by_id = {r["task_id"]: r for r in exec_data["task_results"]}
            assert by_id["TASK-02"]["status"] == "COMPLETED"
            assert by_id["TASK-03"]["status"] == "COMPLETED"
            assert by_id["TASK-04"]["status"] == "COMPLETED"

            exec_id = exec_data["execution_id"]
            assert sandbox_call_count[0] == 1
            assert seen_workspaces_in_sandbox[0] == (repo_dir / "executions" / exec_id).resolve()

            # Calling validation endpoint afterwards fulfills without duplicating sandbox test execution
            val_res = client.post(f"/api/validation/{repo_id}/{exec_id}/run")
            assert val_res.status_code == 202, val_res.text
            assert val_res.json()["quality_gate_decision"] == "PASSED"
            assert sandbox_call_count[0] == 1  # NOT re-executed!

            # Calling validation endpoint a second time rejects duplicate
            dup_val = client.post(f"/api/validation/{repo_id}/{exec_id}/run")
            assert dup_val.status_code == 400

            # Full report accessible
            rep = client.get(f"/api/validation/{repo_id}/{exec_id}/report")
            assert rep.status_code == 200
            assert rep.json()["quality_gate_decision"] == "PASSED"
            assert rep.json()["parsed_result"]["passed"] == 3

            # 19: Rollback restores modified calc.py & removes created tests/test_calc.py
            rb_res = client.post(f"/api/execution/{repo_id}/{exec_id}/rollback")
            assert rb_res.status_code == 200, rb_res.text
            assert rb_res.json()["rollback_status"] == "ROLLED_BACK"
            exec_ws = repo_dir / "executions" / exec_id
            assert not (exec_ws / "tests" / "test_calc.py").exists()
            assert "def multiply" not in (exec_ws / "calc.py").read_text(encoding="utf-8")

            # 18: Failed tests in Testing Agent cannot produce PASSED quality gate or COMPLETED execution
            fail_repo_id, fail_plan_id = _create_workspace_repo_with_plan(client, calc_zip, tasks)

            def _mock_fail_sandbox(workspace_path, command, framework, execution_id=None, **kwargs):
                res = MagicMock()
                res.exit_code = 1
                res.timed_out = False
                res.oom_killed = False
                res.stdout = "============ 2 passed, 1 failed in 0.12s ============\n"
                res.stderr = ""
                res.duration_seconds = 0.12
                res.docker_image = "devpilot/python-test-runner:3.11.9"
                return res

            MockSB.return_value.run.side_effect = _mock_fail_sandbox
            fail_exec = client.post(
                f"/api/execution/{fail_repo_id}/plan/{fail_plan_id}/execute",
                json={"confirm_execution": True},
            )
            assert fail_exec.status_code == 202, fail_exec.text
            fail_data = fail_exec.json()
            assert fail_data["status"] == "PARTIALLY_COMPLETED"
            fail_by_id = {r["task_id"]: r for r in fail_data["task_results"]}
            assert fail_by_id["TASK-04"]["status"] == "FAILED"
            assert "FAILED" in (fail_by_id["TASK-04"]["error_message"] or "")

            fail_rep = client.get(f"/api/validation/{fail_repo_id}/{fail_data['execution_id']}/report")
            assert fail_rep.status_code == 200
            assert fail_rep.json()["quality_gate_decision"] == "FAILED"
    finally:
        for rid in (repo_id, fail_repo_id):
            if rid:
                shutil.rmtree(Path(settings.WORKSPACE_DIR) / rid, ignore_errors=True)


def test_task5_workspace_cloning_preserves_legitimate_json_and_excludes_protected_metadata(tmp_path):
    """Day 8.6 Task 5 Phase B & H 1-3: package.json & project configs survive cloning; internal metadata & secrets stay excluded."""
    src_repo = tmp_path / "src_node_repo"
    (src_repo / "src" / "config").mkdir(parents=True)
    (src_repo / ".git").mkdir()
    (src_repo / "node_modules" / "left-pad").mkdir(parents=True)
    (src_repo / "_rollback" / "exec-0").mkdir(parents=True)
    (src_repo / "plans").mkdir()
    (src_repo / "executions" / "old").mkdir(parents=True)
    (src_repo / "validations").mkdir()

    # Legitimate project JSON / config files
    (src_repo / "package.json").write_text('{"name":"node-app","scripts":{"test":"vitest"}}\n', encoding="utf-8")
    (src_repo / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
    (src_repo / "tsconfig.json").write_text('{"compilerOptions":{"strict":true}}\n', encoding="utf-8")
    (src_repo / "jest.config.json").write_text('{"testEnvironment":"node"}\n', encoding="utf-8")
    (src_repo / "src" / "config" / "app.json").write_text('{"feature":true}\n', encoding="utf-8")

    # Protected internal DevPilot metadata & secret files
    for internal_name in (
        "code_index.json",
        "symbols.json",
        "dependency_graph.json",
        "devpilot_analysis.json",
        "manifest.json",
        "execution_state.json",
        ".execution.lock",
        ".env",
        ".env.production",
        "id_rsa",
        "cert.pem",
    ):
        (src_repo / internal_name).write_text("SECRET_OR_INTERNAL\n", encoding="utf-8")

    (src_repo / "src" / ".env.local").write_text("API_KEY=secret\n", encoding="utf-8")
    (src_repo / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (src_repo / "node_modules" / "left-pad" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (src_repo / "_rollback" / "exec-0" / "manifest.json").write_text("{}\n", encoding="utf-8")
    (src_repo / "plans" / "plan-1.json").write_text("{}\n", encoding="utf-8")
    (src_repo / "executions" / "old" / "state.json").write_text("{}\n", encoding="utf-8")
    (src_repo / "validations" / "val-1.json").write_text("{}\n", encoding="utf-8")

    executor = CodeExecutorAgent()
    exec_dest = tmp_path / "exec_ws_out"
    with patch(
        "app.agents.code_executor_agent.CodeExecutorAgent._get_execution_workspace",
        return_value=exec_dest,
    ):
        ws = executor._create_execution_workspace("repo-node-1", "exec-node-1", src_repo)

    # Legitimate JSON & config files preserved
    assert (ws / "package.json").is_file()
    assert (ws / "package-lock.json").is_file()
    assert (ws / "tsconfig.json").is_file()
    assert (ws / "jest.config.json").is_file()
    assert (ws / "src" / "config" / "app.json").is_file()

    # Protected internal metadata, secrets, and directories excluded
    for excluded_rel in (
        "code_index.json",
        "symbols.json",
        "dependency_graph.json",
        "devpilot_analysis.json",
        "manifest.json",
        "execution_state.json",
        ".execution.lock",
        ".env",
        ".env.production",
        "id_rsa",
        "cert.pem",
        "src/.env.local",
        ".git",
        "node_modules",
        "_rollback",
        "plans",
        "executions",
        "validations",
    ):
        assert not (ws / excluded_rel).exists(), f"Protected/internal entry leaked into clone: {excluded_rel}"

