"""Code Executor Agent for DevPilot AI.

Applies validated patches to an isolated working copy of the uploaded
repository and records the execution lifecycle, per-task results, and all
file changes.  Rollback is delegated to RollbackManager.

Security invariants enforced here:
- Execution is blocked unless the plan has APPROVED status.
- Execution is blocked unless the caller sets confirm_execution=True.
- Duplicate execution of the same plan is rejected.
- All file writes go through path-validated helpers.
- No arbitrary shell commands are run.
- The original uploaded repository directory (workspace/<repo_id>/) is
  NEVER touched.  Execution operates on an isolated copy inside:
      workspace/<repo_id>/executions/<execution_id>/
- Automated test runners and arbitrary shell execution are NOT enabled
  in Day 5.  This limitation is documented in README.
"""

import json
import logging
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from app.agents.code_generation_agent import CodeGenerationAgent, get_code_generation_agent
from app.agents.patch_validator import (
    PatchValidator,
    PROTECTED_DIRS,
    PROTECTED_EXTENSIONS,
    PROTECTED_NAMES,
    check_protected_relative_path,
)
from app.agents.path_safety import (
    is_symlink_or_reparse_point,
    normalize_relative_target,
    resolve_safe_workspace_target,
    safe_delete_file,
    safe_modify_text,
    safe_write_bytes,
)
from app.agents.rollback_manager import RollbackManager, RollbackError
from app.agents.supervisor_agent import SupervisorAgent, get_supervisor_agent
from app.agents.task_router import TaskRouter
from app.agents.test_runner_agent import TestRunnerAgent, get_validation_runner
from app.core.config import Settings, get_settings
from app.schemas.execution_schema import (
    ChangeType,
    CodeChange,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
    ExecutionStatusResponse,
    PatchValidationResult,
    RollbackResponse,
    TaskExecutionResult,
    TaskExecutionStatus,
    ValidationStatus,
)
from app.schemas.planning_schema import ExecutionPlanResponse, PlannedTask, RepositoryContext
from app.schemas.validation_schema import QualityGateDecision, ValidationRecord

logger = logging.getLogger(__name__)

# Subdirectory inside workspace used for all execution copies
_EXECUTIONS_DIR = "executions"
# Filename that persists execution state
_EXECUTION_STATE_FILENAME = "execution_state.json"

# Security-aware execution workspace clone exclusions
_CLONE_EXCLUDED_DIRS_LOWER: Set[str] = {
    d.lower() for d in PROTECTED_DIRS
} | {"validations"}
_CLONE_ROOT_METADATA_FILES_LOWER: Set[str] = {
    "code_index.json",
    "symbols.json",
    "dependency_graph.json",
    "devpilot_analysis.json",
    "manifest.json",
    "execution_state.json",
    ".execution.lock",
}
_CLONE_PROTECTED_NAMES_LOWER: Set[str] = {n.lower() for n in PROTECTED_NAMES}
_CLONE_PROTECTED_EXTENSIONS_LOWER: Set[str] = {e.lower() for e in PROTECTED_EXTENSIONS}


class ExecutionError(Exception):
    """Raised for recoverable execution-level errors."""


