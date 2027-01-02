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

import inspect
import json
import logging
import os
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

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
from app.agents.repository_tools import WorkspaceToolRegistry
from app.agents.supervisor_agent import SupervisorAgent, get_supervisor_agent, resolve_supervisor_agent
from app.agents.task_router import TaskRouter
from app.agents.test_runner_agent import TestRunnerAgent, get_validation_runner
from app.core.config import Settings, get_settings
from app.core.security import ActorContext, RepositoryAuthorizationError, verify_repository_ownership
from app.schemas.repository_schema import is_valid_uuid
from app.services.project_scaffolder import ProjectScaffolder
from app.services.requirements_analyzer import RequirementsProfile
from app.services.repository_context_engine import RepositoryAccessError
from app.services.workspace_registry import (
    INTERNAL_METADATA_DIRS,
    INTERNAL_ROOT_FILES,
    detect_project_root_on_disk,
    get_workspace_entry,
    resolve_canonical_workspace,
    update_workspace_lifecycle,
    validate_empty_local_directory_target,
)
from app.schemas.execution_schema import (
    ChangeType,
    CodeChange,
    ExecutionRequest,
    ExecutionResponse,
    ExecutionStatus,
    ExecutionStatusResponse,
    FinalizeExecutionRequest,
    FinalizeExecutionResponse,
    GeneratedFilePayload,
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
_CLONE_PROTECTED_NAMES_LOWER: Set[str] = {
    n.lower() for n in PROTECTED_NAMES if n.lower() != ".env.example"
}
_CLONE_ALLOWED_CONFIG_NAMES_LOWER: Set[str] = {
    ".env.example",
    ".env.sample",
    ".env.template",
}
_CLONE_PROTECTED_EXTENSIONS_LOWER: Set[str] = {e.lower() for e in PROTECTED_EXTENSIONS}


class ExecutionError(Exception):
    """Raised for recoverable execution-level errors with optional safe diagnostics."""

    def __init__(self, message: str, *, diagnostic: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic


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
        *,
        owner_user_id: Optional[str] = None,
        actor: Optional[ActorContext] = None,
    ) -> ExecutionResponse:
        """Execute an approved plan against an isolated workspace copy."""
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
                owner_user_id=owner_user_id,
                actor=actor,
            )
        finally:
            repo_lock.release()

    def _execute_plan_locked(
        self,
        repository_id: str,
        plan_id: str,
        execution_request: ExecutionRequest,
        *,
        owner_user_id: Optional[str] = None,
        actor: Optional[ActorContext] = None,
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

        tasks_by_id: Dict[str, PlannedTask] = {t.task_id: t for t in plan.tasks}
        stages = self._resolve_execution_stages(
            plan=plan, tasks_by_id=tasks_by_id, computed_stages=computed_stages
        )
        plan_req_type = (
            getattr(getattr(plan, "classification", None), "request_type", "") or ""
        ).strip().upper()
        task_types_by_id: Dict[str, str] = {
            t.task_id: TaskRouter.classify_task_type(t) for t in plan.tasks
        }
        has_implementation_tasks = any(
            tt == "IMPLEMENTATION" and (tasks_by_id[tid].assigned_agent or "").strip().lower() == "developer agent"
            for tid, tt in task_types_by_id.items()
        )
        is_non_mutating_plan = plan_req_type in {"ANALYSIS", "PLANNING"} or not has_implementation_tasks
        non_mutating_roles = {"code analyst", "planning agent", "risk analyzer", "code review agent", "documentation agent"}

        # Pre-execution validation BEFORE creating execution workspace
        source_repo_path = self._get_source_repo_path(repository_id)
        source_file_count = self._pre_validate_execution(
            repository_id=repository_id,
            plan=plan,
            source_repo_path=source_repo_path,
            task_types_by_id=task_types_by_id,
            is_non_mutating_plan=is_non_mutating_plan,
            has_implementation_tasks=has_implementation_tasks,
            actor=actor,
        )

        execution_id = str(uuid.uuid4())
        started_at = datetime.now(timezone.utc).isoformat()
        source_repository_ref = f"workspace/{repository_id}"
        try:
            if is_valid_uuid(repository_id):
                res_meta = resolve_canonical_workspace(
                    self.settings, repository_id, reconcile_stale=False
                )
                source_repository_ref = f"workspace/{res_meta.workspace_rel_path}"
        except Exception:
            pass
        execution_workspace_ref = f"workspace/{repository_id}/{_EXECUTIONS_DIR}/{execution_id}"

        # Create and verify isolated workspace copy
        exec_workspace = self._create_execution_workspace(
            repository_id, execution_id, source_repo_path
        )
        try:
            copied_file_count = self._verify_execution_workspace(
                exec_workspace=exec_workspace,
                expected_source_files=source_file_count,
            )
        except Exception:
            shutil.rmtree(exec_workspace, ignore_errors=True)
            raise

        exec_project_root = detect_project_root_on_disk(exec_workspace, self.settings)
        reg_entry = get_workspace_entry(self.settings, repository_id) if is_valid_uuid(repository_id) else None
        is_empty_project_creation = bool(
            source_file_count == 0
            and has_implementation_tasks
            and (
                (reg_entry is not None and reg_entry.get("project_mode") == "empty_project")
                or getattr(plan, "architecture_plan", None) is not None
                or self._is_scaffolding_workflow(
                    plan=plan,
                    task_types_by_id=task_types_by_id,
                    is_non_mutating_plan=is_non_mutating_plan,
                    has_implementation_tasks=has_implementation_tasks,
                )
            )
        )
        greenfield_file_map: Dict[str, str] = {}
        if is_empty_project_creation:
            greenfield_file_map = self._build_greenfield_file_map(
                plan=plan,
                project_name=exec_project_root.name if exec_project_root != exec_workspace else repository_id,
            )
            try:
                update_workspace_lifecycle(
                    self.settings,
                    repository_id,
                    lifecycle_state="GENERATING_IN_SANDBOX",
                )
            except Exception:
                pass

        files_discovered = copied_file_count if copied_file_count > 0 else source_file_count
        workspace_init_status = "INITIALIZED_EMPTY_GREENFIELD" if (source_file_count == 0 and is_empty_project_creation) else "INITIALIZED"

        # Initialise response skeleton
        response = ExecutionResponse(
            execution_id=execution_id,
            plan_id=plan_id,
            repository_id=repository_id,
            status=ExecutionStatus.GENERATING,
            total_tasks=len(plan.tasks),
            source_repository_ref=source_repository_ref,
            execution_workspace_ref=execution_workspace_ref,
            workspace_init_status=workspace_init_status,
            files_discovered=files_discovered,
            lifecycle_state="GENERATING_IN_SANDBOX" if is_empty_project_creation else None,
            started_at=started_at,
        )
        self._persist_execution(
            repository_id, plan_id, execution_id, response, owner_user_id=owner_user_id
        )

        # Repo context for CodeGenerationAgent
        repo_context = self._build_repo_context(plan, repository_id)

        # Set of approved task IDs for the validator
        approved_task_ids: Set[str] = {t.task_id for t in plan.tasks}

        # Validator & RollbackManager bound cleanly to active isolated target root
        exec_target_root = exec_project_root if is_empty_project_creation else exec_workspace
        validator = PatchValidator(workspace_root=exec_target_root)
        rollback_mgr = RollbackManager(
            workspace_root=exec_target_root, execution_id=execution_id
        )

        task_results: List[TaskExecutionResult] = []
        files_created: List[str] = []
        files_modified: List[str] = []
        files_deleted: List[str] = []
        files_inspected_set: Set[str] = set()

        task_outcomes: Dict[str, TaskExecutionResult] = {}
        pre_satisfied_planning_tasks: Set[str] = set()
        blocked_task_ids: Set[str] = set()
        workspace_mutation_seq = 0
        mutation_lock = threading.Lock()
        last_tested_mutation_seq: Optional[int] = None
        last_validation_record: Optional[ValidationRecord] = None
        active_runner: Optional[TestRunnerAgent] = None

        max_stage_workers = max(1, int(getattr(self.settings, "EXECUTION_MAX_WORKERS", 4)))

        for stage_ids in stages:
            stage_tasks = [tasks_by_id[tid] for tid in stage_ids if tid in tasks_by_id]
            runnable_dev_or_analysis: List[PlannedTask] = []
            testing_tasks: List[PlannedTask] = []

            for task in stage_tasks:
                # 1. Dependency gate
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
                        task_type=task_types_by_id.get(task.task_id),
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
                t_type = task_types_by_id.get(task.task_id, "IMPLEMENTATION")

                if role == "testing agent" or t_type == "TESTING":
                    testing_tasks.append(task)
                elif t_type in {"ANALYSIS", "PLANNING"}:
                    # Never force read-only ANALYSIS/PLANNING tasks through CodeGenerationAgent,
                    # even if an LLM mislabeled assigned_agent as 'Developer Agent'.
                    if (
                        not is_non_mutating_plan
                        and role == "code analyst"
                        and plan.repository_analysis is not None
                        and not task.dependencies
                    ):
                        now_iso = datetime.now(timezone.utc).isoformat()
                        pre_satisfied_planning_tasks.add(task.task_id)
                        skip_result = TaskExecutionResult(
                            task_id=task.task_id,
                            task_title=task.title,
                            task_type=t_type,
                            status=TaskExecutionStatus.SKIPPED,
                            started_at=now_iso,
                            completed_at=now_iso,
                        )
                        task_results.append(skip_result)
                        task_outcomes[task.task_id] = skip_result
                    else:
                        runnable_dev_or_analysis.append(task)
                elif t_type == "DOCUMENTATION":
                    runnable_dev_or_analysis.append(task)
                elif role == "developer agent" and t_type == "IMPLEMENTATION":
                    runnable_dev_or_analysis.append(task)
                elif is_non_mutating_plan and role in non_mutating_roles:
                    runnable_dev_or_analysis.append(task)
                elif role in ("code review agent", "planning agent", "risk analyzer"):
                    now_iso = datetime.now(timezone.utc).isoformat()
                    skip_result = TaskExecutionResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        task_type=t_type,
                        status=TaskExecutionStatus.SKIPPED,
                        started_at=now_iso,
                        completed_at=now_iso,
                    )
                    task_results.append(skip_result)
                    task_outcomes[task.task_id] = skip_result
                else:
                    now_iso = datetime.now(timezone.utc).isoformat()
                    skip_result = TaskExecutionResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        task_type=t_type,
                        status=TaskExecutionStatus.SKIPPED,
                        error_message=f"Unsupported assigned agent role '{task.assigned_agent}'.",
                        started_at=now_iso,
                        completed_at=now_iso,
                    )
                    task_results.append(skip_result)
                    task_outcomes[task.task_id] = skip_result

            # Execute independent non-testing tasks in parallel inside the stage
            if runnable_dev_or_analysis:
                stage_claimed_files: Dict[str, str] = {}

                def _run_one(target_task: PlannedTask) -> TaskExecutionResult:
                    t_role = (target_task.assigned_agent or "").strip().lower()
                    t_kind = task_types_by_id.get(target_task.task_id, "IMPLEMENTATION")
                    if t_kind == "DOCUMENTATION" and is_empty_project_creation and target_task.target_files:
                        return self._execute_greenfield_doc_task(
                            task=target_task,
                            plan=plan,
                            exec_project_root=exec_target_root,
                            validator=validator,
                            rollback_mgr=rollback_mgr,
                            approved_task_ids=approved_task_ids,
                            files_created=files_created,
                            files_modified=files_modified,
                            files_deleted=files_deleted,
                            mutation_lock=mutation_lock,
                            stage_claimed_files=stage_claimed_files,
                            greenfield_file_map=greenfield_file_map,
                        )
                    if t_kind in {"ANALYSIS", "PLANNING"} or (
                        t_kind == "DOCUMENTATION" and t_role != "developer agent"
                    ) or t_role != "developer agent":
                        return self._execute_non_mutating_task(
                            task=target_task,
                            task_type=t_kind,
                            repository_id=repository_id,
                            exec_workspace=exec_workspace,
                            actor=actor,
                        )
                    return self._execute_task(
                        task=target_task,
                        repo_context=repo_context,
                        exec_workspace=exec_target_root,
                        validator=validator,
                        rollback_mgr=rollback_mgr,
                        approved_task_ids=approved_task_ids,
                        files_created=files_created,
                        files_modified=files_modified,
                        files_deleted=files_deleted,
                        mutation_lock=mutation_lock,
                        stage_claimed_files=stage_claimed_files,
                        greenfield_file_map=greenfield_file_map if is_empty_project_creation else None,
                    )

                worker_count = min(max_stage_workers, len(runnable_dev_or_analysis))
                if worker_count <= 1:
                    stage_outcomes = [_run_one(t) for t in runnable_dev_or_analysis]
                else:
                    with ThreadPoolExecutor(max_workers=worker_count) as pool:
                        stage_outcomes = list(pool.map(_run_one, runnable_dev_or_analysis))

                for res in stage_outcomes:
                    if res.status == TaskExecutionStatus.COMPLETED and res.changes_applied:
                        workspace_mutation_seq += 1
                    for acc in res.accessed_files or []:
                        if acc:
                            files_inspected_set.add(acc)
                    task_results.append(res)
                    task_outcomes[res.task_id] = res

            # Execute Testing Agent tasks after stage mutations settle
            for task in testing_tasks:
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

        # Determine accurate final execution status
        advisory_non_exec_roles = {"code review agent", "planning agent", "risk analyzer"}
        completed = sum(
            1
            for r in task_results
            if r.status in (TaskExecutionStatus.COMPLETED, TaskExecutionStatus.NO_CHANGES_REQUIRED)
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
        blocked_count = len(blocked_task_ids)
        skipped_count = sum(
            1
            for r in task_results
            if r.status == TaskExecutionStatus.SKIPPED and r.task_id not in blocked_task_ids
        )

        test_framework_detected: Optional[str] = None
        tests_executed = 0
        tests_passed = 0
        tests_failed = 0
        quality_gate_verdict: Optional[str] = None
        if last_validation_record is not None:
            if getattr(last_validation_record, "framework", None) is not None:
                test_framework_detected = last_validation_record.framework.value
            if getattr(last_validation_record, "quality_gate_decision", None) is not None:
                quality_gate_verdict = last_validation_record.quality_gate_decision.value
            parsed = getattr(last_validation_record, "parsed_result", None)
            if parsed is not None:
                tests_passed = int(getattr(parsed, "passed", 0) or 0)
                tests_failed = int(getattr(parsed, "failed", 0) or 0) + int(
                    getattr(parsed, "errors", 0) or 0
                )
                tests_executed = tests_passed + tests_failed

        finalization_required = False
        final_lifecycle_state: Optional[str] = None
        if is_empty_project_creation and (files_created or files_modified):
            finalization_required = True
            final_lifecycle_state = "READY_FOR_FINALIZATION"
            try:
                update_workspace_lifecycle(
                    self.settings,
                    repository_id,
                    lifecycle_state=final_lifecycle_state,
                )
            except Exception:
                pass
            files_discovered = max(files_discovered, len(files_created) + len(files_modified))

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
            tasks_blocked=blocked_count,
            tasks_skipped=skipped_count,
            source_repository_ref=source_repository_ref,
            execution_workspace_ref=execution_workspace_ref,
            workspace_init_status=workspace_init_status,
            files_discovered=files_discovered,
            files_inspected=len(files_inspected_set),
            test_framework_detected=test_framework_detected,
            tests_executed=tests_executed,
            tests_passed=tests_passed,
            tests_failed=tests_failed,
            quality_gate_verdict=quality_gate_verdict,
            lifecycle_state=final_lifecycle_state,
            finalization_required=finalization_required,
            error_message=top_level_error,
            started_at=started_at,
            completed_at=completed_at,
        )
        self._persist_execution(
            repository_id, plan_id, execution_id, response, owner_user_id=owner_user_id
        )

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
    def _resolve_execution_stages(
        plan: ExecutionPlanResponse,
        tasks_by_id: Dict[str, PlannedTask],
        computed_stages: List[List[str]],
    ) -> List[List[str]]:
        """Return validated topological stages so independent tasks in each stage can run concurrently."""
        ordered = CodeExecutorAgent._resolve_execution_order(plan, tasks_by_id, computed_stages)
        if not computed_stages:
            return [[tid] for tid in ordered]
        seen: Set[str] = set()
        stages: List[List[str]] = []
        for stage in computed_stages:
            clean_stage = [tid for tid in stage if tid in tasks_by_id and tid not in seen]
            if clean_stage:
                stages.append(clean_stage)
                seen.update(clean_stage)
        remaining = [tid for tid in ordered if tid not in seen]
        if remaining:
            stages.append(remaining)
        return stages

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
            if dep_res.status in (TaskExecutionStatus.COMPLETED, TaskExecutionStatus.NO_CHANGES_REQUIRED):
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

    def _execute_non_mutating_task(
        self,
        *,
        task: PlannedTask,
        repository_id: str,
        exec_workspace: Path,
        task_type: str = "ANALYSIS",
        actor: Optional[ActorContext] = None,
    ) -> TaskExecutionResult:
        """Execute read-only ANALYSIS / PLANNING / non-mutating DOCUMENTATION tasks via controlled repository tools."""
        started_at = datetime.now(timezone.utc).isoformat()
        try:
            registry = WorkspaceToolRegistry(
                repository_id=repository_id,
                read_only=True,
                settings=self.settings,
                actor=actor,
                workspace_override=exec_workspace,
            )
        except (RepositoryAccessError, RepositoryAuthorizationError, FileNotFoundError, ValueError) as exc:
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                task_type=task_type,
                status=TaskExecutionStatus.FAILED,
                error_message=f"Repository access error: {exc}",
                started_at=started_at,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

        text_low = f"{task.title} {task.description}".lower()
        listing_res = registry.execute_tool("list_files", {"max_entries": 200})
        all_files = listing_res.get("result", {}).get("files", []) if listing_res.get("ok") else []

        if not all_files:
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                task_type=task_type,
                status=TaskExecutionStatus.FAILED,
                changes_applied=[],
                output_summary=(
                    f"Empty workspace diagnostic: 0 files discovered for {task_type} task '{task.title}'."
                ),
                accessed_files=[],
                tools_used=list(registry.tool_traces),
                validation_results=[],
                error_message=(
                    f"{task_type} task '{task.title}' cannot complete: 0 files discovered in execution workspace."
                ),
                started_at=started_at,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

        inspect_res = registry.execute_tool("inspect_project", {})
        inspection = inspect_res.get("result", {}) if inspect_res.get("ok") else {}

        # Read README and explicit target files safely; fall back to representative discovered files if needed
        candidate_reads: List[str] = list(
            dict.fromkeys(list(task.target_files[:4]) + ["README.md", "readme.md"])
        )
        for candidate in candidate_reads:
            if candidate in all_files or any(f.lower() == candidate.lower() for f in all_files):
                actual_path = next((f for f in all_files if f.lower() == candidate.lower()), candidate)
                registry.execute_tool("read_file", {"path": actual_path, "start_line": 1, "end_line": 160})

        if not registry.accessed_files:
            for sample_file in all_files[:3]:
                read_out = registry.execute_tool(
                    "read_file", {"path": sample_file, "start_line": 1, "end_line": 160}
                )
                if read_out.get("ok") and len(registry.accessed_files) >= 2:
                    break

        extra_findings: Dict[str, Any] = {}
        if any(w in text_low for w in ("api", "endpoint", "route", "backend")):
            api_out = registry.execute_tool("inspect_api", {})
            if api_out.get("ok"):
                extra_findings["api"] = api_out["result"]
        if any(w in text_low for w in ("database", "model", "schema", "orm", "sql")):
            db_out = registry.execute_tool("inspect_database", {})
            if db_out.get("ok"):
                extra_findings["database"] = db_out["result"]
        if any(w in text_low for w in ("depend", "package", "frontend", "security", "risk")):
            dep_out = registry.execute_tool("inspect_dependencies", {})
            if dep_out.get("ok"):
                extra_findings["dependencies"] = dep_out["result"]

        # Optional LLM synthesis using real inspected tool outputs when Groq is active
        report_text: Optional[str] = None
        llm_service = getattr(self.code_gen_agent, "llm_service", None)
        llm_settings = getattr(llm_service, "_settings", None)
        if llm_service is not None and llm_settings is not None and getattr(llm_settings, "is_groq_configured", False):
            try:
                read_only_tools = [
                    t
                    for t in registry.get_openai_tool_schemas()
                    if t.get("function", {}).get("name")
                    in {
                        "list_files",
                        "read_file",
                        "search_files",
                        "search_code",
                        "inspect_project",
                        "inspect_dependencies",
                        "inspect_api",
                        "inspect_database",
                    }
                ]
                messages: List[Dict[str, Any]] = [
                    {
                        "role": "system",
                        "content": (
                            f"You are executing read-only {task_type} task '{task.task_id}: {task.title}'. "
                            "Do NOT output code diffs or patch arrays. Use ONLY observed repository tool results "
                            "and cite real file paths, endpoints, models, and dependencies."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Task: {task.title}\nDescription: {task.description}\n"
                            f"Repository Summary: {json.dumps({'files_count': len(all_files), 'technologies': inspection.get('technologies', []), 'endpoints': inspection.get('api_endpoints', [])[:20], 'models': inspection.get('database_models', [])[:15], 'tests': inspection.get('test_files', [])[:15], **extra_findings}, default=str)[:5000]}"
                        ),
                    },
                ]
                for _ in range(3):
                    msg = llm_service.generate_chat_completion(
                        messages=messages,
                        tools=read_only_tools,
                        tool_choice="auto",
                        temperature=0.2,
                        max_tokens=1500,
                    )
                    tool_calls = getattr(msg, "tool_calls", None) or []
                    msg_content = getattr(msg, "content", None)
                    if not isinstance(msg_content, str):
                        msg_content = ""
                    if not isinstance(tool_calls, list) or not tool_calls:
                        if msg_content.strip():
                            report_text = msg_content.strip()
                        break
                    messages.append(
                        {
                            "role": "assistant",
                            "content": msg_content,
                            "tool_calls": [
                                {
                                    "id": tc.id,
                                    "type": "function",
                                    "function": {
                                        "name": tc.function.name,
                                        "arguments": tc.function.arguments or "{}",
                                    },
                                }
                                for tc in tool_calls
                            ],
                        }
                    )
                    for tc in tool_calls:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": registry.execute_tool_json(tc.function.name, tc.function.arguments or "{}"),
                            }
                        )
            except Exception as llm_exc:
                logger.warning("Non-mutating task %s LLM synthesis fallback (%s).", task.task_id, llm_exc)

        if not registry.accessed_files:
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                task_type=task_type,
                status=TaskExecutionStatus.FAILED,
                changes_applied=[],
                output_summary=(
                    f"{task_type} task '{task.title}' discovered {len(all_files)} file(s) "
                    "but failed source evidence verification (0 files inspected)."
                ),
                accessed_files=[],
                tools_used=list(registry.tool_traces),
                validation_results=[],
                error_message=(
                    f"{task_type} task '{task.title}' failed evidence check: discovered {len(all_files)} file(s) but inspected 0 files."
                ),
                started_at=started_at,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

        if not report_text:
            techs = ", ".join(inspection.get("technologies") or []) or "None detected"
            eps = len(inspection.get("api_endpoints") or [])
            models = len(inspection.get("database_models") or [])
            tests = len(inspection.get("test_files") or [])
            sample_paths = ", ".join(registry.accessed_files[:5])
            report_text = (
                f"[{task_type}] {task.title}: discovered {len(all_files)} workspace file(s) and "
                f"inspected {len(registry.accessed_files)} file(s) ({sample_paths}) "
                f"[technologies: {techs}; API endpoints: {eps}; DB models: {models}; test files: {tests}]."
            )

        return TaskExecutionResult(
            task_id=task.task_id,
            task_title=task.title,
            task_type=task_type,
            status=TaskExecutionStatus.COMPLETED,
            changes_applied=[],
            output_summary=report_text,
            accessed_files=list(registry.accessed_files),
            tools_used=list(registry.tool_traces),
            validation_results=[],
            error_message=None,
            started_at=started_at,
            completed_at=datetime.now(timezone.utc).isoformat(),
        )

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
        mutation_lock: Optional[threading.Lock] = None,
        stage_claimed_files: Optional[Dict[str, str]] = None,
        greenfield_file_map: Optional[Dict[str, str]] = None,
    ) -> TaskExecutionResult:
        started_at = datetime.now(timezone.utc).isoformat()

        gen_sig = inspect.signature(self.code_gen_agent.generate_changes)
        supports_retry_feedback = "retry_feedback" in gen_sig.parameters
        retry_feedback: Optional[str] = None
        last_failure_result: Optional[TaskExecutionResult] = None

        for attempt in range(2):
            if attempt == 0 or not supports_retry_feedback or retry_feedback is None:
                changes = self.code_gen_agent.generate_changes(
                    task=task,
                    repo_context=repo_context,
                    workspace_path=str(exec_workspace),
                )
            else:
                changes = self.code_gen_agent.generate_changes(
                    task=task,
                    repo_context=repo_context,
                    workspace_path=str(exec_workspace),
                    retry_feedback=retry_feedback,
                )

            if not changes and greenfield_file_map is not None:
                changes = self._synthesize_greenfield_task_changes(
                    task=task,
                    exec_project_root=exec_workspace,
                    greenfield_file_map=greenfield_file_map,
                )

            if not changes:
                outcome = getattr(self.code_gen_agent, "last_outcome", None)
                if outcome == "NO_CHANGES_REQUIRED":
                    reason = (
                        getattr(self.code_gen_agent, "no_changes_reason", None)
                        or "Verified existing code already satisfies requirement."
                    )
                    return TaskExecutionResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        task_type="IMPLEMENTATION",
                        status=TaskExecutionStatus.NO_CHANGES_REQUIRED,
                        output_summary=reason,
                        error_message=None,
                        started_at=started_at,
                        completed_at=datetime.now(timezone.utc).isoformat(),
                    )

                gen_err = getattr(self.code_gen_agent, "last_error", None) or "LLM generation returned no actionable changes."
                last_failure_result = TaskExecutionResult(
                    task_id=task.task_id,
                    task_title=task.title,
                    task_type="IMPLEMENTATION",
                    status=TaskExecutionStatus.FAILED,
                    error_message=f"Code generation failed: {gen_err}",
                    started_at=started_at,
                    completed_at=datetime.now(timezone.utc).isoformat(),
                )
                # Do not retry external LLM service outages/rate limits
                if "LLM service failure" in gen_err or outcome == "EMPTY_LLM_RESPONSE" or attempt == 1:
                    return last_failure_result
                retry_feedback = gen_err
                continue

            # 2. Validate all changes
            validation_results = validator.validate_batch(changes, approved_task_ids)
            invalid = [r for r in validation_results if r.status != ValidationStatus.VALID]

            if invalid:
                reasons = "; ".join(r.rejection_reason or "unknown" for r in invalid)
                last_failure_result = TaskExecutionResult(
                    task_id=task.task_id,
                    task_title=task.title,
                    status=TaskExecutionStatus.FAILED,
                    validation_results=validation_results,
                    error_message=f"Patch validation failed: {reasons}",
                    started_at=started_at,
                    completed_at=datetime.now(timezone.utc).isoformat(),
                )
                if attempt == 1 or not supports_retry_feedback:
                    return last_failure_result
                retry_feedback = f"Previous patch was rejected by validator: {reasons}"
                continue

            break
        else:
            return last_failure_result  # pragma: no cover

        # 3. Apply valid changes under workspace mutation lock with concurrent conflict detection
        applied: List[str] = []
        apply_errors: List[str] = []

        lock_ctx = mutation_lock if mutation_lock is not None else threading.Lock()
        with lock_ctx:
            for change in changes:
                norm_key, _ = normalize_relative_target(
                    change.target_file, error_cls=ExecutionError
                )
                if stage_claimed_files is not None:
                    prior_owner = stage_claimed_files.get(norm_key)
                    if prior_owner is not None and prior_owner != task.task_id:
                        apply_errors.append(
                            f"Concurrent file modification conflict on '{norm_key}' "
                            f"(already claimed by '{prior_owner}' in the same stage)."
                        )
                        continue
                    stage_claimed_files[norm_key] = task.task_id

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
            task_type="IMPLEMENTATION",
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

    def _excluded_dir_names_lower(self) -> Set[str]:
        ignored = {str(d).strip().lower() for d in getattr(self.settings, "IGNORED_DIRS", []) if d}
        return _CLONE_EXCLUDED_DIRS_LOWER | ignored

    @staticmethod
    def _build_pre_exec_diagnostic(
        *,
        repository_id: str,
        workspace_init_status: str,
        source_directory_exists: bool,
        file_discovery_count: int,
        excluded_file_count: int,
        path_validation: str,
        registered_workspace_ref: str,
        reason: str,
    ) -> Dict[str, Any]:
        return {
            "repository_id": repository_id,
            "workspace_init_status": workspace_init_status,
            "source_directory_exists": source_directory_exists,
            "file_discovery_count": file_discovery_count,
            "excluded_file_count": excluded_file_count,
            "path_validation": path_validation,
            "registered_workspace_ref": registered_workspace_ref,
            "reason": reason,
        }

    def _get_source_repo_path(self, repository_id: str) -> Path:
        """Return the original (read-only) repository workspace container path."""
        self._validate_workspace_id(repository_id, "repository_id")
        if is_valid_uuid(repository_id):
            try:
                resolution = resolve_canonical_workspace(
                    self.settings, repository_id, reconcile_stale=True
                )
                return resolution.workspace_dir
            except FileNotFoundError:
                raise
            except (PermissionError, ValueError) as exc:
                diag = self._build_pre_exec_diagnostic(
                    repository_id=repository_id,
                    workspace_init_status="BLOCKED_INVALID_PATH",
                    source_directory_exists=False,
                    file_discovery_count=0,
                    excluded_file_count=0,
                    path_validation="SYMLINK_OR_ESCAPE_BLOCKED",
                    registered_workspace_ref=f"workspace/{repository_id}",
                    reason=str(exc),
                )
                raise ExecutionError(str(exc), diagnostic=diag) from exc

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
        excluded_dirs = self._excluded_dir_names_lower()

        def _should_exclude_entry(entry_path: Path, is_root: bool) -> bool:
            if is_symlink_or_reparse_point(entry_path):
                logger.warning(
                    "Skipping symlink/reparse point during workspace copy: %s",
                    entry_path,
                )
                return True
            name_norm = entry_path.name.rstrip(". ").lower()
            if entry_path.is_dir():
                return name_norm in excluded_dirs
            if is_root and name_norm in _CLONE_ROOT_METADATA_FILES_LOWER:
                return True
            if name_norm.endswith(".tmp"):
                return True
            if name_norm in _CLONE_ALLOWED_CONFIG_NAMES_LOWER:
                return False
            if name_norm in _CLONE_PROTECTED_NAMES_LOWER or name_norm.startswith(".env"):
                return True
            if Path(name_norm).suffix in _CLONE_PROTECTED_EXTENSIONS_LOWER:
                return True
            return False

        def _safe_ignore(directory: str, names: List[str]) -> List[str]:
            dir_path = Path(directory)
            is_root = dir_path.resolve() == source_resolved
            return [n for n in names if _should_exclude_entry(dir_path / n, is_root=is_root)]

        try:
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
        except Exception as exc:
            shutil.rmtree(exec_workspace, ignore_errors=True)
            raise ExecutionError(
                f"Execution workspace copy failed for repository '{repository_id}': {exc}"
            ) from exc

        logger.info(
            "Created isolated execution workspace: %s", exec_workspace
        )
        return exec_workspace

    def _count_non_excluded_files(self, root: Path, *, is_source_root: bool = False) -> int:
        """Count real, non-metadata, non-symlink files inside a source or execution workspace."""
        discovered, _excluded = self._count_workspace_files_and_exclusions(
            root, is_source_root=is_source_root
        )
        return discovered

    def _count_workspace_files_and_exclusions(
        self, root: Path, *, is_source_root: bool = False
    ) -> Tuple[int, int]:
        """Return (discovered_non_excluded_files, excluded_files) inside *root*."""
        root_resolved = root.resolve()
        excluded_dirs = self._excluded_dir_names_lower()
        internal_dirs_lower = {d.lower() for d in INTERNAL_METADATA_DIRS}
        total = 0
        excluded_count = 0

        for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
            current = Path(dirpath)
            is_root = current.resolve() == root_resolved
            kept_dirs: List[str] = []
            for dname in dirnames:
                dpath = current / dname
                dnorm = dname.rstrip(". ").lower()
                if is_symlink_or_reparse_point(dpath):
                    excluded_count += 1
                    continue
                if dnorm in excluded_dirs:
                    if not (is_root and dnorm in internal_dirs_lower):
                        try:
                            for _dp, _dn, fns in os.walk(dpath, followlinks=False):
                                excluded_count += len(fns)
                        except OSError:
                            pass
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in filenames:
                fpath = current / fname
                if is_symlink_or_reparse_point(fpath):
                    excluded_count += 1
                    continue
                fn_low = fname.rstrip(". ").lower()
                if is_root and is_source_root and fn_low in _CLONE_ROOT_METADATA_FILES_LOWER:
                    continue
                if fn_low.endswith(".tmp"):
                    excluded_count += 1
                    continue
                if fn_low not in _CLONE_ALLOWED_CONFIG_NAMES_LOWER:
                    if fn_low in _CLONE_PROTECTED_NAMES_LOWER or fn_low.startswith(".env"):
                        excluded_count += 1
                        continue
                    if Path(fn_low).suffix in _CLONE_PROTECTED_EXTENSIONS_LOWER:
                        excluded_count += 1
                        continue
                total += 1
        return total, excluded_count

    @staticmethod
    def _is_scaffolding_workflow(
        plan: ExecutionPlanResponse,
        task_types_by_id: Dict[str, str],
        is_non_mutating_plan: bool,
        has_implementation_tasks: bool,
    ) -> bool:
        if is_non_mutating_plan or not has_implementation_tasks:
            return False
        req_text = (getattr(plan, "user_request", "") or "").lower()
        scaffold_markers = (
            "scaffold",
            "new project",
            "create project",
            "bootstrap",
            "initialize project",
            "from scratch",
            "starter",
        )
        if any(m in req_text for m in scaffold_markers):
            return True
        for task in plan.tasks:
            if task_types_by_id.get(task.task_id) == "IMPLEMENTATION":
                t_text = f"{task.title} {task.description}".lower()
                if any(m in t_text for m in scaffold_markers) or (
                    getattr(task, "action_type", "") or ""
                ).upper() == "CREATE":
                    return True
        return False

    def _pre_validate_execution(
        self,
        *,
        repository_id: str,
        plan: ExecutionPlanResponse,
        source_repo_path: Path,
        task_types_by_id: Dict[str, str],
        is_non_mutating_plan: bool,
        has_implementation_tasks: bool,
        actor: Optional[ActorContext] = None,
    ) -> int:
        """Validate ownership, source workspace bounds, and discoverable files before execution."""
        if actor is not None:
            verify_repository_ownership(
                repository_id=repository_id,
                actor=actor,
                settings=self.settings,
                action="execute_plan",
            )

        ws_root = Path(self.settings.WORKSPACE_DIR).resolve()
        safe_ref = f"workspace/{repository_id}"
        path_validation = "VALID"
        if is_valid_uuid(repository_id):
            try:
                res_meta = resolve_canonical_workspace(
                    self.settings, repository_id, reconcile_stale=True
                )
                safe_ref = f"workspace/{res_meta.workspace_rel_path}"
                path_validation = res_meta.path_validation
            except Exception:
                pass

        if not source_repo_path.exists() or not source_repo_path.is_dir():
            diag = self._build_pre_exec_diagnostic(
                repository_id=repository_id,
                workspace_init_status="BLOCKED_MISSING_SOURCE",
                source_directory_exists=False,
                file_discovery_count=0,
                excluded_file_count=0,
                path_validation="MISSING",
                registered_workspace_ref=safe_ref,
                reason=f"Repository workspace '{repository_id}' does not exist.",
            )
            raise ExecutionError(diag["reason"], diagnostic=diag)
        if is_symlink_or_reparse_point(source_repo_path):
            reason = f"Source repository workspace '{repository_id}' is an unsafe symlink/reparse point."
            diag = self._build_pre_exec_diagnostic(
                repository_id=repository_id,
                workspace_init_status="BLOCKED_INVALID_PATH",
                source_directory_exists=True,
                file_discovery_count=0,
                excluded_file_count=0,
                path_validation="SYMLINK_BLOCKED",
                registered_workspace_ref=safe_ref,
                reason=reason,
            )
            raise ExecutionError(reason, diagnostic=diag)
        try:
            source_repo_path.resolve().relative_to(ws_root)
        except ValueError as exc:
            reason = f"Source repository workspace '{repository_id}' escapes configured workspace boundary."
            diag = self._build_pre_exec_diagnostic(
                repository_id=repository_id,
                workspace_init_status="BLOCKED_INVALID_PATH",
                source_directory_exists=True,
                file_discovery_count=0,
                excluded_file_count=0,
                path_validation="OUT_OF_BOUNDS",
                registered_workspace_ref=safe_ref,
                reason=reason,
            )
            raise ExecutionError(reason, diagnostic=diag) from exc

        source_file_count, excluded_file_count = self._count_workspace_files_and_exclusions(
            source_repo_path, is_source_root=True
        )
        reg_entry = get_workspace_entry(self.settings, repository_id) if is_valid_uuid(repository_id) else None
        is_registered_empty_project = (
            isinstance(reg_entry, dict)
            and reg_entry.get("project_mode") == "empty_project"
            and has_implementation_tasks
            and not is_non_mutating_plan
        )
        if source_file_count == 0 and not is_registered_empty_project and not self._is_scaffolding_workflow(
            plan=plan,
            task_types_by_id=task_types_by_id,
            is_non_mutating_plan=is_non_mutating_plan,
            has_implementation_tasks=has_implementation_tasks,
        ):
            reason = (
                "Pre-execution validation failed: repository workspace contains 0 source or configuration files. "
                "Cannot execute repository analysis or modification without workspace files."
                + (
                    f" ({excluded_file_count} file(s) were ignored inside excluded directories/patterns.)"
                    if excluded_file_count > 0
                    else ""
                )
            )
            diag = self._build_pre_exec_diagnostic(
                repository_id=repository_id,
                workspace_init_status="BLOCKED_EMPTY_WORKSPACE",
                source_directory_exists=True,
                file_discovery_count=0,
                excluded_file_count=excluded_file_count,
                path_validation=path_validation,
                registered_workspace_ref=safe_ref,
                reason=reason,
            )
            raise ExecutionError(reason, diagnostic=diag)
        return source_file_count

    def _verify_execution_workspace(
        self,
        *,
        exec_workspace: Path,
        expected_source_files: int,
    ) -> int:
        """Verify the isolated execution workspace exists cleanly and copied repository files."""
        ws_root = Path(self.settings.WORKSPACE_DIR).resolve()
        if not exec_workspace.exists() or not exec_workspace.is_dir():
            raise ExecutionError(
                "Execution workspace initialization failed: isolated workspace directory was not created."
            )
        if is_symlink_or_reparse_point(exec_workspace):
            raise ExecutionError(
                f"Execution workspace '{exec_workspace}' is an unsafe symlink/reparse point."
            )
        try:
            exec_workspace.resolve().relative_to(ws_root)
        except ValueError as exc:
            raise ExecutionError(
                "Execution workspace verification failed: resolved path escapes workspace boundary."
            ) from exc

        copied_count = self._count_non_excluded_files(exec_workspace, is_source_root=False)
        if expected_source_files > 0 and copied_count == 0:
            raise ExecutionError(
                "Execution workspace initialization failed: source repository has files "
                f"({expected_source_files}) but 0 files were copied into isolated workspace."
            )
        return copied_count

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
    # Greenfield empty-project generation & safe finalization
    # ------------------------------------------------------------------

    @staticmethod
    def _build_greenfield_file_map(
        *,
        plan: ExecutionPlanResponse,
        project_name: str,
    ) -> Dict[str, str]:
        """Build a requirements-aligned starter file map from the approved plan architecture."""
        req_prof = getattr(plan, "requirements_profile", None) or {}
        arch = getattr(plan, "architecture_plan", None) or {}
        template_id = req_prof.get("template_id") or arch.get("template_id") or "auto"
        profile_obj = None
        if req_prof:
            profile_obj = RequirementsProfile(
                raw_request=plan.user_request or project_name,
                category=str(req_prof.get("category") or "backend_api"),
                complexity=str(req_prof.get("complexity") or "MEDIUM"),
                frontend_stack=req_prof.get("frontend_stack"),
                backend_stack=req_prof.get("backend_stack"),
                database=req_prof.get("database"),
                orm=req_prof.get("orm"),
                auth_required=bool(req_prof.get("auth_required")),
                auth_mechanism=req_prof.get("auth_mechanism"),
                entities=list(req_prof.get("entities") or []),
                api_features=list(req_prof.get("api_features") or []),
                testing_framework=str(req_prof.get("testing_framework") or "pytest"),
                template_id=str(template_id),
            )
        scaffold = ProjectScaffolder().generate_scaffold(
            project_name=project_name,
            description=plan.user_request or project_name,
            project_type=str(template_id),
            requirements_profile=profile_obj,
        )
        return dict(scaffold.files)

    @staticmethod
    def _synthesize_greenfield_task_changes(
        *,
        task: PlannedTask,
        exec_project_root: Path,
        greenfield_file_map: Dict[str, str],
    ) -> List[CodeChange]:
        """Synthesize validated CREATE CodeChange items for greenfield tasks when LLM output is unavailable."""
        now_iso = datetime.now(timezone.utc).isoformat()
        changes: List[CodeChange] = []
        for raw_target in task.target_files or []:
            rel_norm, _ = normalize_relative_target(raw_target, error_cls=ExecutionError)
            target_disk = exec_project_root / rel_norm
            if target_disk.exists():
                continue
            content = greenfield_file_map.get(rel_norm)
            if content is None:
                # Provide minimal syntactically sound starter file matched by extension
                if rel_norm.endswith(".py"):
                    content = f'"""Generated module for {task.title}."""\n'
                elif rel_norm.endswith((".ts", ".tsx", ".js", ".jsx")):
                    content = f"// Generated module for {task.title}\nexport {{}};\n"
                elif rel_norm.endswith(".json"):
                    content = "{}\n"
                else:
                    content = f"# {task.title}\n\n{task.description}\n"
            changes.append(
                CodeChange(
                    task_id=task.task_id,
                    change_type=ChangeType.CREATE,
                    target_file=rel_norm,
                    unified_diff="",
                    new_content=content,
                    explanation=f"Create '{rel_norm}' per approved architecture task {task.task_id}.",
                    expected_result=task.expected_outcome or f"Created {rel_norm}",
                    validation_notes=["Validated greenfield workspace file creation"],
                    generated_at=now_iso,
                )
            )
        return changes

    def _execute_greenfield_doc_task(
        self,
        *,
        task: PlannedTask,
        plan: ExecutionPlanResponse,
        exec_project_root: Path,
        validator: PatchValidator,
        rollback_mgr: RollbackManager,
        approved_task_ids: Set[str],
        files_created: List[str],
        files_modified: List[str],
        files_deleted: List[str],
        mutation_lock: threading.Lock,
        stage_claimed_files: Dict[str, str],
        greenfield_file_map: Dict[str, str],
    ) -> TaskExecutionResult:
        """Create requested documentation inside the isolated greenfield execution workspace."""
        started_at = datetime.now(timezone.utc).isoformat()
        now_iso = started_at

        existing_files = sorted(
            str(p.relative_to(exec_project_root).as_posix())
            for p in exec_project_root.rglob("*")
            if p.is_file()
            and not is_symlink_or_reparse_point(p)
            and "_rollback" not in p.parts
            and p.name not in INTERNAL_ROOT_FILES
        )
        changes: List[CodeChange] = []
        for raw_target in task.target_files[:2]:
            rel_norm, _ = normalize_relative_target(raw_target, error_cls=ExecutionError)
            target_disk = exec_project_root / rel_norm
            content = greenfield_file_map.get(rel_norm) or (
                f"# {exec_project_root.name}\n\n{plan.user_request}\n\n## Generated Files\n"
                + "\n".join(f"- `{f}`" for f in existing_files)
                + "\n"
            )
            c_type = ChangeType.MODIFY if target_disk.exists() else ChangeType.CREATE
            diff_str = ""
            if c_type == ChangeType.MODIFY:
                old_lines = target_disk.read_text(encoding="utf-8", errors="replace").splitlines()
                new_lines = content.splitlines()
                import difflib

                diff_str = "\n".join(
                    difflib.unified_diff(
                        old_lines,
                        new_lines,
                        fromfile=f"a/{rel_norm}",
                        tofile=f"b/{rel_norm}",
                        lineterm="",
                    )
                )
                if not diff_str:
                    continue
            changes.append(
                CodeChange(
                    task_id=task.task_id,
                    change_type=c_type,
                    target_file=rel_norm,
                    unified_diff=diff_str,
                    new_content=None if c_type == ChangeType.MODIFY else content,
                    explanation=f"Document generated project structure in '{rel_norm}'.",
                    expected_result=task.expected_outcome or f"Updated {rel_norm}",
                    validation_notes=["Documentation grounded in generated execution workspace"],
                    generated_at=now_iso,
                )
            )

        if not changes:
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                task_type="DOCUMENTATION",
                status=TaskExecutionStatus.COMPLETED,
                output_summary=f"Documentation already reflects {len(existing_files)} workspace file(s).",
                accessed_files=existing_files,
                started_at=started_at,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

        validation_results = validator.validate_batch(changes, approved_task_ids)
        invalid = [r for r in validation_results if r.status != ValidationStatus.VALID]
        if invalid:
            reasons = "; ".join(r.rejection_reason or "unknown" for r in invalid)
            return TaskExecutionResult(
                task_id=task.task_id,
                task_title=task.title,
                task_type="DOCUMENTATION",
                status=TaskExecutionStatus.FAILED,
                validation_results=validation_results,
                error_message=f"Documentation patch validation failed: {reasons}",
                started_at=started_at,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

        applied: List[str] = []
        with mutation_lock:
            for change in changes:
                norm_key, _ = normalize_relative_target(change.target_file, error_cls=ExecutionError)
                prior = stage_claimed_files.get(norm_key)
                if prior is not None and prior != task.task_id:
                    return TaskExecutionResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        task_type="DOCUMENTATION",
                        status=TaskExecutionStatus.FAILED,
                        error_message=f"Concurrent file conflict on '{norm_key}'.",
                        started_at=started_at,
                        completed_at=datetime.now(timezone.utc).isoformat(),
                    )
                stage_claimed_files[norm_key] = task.task_id
                self._apply_change(
                    change=change,
                    exec_workspace=exec_project_root,
                    rollback_mgr=rollback_mgr,
                    files_created=files_created,
                    files_modified=files_modified,
                    files_deleted=files_deleted,
                )
                applied.append(norm_key)

        return TaskExecutionResult(
            task_id=task.task_id,
            task_title=task.title,
            task_type="DOCUMENTATION",
            status=TaskExecutionStatus.COMPLETED,
            changes_applied=applied,
            output_summary=f"[DOCUMENTATION] Updated {', '.join(applied)} covering {len(existing_files)} files.",
            accessed_files=existing_files + applied,
            validation_results=validation_results,
            started_at=started_at,
            completed_at=datetime.now(timezone.utc).isoformat(),
        )

    def finalize_execution(
        self,
        repository_id: str,
        execution_id: str,
        finalize_request: FinalizeExecutionRequest,
        *,
        actor: Optional[ActorContext] = None,
    ) -> FinalizeExecutionResponse:
        """Synchronize validated files from isolated execution workspace to destination directory."""
        if not finalize_request.confirm_finalize:
            raise ExecutionError(
                "Finalization not confirmed. Set confirm_finalize=true to synchronize files."
            )
        if actor is not None:
            verify_repository_ownership(
                repository_id=repository_id,
                actor=actor,
                settings=self.settings,
                action="finalize_execution",
            )

        with self._lock_registry_mutex:
            if repository_id not in self._active_repo_locks:
                self._active_repo_locks[repository_id] = threading.Lock()
            repo_lock = self._active_repo_locks[repository_id]

        acquired = repo_lock.acquire(blocking=False)
        if not acquired:
            raise ExecutionError(
                f"Another operation is currently in progress for repository '{repository_id}'."
            )
        try:
            response = self._load_execution_by_id(repository_id, execution_id)
            if response.status in (
                ExecutionStatus.ROLLED_BACK,
                ExecutionStatus.ROLLING_BACK,
                ExecutionStatus.PENDING,
                ExecutionStatus.GENERATING,
            ):
                raise ExecutionError(
                    f"Execution '{execution_id}' cannot be finalized from status '{response.status.value}'."
                )

            exec_workspace = self._get_execution_workspace(repository_id, execution_id)
            if not exec_workspace.is_dir() or is_symlink_or_reparse_point(exec_workspace):
                raise FileNotFoundError(
                    f"Isolated execution workspace '{execution_id}' does not exist."
                )
            exec_project_root = detect_project_root_on_disk(exec_workspace, self.settings)

            resolution = resolve_canonical_workspace(
                self.settings, repository_id, reconcile_stale=True
            )
            mirror_project_root = resolution.project_root
            reg_entry = get_workspace_entry(self.settings, repository_id)
            raw_target_local = reg_entry.get("target_local_path") if reg_entry else None
            target_local_dir: Optional[Path] = None
            target_label: Optional[str] = None
            if raw_target_local and isinstance(raw_target_local, str):
                target_local_dir = validate_empty_local_directory_target(
                    raw_target_local,
                    self.settings,
                    require_empty=False,
                )
                target_label = target_local_dir.name

            # Collect finalized source/config/test/doc files inside exec_project_root
            excluded_dirs_lower = self._excluded_dir_names_lower() | {"_rollback"}
            collected: Dict[str, bytes] = {}
            for dp, dns, fns in os.walk(exec_project_root, topdown=True, followlinks=False):
                cur = Path(dp)
                dns[:] = [
                    d
                    for d in dns
                    if not is_symlink_or_reparse_point(cur / d)
                    and d.rstrip(". ").lower() not in excluded_dirs_lower
                ]
                for fn in fns:
                    fpath = cur / fn
                    if is_symlink_or_reparse_point(fpath):
                        continue
                    fn_low = fn.lower()
                    if fn_low in {n.lower() for n in INTERNAL_ROOT_FILES} or fn_low.endswith(".tmp"):
                        continue
                    if fn_low not in _CLONE_ALLOWED_CONFIG_NAMES_LOWER:
                        if fn_low in _CLONE_PROTECTED_NAMES_LOWER or fn_low.startswith(".env"):
                            continue
                        if Path(fn_low).suffix in _CLONE_PROTECTED_EXTENSIONS_LOWER:
                            continue
                    rel = fpath.relative_to(exec_project_root).as_posix()
                    norm_rel, _ = normalize_relative_target(rel, error_cls=ExecutionError)
                    collected[norm_rel] = fpath.read_bytes()

            if not collected:
                raise ExecutionError(
                    "No eligible generated files found inside isolated execution workspace to finalize."
                )

            # Conflict detection against destination directory(ies) before writing
            conflicts: List[str] = []
            check_roots: List[Path] = [mirror_project_root]
            if target_local_dir is not None and target_local_dir.resolve() != mirror_project_root.resolve():
                check_roots.append(target_local_dir)

            for dest_root in check_roots:
                for rel, new_bytes in collected.items():
                    cand = dest_root / rel
                    if os.path.lexists(cand):
                        if is_symlink_or_reparse_point(cand):
                            conflicts.append(f"{rel} (unsafe symlink at destination)")
                        elif cand.is_file():
                            try:
                                if cand.read_bytes() != new_bytes and rel not in conflicts:
                                    conflicts.append(rel)
                            except OSError:
                                conflicts.append(rel)

            if conflicts and not finalize_request.overwrite_conflicts:
                return FinalizeExecutionResponse(
                    execution_id=execution_id,
                    repository_id=repository_id,
                    status="CONFLICT_DETECTED",
                    lifecycle_state=response.lifecycle_state or "READY_FOR_FINALIZATION",
                    conflicts=sorted(conflicts),
                    destination_synced=False,
                    target_directory_label=target_label,
                    message=(
                        f"Detected {len(conflicts)} conflicting file(s) at destination. "
                        "Approve overwrite_conflicts=true to replace existing files."
                    ),
                )

            # Safely write all approved files to mirror workspace AND linked local directory
            written_paths: List[str] = []
            for rel, content_bytes in sorted(collected.items()):
                for dest_root in check_roots:
                    safe_write_bytes(
                        dest_root,
                        rel,
                        content_bytes,
                        create_parents=True,
                        allow_existing=True,
                        error_cls=ExecutionError,
                    )
                written_paths.append(rel)

            # Update repository scan metadata, DB file_count, registry state & AST index
            from app.services.code_indexer import CodeIndexer
            from app.services.repository_service import RepositoryService

            repo_svc = RepositoryService(
                settings=self.settings,
                llm_service=getattr(self.code_gen_agent, "llm_service", None),
            )
            eff_name = (
                reg_entry.get("project_name")
                if reg_entry and reg_entry.get("project_name")
                else mirror_project_root.name
            )
            eff_owner = reg_entry.get("owner_user_id") if reg_entry else (actor.user_id if actor else None)
            repo_svc._finalize_workspace_ingestion(
                repo_id=repository_id,
                workspace_dir=resolution.workspace_dir,
                project_root=mirror_project_root,
                inferred_name=eff_name,
                owner_user_id=eff_owner,
                organization_id=reg_entry.get("organization_id") if reg_entry else None,
                project_type=reg_entry.get("project_type") if reg_entry else "imported",
                source_type=reg_entry.get("source_type") if reg_entry else "empty_local_folder",
                project_mode=reg_entry.get("project_mode") if reg_entry else "empty_project",
                lifecycle_state="FINALIZED",
                target_local_path=raw_target_local,
            )
            code_idx = CodeIndexer(settings=self.settings).index_repository(
                repository_id, force_reindex=True
            )
            update_workspace_lifecycle(
                self.settings,
                repository_id,
                lifecycle_state="FINALIZED",
            )

            response.lifecycle_state = "FINALIZED"
            response.finalization_required = False
            self._persist_execution(
                repository_id, response.plan_id, execution_id, response, owner_user_id=eff_owner
            )

            # Include UTF-8 payloads cleanly for Chrome File System Access handle write-back
            payloads: List[GeneratedFilePayload] = []
            for rel, content_bytes in sorted(collected.items()):
                try:
                    payloads.append(
                        GeneratedFilePayload(
                            relative_path=rel,
                            content=content_bytes.decode("utf-8"),
                        )
                    )
                except UnicodeDecodeError:
                    pass

            return FinalizeExecutionResponse(
                execution_id=execution_id,
                repository_id=repository_id,
                status="FINALIZED",
                lifecycle_state="FINALIZED",
                files_written=written_paths,
                conflicts=[],
                indexed_file_count=code_idx.total_files_indexed,
                destination_synced=bool(target_local_dir is not None),
                target_directory_label=target_label,
                message=(
                    f"Synchronized {len(written_paths)} file(s) and indexed {code_idx.total_files_indexed} file(s)."
                ),
                generated_files=payloads,
            )
        finally:
            repo_lock.release()

    # ------------------------------------------------------------------
    # State persistence
    # ------------------------------------------------------------------

    def _persist_execution(
        self,
        repository_id: str,
        plan_id: str,
        execution_id: str,
        response: ExecutionResponse,
        *,
        owner_user_id: Optional[str] = None,
    ) -> None:
        """Save execution state to disk and relational DB so history persists reliably."""
        exec_workspace = self._get_execution_workspace(repository_id, execution_id)
        exec_workspace.mkdir(parents=True, exist_ok=True)
        state_file = exec_workspace / _EXECUTION_STATE_FILENAME
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(response.model_dump(), f, indent=2, default=str)

        try:
            from app.core.database import LOCAL_WORKSPACE_USER_ID, get_db_session
            from app.models.entities import ExecutionHistoryRecord, RepositoryRecord

            with get_db_session(self.settings) as session:
                repo_rec = session.get(RepositoryRecord, repository_id)
                if repo_rec is not None:
                    total_changed = (
                        len(response.files_created)
                        + len(response.files_modified)
                        + len(response.files_deleted)
                    )
                    rec = session.get(ExecutionHistoryRecord, execution_id)
                    eff_owner = owner_user_id or repo_rec.owner_user_id or LOCAL_WORKSPACE_USER_ID
                    if rec is None:
                        session.add(
                            ExecutionHistoryRecord(
                                id=execution_id,
                                repository_id=repository_id,
                                plan_id=plan_id,
                                owner_user_id=eff_owner,
                                status=response.status.value,
                                total_tasks=response.total_tasks,
                                completed_tasks=response.completed_tasks,
                                failed_tasks=response.failed_tasks,
                                files_changed=total_changed,
                                error_message=response.error_message,
                                started_at=response.started_at,
                                completed_at=response.completed_at,
                            )
                        )
                    else:
                        rec.status = response.status.value
                        rec.completed_tasks = response.completed_tasks
                        rec.failed_tasks = response.failed_tasks
                        rec.files_changed = total_changed
                        rec.error_message = response.error_message
                        rec.completed_at = response.completed_at
        except Exception as db_exc:
            logger.debug("Skipping DB execution history persistence: %s", db_exc)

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


def resolve_code_executor_agent(settings: Settings) -> CodeExecutorAgent:
    """Return a CodeExecutorAgent bound cleanly to *settings*."""
    global _executor_agent_instance
    if (
        _executor_agent_instance is None
        or Path(_executor_agent_instance.settings.WORKSPACE_DIR).resolve()
        != Path(settings.WORKSPACE_DIR).resolve()
    ):
        _executor_agent_instance = CodeExecutorAgent(
            settings=settings,
            supervisor=resolve_supervisor_agent(settings),
        )
    return _executor_agent_instance


def get_code_executor_agent() -> CodeExecutorAgent:
    """FastAPI dependency provider for CodeExecutorAgent."""
    return resolve_code_executor_agent(get_settings())
