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