class CodeExecutorAgent:
    """Applies validated patches from an approved plan to an isolated workspace copy.

    One instance per FastAPI application; execution state is persisted to disk
    so that GET /status and POST /rollback work after the original HTTP request
    completes.
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        supervisor: Optional[SupervisorAgent] = None,
        code_gen_agent: Optional[CodeGenerationAgent] = None,
        test_runner: Optional[TestRunnerAgent] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.supervisor = supervisor or get_supervisor_agent()
        self.code_gen_agent = code_gen_agent or get_code_generation_agent()
        self.test_runner = test_runner
        self._active_repo_locks: Dict[str, threading.Lock] = {}
        self._lock_registry_mutex = threading.Lock()

    def _get_test_runner(self) -> TestRunnerAgent:
        if self.test_runner is not None:
            return self.test_runner
        default_runner = get_validation_runner()
        if str(Path(default_runner.settings.WORKSPACE_DIR).resolve()) == str(
            Path(self.settings.WORKSPACE_DIR).resolve()
        ):
            return default_runner
        return TestRunnerAgent(settings=self.settings)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def execute_plan(
        self,
        repository_id: str,
        plan_id: str,
        execution_request: ExecutionRequest,
    ) -> ExecutionResponse:
        """Execute an approved plan against an isolated workspace copy.

        Args:
            repository_id: Repository workspace UUID.
            plan_id: Approved plan UUID.
            execution_request: Must have confirm_execution=True.

        Returns:
            ExecutionResponse with full task results.

        Raises:
            ExecutionError: If pre-conditions are not satisfied.
        """
        # Concurrency guard: serialize executions per repository workspace
        with self._lock_registry_mutex:
            if repository_id not in self._active_repo_locks:
                self._active_repo_locks[repository_id] = threading.Lock()
            repo_lock = self._active_repo_locks[repository_id]

        acquired = repo_lock.acquire(blocking=False)
        if not acquired:
            raise ExecutionError(
                f"An execution is currently in progress for repository '{repository_id}'. "
                "Concurrent executions on the same repository workspace are not permitted."
            )

        try:
            return self._execute_plan_locked(
                repository_id=repository_id,
                plan_id=plan_id,
                execution_request=execution_request,
            )
        finally:
            repo_lock.release()

    def _execute_plan_locked(
        self,
        repository_id: str,
        plan_id: str,
        execution_request: ExecutionRequest,
    ) -> ExecutionResponse:
        # --- Pre-condition checks ---
        if not execution_request.confirm_execution:
            raise ExecutionError(
                "Execution not confirmed. Set confirm_execution=true to proceed."
            )

        plan = self.supervisor.get_plan(repository_id, plan_id)

        if plan.approval_status != "APPROVED":
            raise ExecutionError(
                f"Plan '{plan_id}' is in status '{plan.approval_status}'. "
                "Only APPROVED plans may be executed."
            )

        # Duplicate execution guard
        if self._has_existing_execution(repository_id, plan_id):
            raise ExecutionError(
                f"An execution for plan '{plan_id}' already exists. "
                "Duplicate execution of the same plan is not permitted. "
                "Retrieve the existing execution or rollback before retrying."
            )

        # Dependency graph validation BEFORE mutating filesystem or creating execution workspace
        try:
            computed_stages = TaskRouter().validate_and_compute_stages(plan.tasks)
        except ValueError as exc:
            raise ExecutionError(f"Invalid plan task dependency graph: {exc}") from exc

        execution_id = str(uuid.uuid4())
        started_at = datetime.now(timezone.utc).isoformat()

        # Create isolated workspace copy
        source_repo_path = self._get_source_repo_path(repository_id)
        exec_workspace = self._create_execution_workspace(
            repository_id, execution_id, source_repo_path
        )

        # Initialise response skeleton
        response = ExecutionResponse(
            execution_id=execution_id,
            plan_id=plan_id,
            repository_id=repository_id,
            status=ExecutionStatus.GENERATING,
            total_tasks=len(plan.tasks),
            started_at=started_at,
        )
        self._persist_execution(repository_id, plan_id, execution_id, response)

        # Repo context for CodeGenerationAgent
        repo_context = self._build_repo_context(plan, repository_id)

        # Set of approved task IDs for the validator
        approved_task_ids: Set[str] = {t.task_id for t in plan.tasks}

        # Validator bound to the isolated workspace
        validator = PatchValidator(workspace_root=exec_workspace)
        rollback_mgr = RollbackManager(
            workspace_root=exec_workspace, execution_id=execution_id
        )

        task_results: List[TaskExecutionResult] = []
        files_created: List[str] = []
        files_modified: List[str] = []
        files_deleted: List[str] = []

        tasks_by_id: Dict[str, PlannedTask] = {t.task_id: t for t in plan.tasks}
        ordered_task_ids = self._resolve_execution_order(
            plan=plan, tasks_by_id=tasks_by_id, computed_stages=computed_stages
        )

        task_outcomes: Dict[str, TaskExecutionResult] = {}
        pre_satisfied_planning_tasks: Set[str] = set()
        blocked_task_ids: Set[str] = set()
        workspace_mutation_seq = 0
        last_tested_mutation_seq: Optional[int] = None
        last_validation_record: Optional[ValidationRecord] = None
        active_runner: Optional[TestRunnerAgent] = None

        for task_id in ordered_task_ids:
            task = tasks_by_id.get(task_id)
            if task is None:
                continue

            # 1. Dependency gate: block if any prerequisite failed, was blocked/skipped, or is unresolved
            block_reason = self._check_task_dependencies(
                task=task,
                task_outcomes=task_outcomes,
                pre_satisfied_planning_tasks=pre_satisfied_planning_tasks,
            )
            if block_reason:
                now_iso = datetime.now(timezone.utc).isoformat()
                blocked_result = TaskExecutionResult(
                    task_id=task.task_id,
                    task_title=task.title,
                    status=TaskExecutionStatus.SKIPPED,
                    error_message=block_reason,
                    started_at=now_iso,
                    completed_at=now_iso,
                )
                task_results.append(blocked_result)
                task_outcomes[task.task_id] = blocked_result
                blocked_task_ids.add(task.task_id)
                logger.warning(
                    "Task %s blocked before execution: %s", task.task_id, block_reason
                )
                continue

            role = (task.assigned_agent or "").strip().lower()

            # 2. Dispatch Developer Agent tasks
            if role == "developer agent":
                task_result = self._execute_task(
                    task=task,
                    repo_context=repo_context,
                    exec_workspace=exec_workspace,
                    validator=validator,
                    rollback_mgr=rollback_mgr,
                    approved_task_ids=approved_task_ids,
                    files_created=files_created,
                    files_modified=files_modified,
                    files_deleted=files_deleted,
                )
                if (
                    task_result.status == TaskExecutionStatus.COMPLETED
                    and task_result.changes_applied
                ):
                    workspace_mutation_seq += 1
                task_results.append(task_result)
                task_outcomes[task.task_id] = task_result
                continue

            # 3. Dispatch Testing Agent tasks through TestRunnerAgent + SandboxManager
            if role == "testing agent":
                has_prior_problem = bool(blocked_task_ids) or any(
                    r.status == TaskExecutionStatus.FAILED for r in task_results
                )
                pre_val_status = (
                    ExecutionStatus.PARTIALLY_COMPLETED
                    if has_prior_problem
                    else ExecutionStatus.COMPLETED
                )
                runner = active_runner or self._get_test_runner()
                active_runner = runner
                if (
                    last_validation_record is not None
                    and last_tested_mutation_seq == workspace_mutation_seq
                ):
                    record = last_validation_record
                else:
                    record = runner.run_task_validation(
                        repository_id=repository_id,
                        execution_id=execution_id,
                        task_id=task.task_id,
                        pre_validation_status=pre_val_status,
                    )
                    last_tested_mutation_seq = workspace_mutation_seq
                    last_validation_record = record

                task_result = self._validation_record_to_task_result(task, record)
                task_results.append(task_result)
                task_outcomes[task.task_id] = task_result
                continue

            # 4. Pre-execution planning analysis already satisfied in SupervisorAgent.create_plan
            now_iso = datetime.now(timezone.utc).isoformat()
            if role == "code analyst" and plan.repository_analysis is not None:
                pre_satisfied_planning_tasks.add(task.task_id)
                skip_result = TaskExecutionResult(
                    task_id=task.task_id,
                    task_title=task.title,
                    status=TaskExecutionStatus.SKIPPED,
                    started_at=now_iso,
                    completed_at=now_iso,
                )
                task_results.append(skip_result)
                task_outcomes[task.task_id] = skip_result
                continue

            # 5. Advisory review / unsupported roles
            skip_msg = (
                None
                if role in ("code review agent", "planning agent", "risk analyzer")
                else f"Unsupported assigned agent role '{task.assigned_agent}'."
            )
            skip_result = TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                status=TaskExecutionStatus.SKIPPED,
                error_message=skip_msg,
                started_at=now_iso,
                completed_at=now_iso,
            )
            task_results.append(skip_result)
            task_outcomes[task.task_id] = skip_result

        # Determine accurate final execution status
        advisory_non_exec_roles = {"code review agent", "planning agent", "risk analyzer"}
        completed = sum(
            1 for r in task_results if r.status == TaskExecutionStatus.COMPLETED
        )
        failed = sum(
            1 for r in task_results if r.status == TaskExecutionStatus.FAILED
        )
        blocked_or_unrun_required = sum(
            1
            for r in task_results
            if r.status == TaskExecutionStatus.SKIPPED
            and (
                r.task_id in blocked_task_ids
                or (
                    r.task_id not in pre_satisfied_planning_tasks
                    and (tasks_by_id[r.task_id].assigned_agent or "").strip().lower()
                    not in advisory_non_exec_roles
                )
            )
        )

        top_level_error: Optional[str] = None
        if failed == 0 and blocked_or_unrun_required == 0 and completed > 0:
            overall_status = ExecutionStatus.COMPLETED
        elif completed > 0 and (failed > 0 or blocked_or_unrun_required > 0):
            overall_status = ExecutionStatus.PARTIALLY_COMPLETED
        else:
            overall_status = ExecutionStatus.FAILED
            if failed == 0:
                top_level_error = (
                    "Execution did not complete any required tasks "
                    "(tasks were skipped or blocked)."
                )

        completed_at = datetime.now(timezone.utc).isoformat()

        response = ExecutionResponse(
            execution_id=execution_id,
            plan_id=plan_id,
            repository_id=repository_id,
            status=overall_status,
            task_results=task_results,
            files_created=files_created,
            files_modified=files_modified,
            files_deleted=files_deleted,
            total_tasks=len(plan.tasks),
            completed_tasks=completed,
            failed_tasks=failed,
            error_message=top_level_error,
            started_at=started_at,
            completed_at=completed_at,
        )
        self._persist_execution(repository_id, plan_id, execution_id, response)

        if last_validation_record is not None and active_runner is not None:
            active_runner.sync_execution_outcome(repository_id, execution_id, overall_status)

        logger.info(
            "Execution %s completed with status %s (%d completed, %d failed).",
            execution_id,
            overall_status,
            completed,
            failed,
        )
        return response

    def get_execution_status(
        self, repository_id: str, execution_id: str
    ) -> ExecutionStatusResponse:
        """Return a lightweight status summary for an execution run."""
        response = self._load_execution_by_id(repository_id, execution_id)

        total_changed = (
            len(response.files_created)
            + len(response.files_modified)
            + len(response.files_deleted)
        )
        can_rollback = response.status not in (
            ExecutionStatus.ROLLED_BACK,
            ExecutionStatus.ROLLING_BACK,
            ExecutionStatus.PENDING,
            ExecutionStatus.GENERATING,
        ) and total_changed > 0

        return ExecutionStatusResponse(
            execution_id=response.execution_id,
            plan_id=response.plan_id,
            repository_id=response.repository_id,
            status=response.status,
            total_tasks=response.total_tasks,
            completed_tasks=response.completed_tasks,
            failed_tasks=response.failed_tasks,
            files_changed=total_changed,
            can_rollback=can_rollback,
            started_at=response.started_at,
            completed_at=response.completed_at,
        )

    def rollback_execution(
        self, repository_id: str, execution_id: str
    ) -> RollbackResponse:
        """Roll back all changes applied by an execution run."""
        with self._lock_registry_mutex:
            if repository_id not in self._active_repo_locks:
                self._active_repo_locks[repository_id] = threading.Lock()
            repo_lock = self._active_repo_locks[repository_id]

        acquired = repo_lock.acquire(blocking=False)
        if not acquired:
            raise ExecutionError(
                f"An operation is currently in progress for repository '{repository_id}'. "
                "Concurrent operations on the same repository workspace are not permitted."
            )

        try:
            return self._rollback_execution_locked(repository_id, execution_id)
        finally:
            repo_lock.release()

    def _rollback_execution_locked(
        self, repository_id: str, execution_id: str
    ) -> RollbackResponse:
        """Internal locked implementation of rollback_execution."""
        response = self._load_execution_by_id(repository_id, execution_id)

        if response.status == ExecutionStatus.ROLLED_BACK:
            raise ExecutionError(
                f"Execution '{execution_id}' has already been rolled back."
            )

        exec_workspace = self._get_execution_workspace(repository_id, execution_id)
        rollback_mgr = RollbackManager(
            workspace_root=exec_workspace, execution_id=execution_id
        )

        if rollback_mgr.is_rolled_back:
            raise ExecutionError(
                f"Execution '{execution_id}' has already been rolled back."
            )

        # Update status to ROLLING_BACK
        response.status = ExecutionStatus.ROLLING_BACK
        self._persist_execution(
            repository_id, response.plan_id, execution_id, response
        )

        rolled_back_at = datetime.now(timezone.utc).isoformat()
        result = rollback_mgr.rollback()

        rollback_status = "ROLLED_BACK"
        if result["errors"]:
            rollback_status = (
                "PARTIAL_ROLLBACK"
                if result["files_restored"] or result["files_removed"]
                else "ROLLBACK_FAILED"
            )

        # Update persistent state
        response.status = ExecutionStatus.ROLLED_BACK
        self._persist_execution(
            repository_id, response.plan_id, execution_id, response
        )

        logger.info(
            "Rollback for execution %s: status=%s, restored=%d, removed=%d, errors=%d.",
            execution_id,
            rollback_status,
            len(result["files_restored"]),
            len(result["files_removed"]),
            len(result["errors"]),
        )

        return RollbackResponse(
            execution_id=execution_id,
            plan_id=response.plan_id,
            repository_id=repository_id,
            rollback_status=rollback_status,
            status=rollback_status,
            files_restored=result["files_restored"],
            files_removed=result["files_removed"],
            errors=result["errors"],
            rolled_back_at=result["rolled_back_at"],
            message=(
                "Rollback completed successfully."
                if not result["errors"]
                else f"Rollback completed with {len(result['errors'])} error(s)."
            ),
        )

    # ------------------------------------------------------------------
    # Dependency ordering, validation, and testing dispatch helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_execution_order(
        plan: ExecutionPlanResponse,
        tasks_by_id: Dict[str, PlannedTask],
        computed_stages: List[List[str]],
    ) -> List[str]:
        """Use plan.execution_order if topologically valid, else fall back to computed_stages."""
        topo_order = [tid for stage in computed_stages for tid in stage]
        candidate: List[str] = []
        seen: Set[str] = set()
        for stage in plan.execution_order:
            for tid in stage:
                if tid in tasks_by_id and tid not in seen:
                    candidate.append(tid)
                    seen.add(tid)
        for tid in topo_order:
            if tid not in seen:
                candidate.append(tid)
                seen.add(tid)

        position = {tid: idx for idx, tid in enumerate(candidate)}
        for tid in candidate:
            for dep in tasks_by_id[tid].dependencies:
                if dep not in position or position[dep] >= position[tid]:
                    return topo_order
        return candidate

    @staticmethod
    def _check_task_dependencies(
        task: PlannedTask,
        task_outcomes: Dict[str, TaskExecutionResult],
        pre_satisfied_planning_tasks: Set[str],
    ) -> Optional[str]:
        """Return a descriptive block reason if any dependency did not succeed."""
        for dep_id in task.dependencies:
            if dep_id in pre_satisfied_planning_tasks:
                continue
            dep_res = task_outcomes.get(dep_id)
            if dep_res is None:
                return f"Blocked: prerequisite dependency '{dep_id}' is unresolved."
            if dep_res.status == TaskExecutionStatus.COMPLETED:
                continue
            if dep_res.status == TaskExecutionStatus.FAILED:
                detail = dep_res.error_message or "task failed"
                return f"Blocked: prerequisite dependency '{dep_id}' failed ({detail})."
            if dep_res.error_message and dep_res.error_message.startswith("Blocked:"):
                return (
                    f"Blocked: transitive prerequisite dependency '{dep_id}' was blocked "
                    f"({dep_res.error_message})."
                )
            return (
                f"Blocked: prerequisite dependency '{dep_id}' was skipped/not completed "
                f"(status={dep_res.status.value})."
            )
        return None

    @staticmethod
    def _validation_record_to_task_result(
        task: PlannedTask, record: ValidationRecord
    ) -> TaskExecutionResult:
        """Convert a ValidationRecord produced by TestRunnerAgent into a TaskExecutionResult."""
        now_iso = datetime.now(timezone.utc).isoformat()
        if record.quality_gate_decision == QualityGateDecision.PASSED:
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                status=TaskExecutionStatus.COMPLETED,
                started_at=record.created_at,
                completed_at=record.completed_at or now_iso,
            )

        details: List[str] = [
            f"Quality gate decision: {record.quality_gate_decision.value}",
            f"framework={record.framework.value}",
        ]
        if record.blocked_reason:
            details.append(record.blocked_reason)
        if record.oom_killed:
            details.append("container OOM killed")
        if record.timed_out:
            details.append("sandbox timed out")
        if record.parsed_result:
            details.append(
                f"passed={record.parsed_result.passed}, failed={record.parsed_result.failed}, errors={record.parsed_result.errors}"
            )
        if record.exit_code is not None:
            details.append(f"exit_code={record.exit_code}")

        return TaskExecutionResult(
            task_id=task.task_id,
            task_title=task.title,
            status=TaskExecutionStatus.FAILED,
            error_message="; ".join(details),
            started_at=record.created_at,
            completed_at=record.completed_at or now_iso,
        )

    # ------------------------------------------------------------------
    # Task execution
    # ------------------------------------------------------------------

    def _execute_task(
        self,
        task: PlannedTask,
        repo_context: RepositoryContext,
        exec_workspace: Path,
        validator: PatchValidator,
        rollback_mgr: RollbackManager,
        approved_task_ids: Set[str],
        files_created: List[str],
        files_modified: List[str],
        files_deleted: List[str],
    ) -> TaskExecutionResult:
        started_at = datetime.now(timezone.utc).isoformat()

        # 1. Generate changes
        changes = self.code_gen_agent.generate_changes(
            task=task,
            repo_context=repo_context,
            workspace_path=str(exec_workspace),
        )

        if not changes:
            gen_err = getattr(self.code_gen_agent, "last_error", None) or "LLM generation returned no actionable changes."
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                status=TaskExecutionStatus.FAILED,
                error_message=f"Code generation failed: {gen_err}",
                started_at=started_at,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

        # 2. Validate all changes
        validation_results = validator.validate_batch(changes, approved_task_ids)
        invalid = [r for r in validation_results if r.status != ValidationStatus.VALID]

        if invalid:
            reasons = "; ".join(r.rejection_reason or "unknown" for r in invalid)
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                status=TaskExecutionStatus.FAILED,
                validation_results=validation_results,
                error_message=f"Patch validation failed: {reasons}",
                started_at=started_at,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

        # 3. Apply valid changes
        applied: List[str] = []
        apply_errors: List[str] = []

        for change in changes:
            try:
                self._apply_change(
                    change=change,
                    exec_workspace=exec_workspace,
                    rollback_mgr=rollback_mgr,
                    files_created=files_created,
                    files_modified=files_modified,
                    files_deleted=files_deleted,
                )
                applied.append(change.target_file)
            except Exception as exc:
                apply_errors.append(
                    f"Failed to apply change to '{change.target_file}': {exc}"
                )
                logger.error(
                    "Apply error for task %s, file '%s': %s",
                    task.task_id,
                    change.target_file,
                    exc,
                )

        status = (
            TaskExecutionStatus.COMPLETED
            if not apply_errors
            else TaskExecutionStatus.FAILED
        )

        return TaskExecutionResult(
            task_id=task.task_id,
            task_title=task.title,
            status=status,
            changes_applied=applied,
            validation_results=validation_results,
            error_message="; ".join(apply_errors) if apply_errors else None,
            started_at=started_at,
            completed_at=datetime.now(timezone.utc).isoformat(),
        )

    # ------------------------------------------------------------------
    # Patch application
    # ------------------------------------------------------------------

    def _apply_change(
        self,
        change: CodeChange,
        exec_workspace: Path,
        rollback_mgr: RollbackManager,
        files_created: List[str],
        files_modified: List[str],
        files_deleted: List[str],
    ) -> None:
        """Apply a single validated CodeChange to the isolated workspace."""
        # Immediate pre-write TOCTOU verification via cross-platform path_safety
        clean_rel, clean_parts = normalize_relative_target(
            change.target_file, error_cls=ExecutionError
        )

        # 1. Block protected directories and metadata before touching disk (case-insensitive)
        protection_err = check_protected_relative_path(clean_parts)
        if protection_err:
            raise ExecutionError(f"Write blocked: {protection_err}")

        # 2. Containment, symlink/junction block, and hardlink verification
        resolved_ws = exec_workspace.resolve()
        target = resolve_safe_workspace_target(
            exec_workspace,
            clean_rel,
            check_existing_hardlink=True,
            error_cls=ExecutionError,
        )
        rel_to_ws = target.relative_to(resolved_ws)
        resolved_protection_err = check_protected_relative_path(rel_to_ws.parts)
        if resolved_protection_err:
            raise ExecutionError(f"Write blocked: {resolved_protection_err}")

        # 3. Descriptor-relative / inode-verified filesystem mutations
        if change.change_type == ChangeType.CREATE:
            safe_write_bytes(
                exec_workspace,
                clean_rel,
                (change.new_content or "").encode("utf-8"),
                create_parents=True,
                allow_existing=False,
                error_cls=ExecutionError,
            )
            rollback_mgr.record_created(change.target_file)
            if change.target_file not in files_created:
                files_created.append(change.target_file)
            logger.info("CREATE applied: '%s'.", change.target_file)

        elif change.change_type == ChangeType.MODIFY:
            rollback_mgr.record_before_modify(change.target_file)
            safe_modify_text(
                exec_workspace,
                clean_rel,
                lambda original: CodeExecutorAgent._apply_diff_text(
                    original, change.unified_diff, target.name
                ),
                error_cls=ExecutionError,
            )
            if change.target_file not in files_modified:
                files_modified.append(change.target_file)
            logger.info("MODIFY applied: '%s'.", change.target_file)

        elif change.change_type == ChangeType.DELETE:
            rollback_mgr.record_before_delete(change.target_file)
            safe_delete_file(
                exec_workspace,
                clean_rel,
                missing_ok=False,
                error_cls=ExecutionError,
            )
            if change.target_file not in files_deleted:
                files_deleted.append(change.target_file)
            logger.info("DELETE applied: '%s'.", change.target_file)

    # ------------------------------------------------------------------
    # Unified diff application
    # ------------------------------------------------------------------

    @staticmethod
    def _apply_unified_diff(original_path: Path, diff_text: str) -> str:
        """Apply a unified diff to the existing file content on disk."""
        original_text = original_path.read_text(encoding="utf-8", errors="replace")
        return CodeExecutorAgent._apply_diff_text(
            original_text, diff_text, original_path.name
        )

    @staticmethod
    def _apply_diff_text(
        original_text: str, diff_text: str, display_name: str = "target"
    ) -> str:
        """Apply a unified diff string to *original_text* in memory."""
        try:
            return CodeExecutorAgent._apply_diff_via_patch_lib(
                original_text, diff_text
            )
        except Exception as exc:
            logger.debug("patch-lib approach failed (%s); trying hunk approach.", exc)

        try:
            return CodeExecutorAgent._apply_diff_hunks(original_text, diff_text)
        except Exception as exc:
            raise ExecutionError(
                f"Failed to apply unified diff to '{display_name}': {exc}"
            ) from exc

    @staticmethod
    def _apply_diff_via_patch_lib(original: str, diff_text: str) -> str:
        """Try applying diff using the 'patch' package if installed."""
        try:
            import patch as patch_lib  # type: ignore[import]
            import io

            ps = patch_lib.PatchSet()
            ps.parse(io.StringIO(diff_text))
            result = ps.apply_string(original)
            if result is False:
                raise ValueError("patch library returned False — patch did not apply cleanly.")
            return result
        except ImportError:
            raise ValueError("patch library not installed.")

    @staticmethod
    def _apply_diff_hunks(original: str, diff_text: str) -> str:
        """Minimal hunk-based unified diff applicator.

        Processes +/- lines from unified diff and replaces matching context
        sequences in the original file content.
        """
        original_lines = original.splitlines(keepends=True)
        result_lines = list(original_lines)

        # Parse hunks
        hunks = CodeExecutorAgent._parse_unified_diff_hunks(diff_text)
        if not hunks:
            # No actionable lines — return original unchanged
            return original

        offset = 0  # running line-number adjustment from previous hunks
        for hunk in hunks:
            context_before = hunk["remove"]  # lines to find (minus sign or context)
            add_lines = hunk["add"]
            start_hint = hunk.get("start", 0) - 1  # 0-indexed

            # Find the block of lines to replace in result_lines
            search_start = max(0, start_hint + offset)
            match_start = CodeExecutorAgent._find_line_sequence(
                result_lines, context_before, search_start
            )
            if match_start is None:
                # Try from the beginning as fallback
                match_start = CodeExecutorAgent._find_line_sequence(
                    result_lines, context_before, 0
                )
            if match_start is None:
                first_line = repr(context_before[0]) if context_before else "none"
                raise ValueError(
                    f"Could not locate hunk context in file. "
                    f"First removal line: {first_line}"
                )

            # Replace
            result_lines[match_start : match_start + len(context_before)] = add_lines
            offset += len(add_lines) - len(context_before)

        return "".join(result_lines)

    @staticmethod
    def _parse_unified_diff_hunks(diff_text: str):
        """Extract hunks as dicts with keys: start, remove (lines), add (lines)."""
        import re

        hunk_header_re = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
        hunks = []
        current_hunk = None

        for line in diff_text.splitlines(keepends=True):
            m = hunk_header_re.match(line)
            if m:
                if current_hunk:
                    hunks.append(current_hunk)
                current_hunk = {
                    "start": int(m.group(1)),
                    "remove": [],
                    "add": [],
                }
                continue
            if current_hunk is None:
                continue  # Skip file headers
            if line.startswith("---") or line.startswith("+++"):
                continue
            if line.startswith("-"):
                current_hunk["remove"].append(line[1:])
            elif line.startswith("+"):
                current_hunk["add"].append(line[1:])
            else:
                # Context line — appears in both remove and add lists
                content = line[1:] if line.startswith(" ") else line
                current_hunk["remove"].append(content)
                current_hunk["add"].append(content)

        if current_hunk:
            hunks.append(current_hunk)

        return hunks

    @staticmethod
    def _find_line_sequence(lines, search, start=0):
        """Find the index in `lines` where `search` sequence begins."""
        if not search:
            return start
        for i in range(start, len(lines) - len(search) + 1):
            if lines[i : i + len(search)] == search:
                return i
        return None

    # ------------------------------------------------------------------
    # Workspace management
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_workspace_id(value: str, label: str) -> str:
        if (
            not value
            or not isinstance(value, str)
            or "/" in value
            or "\\" in value
            or ".." in value
            or "\x00" in value
        ):
            raise ExecutionError(f"Invalid {label} identifier: '{value}'.")
        return value

    def _get_source_repo_path(self, repository_id: str) -> Path:
        """Return the original (read-only) repository workspace path."""
        self._validate_workspace_id(repository_id, "repository_id")
        ws_root = Path(self.settings.WORKSPACE_DIR).resolve()
        path = (ws_root / repository_id).resolve()
        try:
            path.relative_to(ws_root)
        except ValueError as exc:
            raise ExecutionError(f"Repository path escapes workspace root: '{repository_id}'.") from exc
        if not path.exists():
            raise FileNotFoundError(
                f"Repository workspace '{repository_id}' does not exist."
            )
        return path

    def _get_execution_workspace(self, repository_id: str, execution_id: str) -> Path:
        self._validate_workspace_id(repository_id, "repository_id")
        self._validate_workspace_id(execution_id, "execution_id")
        ws_root = Path(self.settings.WORKSPACE_DIR).resolve()
        exec_path = ws_root / repository_id / _EXECUTIONS_DIR / execution_id
        try:
            exec_path.resolve(strict=False).relative_to(ws_root)
        except ValueError as exc:
            raise ExecutionError(f"Execution workspace escapes root: '{execution_id}'.") from exc
        return exec_path

    def _create_execution_workspace(
        self, repository_id: str, execution_id: str, source_path: Path
    ) -> Path:
        """Create an isolated copy of the repository for this execution."""
        if is_symlink_or_reparse_point(source_path):
            raise ExecutionError(
                f"Source repository workspace '{source_path}' is an unsafe symlink/reparse point."
            )
        exec_workspace = self._get_execution_workspace(repository_id, execution_id)
        exec_workspace.mkdir(parents=True, exist_ok=True)
        if is_symlink_or_reparse_point(exec_workspace):
            raise ExecutionError(
                f"Execution workspace '{exec_workspace}' is an unsafe symlink/reparse point."
            )

        source_resolved = source_path.resolve()

        def _should_exclude_entry(entry_path: Path, is_root: bool) -> bool:
            if is_symlink_or_reparse_point(entry_path):
                logger.warning(
                    "Skipping symlink/reparse point during workspace copy: %s",
                    entry_path,
                )
                return True
            name_norm = entry_path.name.rstrip(". ").lower()
            if entry_path.is_dir():
                return name_norm in _CLONE_EXCLUDED_DIRS_LOWER
            if is_root and name_norm in _CLONE_ROOT_METADATA_FILES_LOWER:
                return True
            if name_norm in _CLONE_PROTECTED_NAMES_LOWER or name_norm.startswith(".env"):
                return True
            if Path(name_norm).suffix in _CLONE_PROTECTED_EXTENSIONS_LOWER:
                return True
            return False

        def _safe_ignore(directory: str, names: List[str]) -> List[str]:
            dir_path = Path(directory)
            is_root = dir_path.resolve() == source_resolved
            return [n for n in names if _should_exclude_entry(dir_path / n, is_root=is_root)]

        for item in source_path.iterdir():
            if _should_exclude_entry(item, is_root=True):
                continue
            dest = exec_workspace / item.name
            if item.is_dir():
                shutil.copytree(
                    str(item),
                    str(dest),
                    symlinks=False,
                    ignore=_safe_ignore,
                    dirs_exist_ok=True,
                )
            elif item.is_file():
                shutil.copy2(str(item), str(dest))

        logger.info(
            "Created isolated execution workspace: %s", exec_workspace
        )
        return exec_workspace

    # ------------------------------------------------------------------
    # Duplicate execution guard
    # ------------------------------------------------------------------

    def _has_existing_execution(self, repository_id: str, plan_id: str) -> bool:
        """Check if any execution already exists for this plan."""
        exec_base = (
            Path(self.settings.WORKSPACE_DIR)
            / repository_id
            / _EXECUTIONS_DIR
        )
        if not exec_base.exists():
            return False

        for exec_dir in exec_base.iterdir():
            if not exec_dir.is_dir():
                continue
            state_file = exec_dir / _EXECUTION_STATE_FILENAME
            if state_file.exists():
                try:
                    with open(state_file, "r", encoding="utf-8") as f:
                        state = json.load(f)
                    if state.get("plan_id") == plan_id:
                        return True
                except Exception:
                    pass
        return False

    # ------------------------------------------------------------------
    # Repository context builder
    # ------------------------------------------------------------------

    def _build_repo_context(
        self, plan: ExecutionPlanResponse, repository_id: str
    ) -> RepositoryContext:
        """Build a RepositoryContext for CodeGenerationAgent from the plan."""
        return RepositoryContext(
            repository_id=repository_id,
            repository_name=plan.repository_analysis.existing_architecture[:60],
            languages=[],
            frameworks=[],
            total_files=0,
            indexed_files=plan.repository_analysis.relevant_files,
            high_centrality_files=plan.risk_assessment.identified_risks[0].affected_files
            if plan.risk_assessment.identified_risks
            else [],
        )

    # ------------------------------------------------------------------
    # State persistence
    # ------------------------------------------------------------------

    def _persist_execution(
        self,
        repository_id: str,
        plan_id: str,
        execution_id: str,
        response: ExecutionResponse,
    ) -> None:
        """Save execution state to disk so it can be retrieved later."""
        exec_workspace = self._get_execution_workspace(repository_id, execution_id)
        exec_workspace.mkdir(parents=True, exist_ok=True)
        state_file = exec_workspace / _EXECUTION_STATE_FILENAME
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(response.model_dump(), f, indent=2, default=str)

    def _load_execution_by_id(
        self, repository_id: str, execution_id: str
    ) -> ExecutionResponse:
        """Load execution state from disk."""
        exec_workspace = self._get_execution_workspace(repository_id, execution_id)
        state_file = exec_workspace / _EXECUTION_STATE_FILENAME
        if not state_file.exists():
            raise FileNotFoundError(
                f"Execution '{execution_id}' not found for repository '{repository_id}'."
            )
        with open(state_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        return ExecutionResponse(**data)


# ---------------------------------------------------------------------------
# Dependency injection
# ---------------------------------------------------------------------------

_executor_agent_instance: Optional[CodeExecutorAgent] = None


def get_code_executor_agent() -> CodeExecutorAgent:
    """FastAPI dependency provider for CodeExecutorAgent."""
    global _executor_agent_instance
    if _executor_agent_instance is None:
        _executor_agent_instance = CodeExecutorAgent()
    return _executor_agent_instance
