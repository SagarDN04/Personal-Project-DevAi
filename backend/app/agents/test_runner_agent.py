"""Test Runner Agent for DevPilot AI — Day 6 / Hardened.

Orchestrates the full validation pipeline:
  1. Validate repository_id and execution_id identifiers against path traversal.
  2. Load and validate execution state from workspace.
  3. Validate the execution is eligible for testing.
  4. Guard against duplicate or concurrent validations atomically.
  5. Detect the test framework.
  6. Run tests inside the Docker sandbox with strict security invariants.
  7. Analyze sandbox output.
  8. Evaluate deterministic quality gate.
  9. Persist the validation record.
  10. Optionally enrich with an LLM explanation (never alters quality gate decision).

Security guarantees:
- Path traversal sequences in repository_id or execution_id are strictly rejected.
- Only executions in COMPLETED or PARTIALLY_COMPLETED state may be validated.
- Duplicate and concurrent validations for the same execution_id are rejected atomically.
- No host fallback when Docker is unavailable — BLOCKED result is returned.
- An exit code of 0 is preserved as 0 (not masked to 1).
- The LLM never influences quality_gate_decision; it only produces llm_explanation.
- No secrets (Groq key, host paths) are written into the validation record.
"""

import json
import logging
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from app.agents.quality_gate import QualityGate
from app.agents.result_analyzer import ResultAnalyzer
from app.agents.test_command_detector import TestCommandDetector
from app.core.config import Settings, get_settings
from app.schemas.execution_schema import ExecutionStatus
from app.schemas.validation_schema import (
    ParsedTestResult,
    QualityGateDecision,
    TestFramework,
    ValidationRecord,
    ValidationRequest,
)
from app.services.llm_service import LLMService, get_llm_service
from app.services.sandbox_manager import SandboxManager, SandboxUnavailableError

logger = logging.getLogger(__name__)

_EXECUTION_STATE_FILENAME = "execution_state.json"
_VALIDATIONS_DIR = "validations"

# Safe identifier pattern (alphanumeric, dash, underscore; max 64 chars)
_SAFE_ID_REGEX = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

# Execution statuses that are eligible for testing
_ELIGIBLE_STATUSES: frozenset = frozenset(
    {ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED}
)


class ValidationError(Exception):
    """Raised for validation-request-level errors (bad state, traversal, duplicate, etc.)."""


class TestRunnerAgent:
    """Orchestrates the full testing pipeline for a completed execution.

    One application-level singleton — validation state is persisted to disk
    so GET endpoints work after the POST has returned.
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        llm_service: Optional[LLMService] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.llm_service = llm_service or get_llm_service()
        self._detector = TestCommandDetector()
        self._analyzer = ResultAnalyzer()
        self._gate = QualityGate()
        # In-memory set of execution_ids for which a validation exists.
        self._validated_executions: Set[str] = set()
        # In-progress set to prevent concurrent validation race conditions.
        self._in_progress_validations: Set[str] = set()
        self._lock = threading.Lock()
        self._load_existing_validations()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run_validation(
        self,
        repository_id: str,
        execution_id: str,
        notes: Optional[str] = None,
    ) -> ValidationRecord:
        """Run the full validation pipeline and return a persisted ValidationRecord.

        Args:
            repository_id: Repository workspace identifier.
            execution_id:  Target execution UUID.
            notes:         Optional caller-supplied run notes.

        Returns:
            Persisted ValidationRecord.

        Raises:
            ValidationError: If the execution is not eligible, duplicate, in-progress, or invalid.
            FileNotFoundError: If the repository or execution workspace is missing.
        """
        # --- Validate identifier formats & path traversal ---
        self._validate_identifier(repository_id, "repository_id")
        self._validate_identifier(execution_id, "execution_id")

        workspace_root = self._get_workspace_root(repository_id)
        executions_dir = (workspace_root / "executions").resolve()
        execution_dir = (executions_dir / execution_id).resolve()

        try:
            execution_dir.relative_to(executions_dir)
        except ValueError:
            raise ValidationError(
                f"Path traversal detected in execution_id: '{execution_id}'."
            )

        if execution_dir == executions_dir or not execution_dir.is_dir():
            raise FileNotFoundError(
                f"Execution '{execution_id}' workspace not found."
            )

        # --- Load and validate execution state ---
        state = self._load_execution_state(execution_dir, execution_id, repository_id=repository_id)
        self._assert_eligible(state, execution_id)
        execution_status = ExecutionStatus(state.get("status", ExecutionStatus.COMPLETED))
        execution_scope = "PARTIAL" if execution_status == ExecutionStatus.PARTIALLY_COMPLETED else "FULL"

        # --- Atomic duplicate and race condition guard ---
        with self._lock:
            if execution_id in self._in_progress_validations:
                raise ValidationError(
                    f"Validation is currently in progress for execution '{execution_id}'."
                )
            existing_entry = self._load_persisted_validation_for_execution(repository_id, execution_id)
            if existing_entry is not None:
                existing_path, existing_record = existing_entry
                if existing_record.planned_task_id and not existing_record.validation_endpoint_consumed:
                    existing_record.validation_endpoint_consumed = True
                    existing_record.execution_status = execution_status
                    existing_record.execution_scope = execution_scope
                    self._persist_at(existing_path, existing_record)
                    self._validated_executions.add(execution_id)
                    logger.info(
                        "TestRunnerAgent: reusing planned-task validation '%s' (task=%s) for execution '%s' without duplicate test execution.",
                        existing_record.validation_id,
                        existing_record.planned_task_id,
                        execution_id,
                    )
                    return existing_record
                raise ValidationError(
                    f"Validation already exists for execution '{execution_id}'. "
                    "Retrieve the existing report via GET /{repository_id}/{execution_id}/report."
                )
            if execution_id in self._validated_executions:
                raise ValidationError(
                    f"Validation already exists for execution '{execution_id}'. "
                    "Retrieve the existing report via GET /{repository_id}/{execution_id}/report."
                )
            # Atomically reserve execution_id
            self._in_progress_validations.add(execution_id)

        try:
            record = self._execute_pipeline(
                repository_id=repository_id,
                execution_id=execution_id,
                execution_dir=execution_dir,
                execution_status=execution_status,
                execution_scope=execution_scope,
                notes=notes,
                planned_task_id=None,
                validation_endpoint_consumed=True,
            )
            with self._lock:
                self._validated_executions.add(execution_id)
            return record
        finally:
            with self._lock:
                self._in_progress_validations.discard(execution_id)

    def run_task_validation(
        self,
        repository_id: str,
        execution_id: str,
        task_id: str,
        pre_validation_status: ExecutionStatus = ExecutionStatus.COMPLETED,
        notes: Optional[str] = None,
    ) -> ValidationRecord:
        """Execute tests for a planned Testing Agent task on an active execution workspace.

        Uses the exact same TestCommandDetector -> SandboxManager -> ResultAnalyzer ->
        QualityGate pipeline as run_validation(), without blocking on GENERATING status.
        Marks the record as claimable once by the subsequent validation endpoint so
        test execution is not duplicated.
        """
        self._validate_identifier(repository_id, "repository_id")
        self._validate_identifier(execution_id, "execution_id")

        workspace_root = self._get_workspace_root(repository_id)
        executions_dir = (workspace_root / "executions").resolve()
        execution_dir = (executions_dir / execution_id).resolve()

        try:
            execution_dir.relative_to(executions_dir)
        except ValueError:
            raise ValidationError(
                f"Path traversal detected in execution_id: '{execution_id}'."
            )

        if execution_dir == executions_dir or not execution_dir.is_dir():
            raise FileNotFoundError(
                f"Execution '{execution_id}' workspace not found."
            )

        # Cross-validate execution state matches identifiers (allows GENERATING during active run)
        self._load_execution_state(execution_dir, execution_id, repository_id=repository_id)
        execution_scope = (
            "PARTIAL"
            if pre_validation_status == ExecutionStatus.PARTIALLY_COMPLETED
            else "FULL"
        )

        with self._lock:
            if execution_id in self._in_progress_validations:
                raise ValidationError(
                    f"Validation is currently in progress for execution '{execution_id}'."
                )
            self._in_progress_validations.add(execution_id)

        try:
            # Replace any prior planned-task validation record for this execution (e.g. multiple test stages)
            prior = self._load_persisted_validation_for_execution(repository_id, execution_id)
            if prior is not None:
                prior_path, prior_rec = prior
                if prior_rec.planned_task_id is not None:
                    try:
                        prior_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            record = self._execute_pipeline(
                repository_id=repository_id,
                execution_id=execution_id,
                execution_dir=execution_dir,
                execution_status=pre_validation_status,
                execution_scope=execution_scope,
                notes=notes or f"Planned Testing Agent task {task_id}",
                planned_task_id=task_id,
                validation_endpoint_consumed=False,
            )
            with self._lock:
                self._validated_executions.add(execution_id)
            return record
        finally:
            with self._lock:
                self._in_progress_validations.discard(execution_id)

    def sync_execution_outcome(
        self,
        repository_id: str,
        execution_id: str,
        final_status: ExecutionStatus,
    ) -> Optional[ValidationRecord]:
        """Synchronize final ExecutionStatus and QualityGate onto a planned-task validation record."""
        self._validate_identifier(repository_id, "repository_id")
        self._validate_identifier(execution_id, "execution_id")
        entry = self._load_persisted_validation_for_execution(repository_id, execution_id)
        if entry is None:
            return None
        path, record = entry
        if record.execution_status == final_status:
            return record

        record.execution_status = final_status
        record.execution_scope = (
            "PARTIAL"
            if final_status == ExecutionStatus.PARTIALLY_COMPLETED
            else "FULL"
        )
        # Re-evaluate QualityGate cleanly with final execution_status if tests weren't UNKNOWN
        if record.framework != TestFramework.UNKNOWN:
            record.quality_gate_decision = self._gate.evaluate(
                parsed=record.parsed_result,
                exit_code=record.exit_code,
                sandbox_blocked=record.blocked_reason is not None,
                framework=record.framework,
                execution_status=final_status,
                oom_killed=record.oom_killed,
                timed_out=record.timed_out,
            )
        self._persist_at(path, record)
        return record

    def _execute_pipeline(
        self,
        *,
        repository_id: str,
        execution_id: str,
        execution_dir: Path,
        execution_status: ExecutionStatus,
        execution_scope: str,
        notes: Optional[str],
        planned_task_id: Optional[str],
        validation_endpoint_consumed: bool,
    ) -> ValidationRecord:
        validation_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()

        # --- Detect framework (supports root, wrapped project dir, or monorepo subdirs) ---
        detect_with_root = getattr(self._detector, "detect_with_root", None)
        if callable(detect_with_root):
            framework, command, detected_root = detect_with_root(execution_dir)
        else:
            framework, command = self._detector.detect(execution_dir)
            detected_root = execution_dir

        if framework == TestFramework.UNKNOWN:
            diagnose_fn = getattr(self._detector, "diagnose_unknown", None)
            unknown_reason = (
                diagnose_fn(execution_dir)
                if callable(diagnose_fn)
                else "No recognised test framework found in execution workspace."
            )
            record = self._build_record(
                validation_id=validation_id,
                repository_id=repository_id,
                execution_id=execution_id,
                framework=framework,
                command=command,
                exit_code=None,
                timed_out=False,
                stdout="",
                stderr=unknown_reason,
                parsed=ParsedTestResult(is_complete=False),
                decision=QualityGateDecision.INCOMPLETE,
                execution_status=execution_status,
                execution_scope=execution_scope,
                duration=None,
                docker_image=None,
                created_at=created_at,
                notes=notes,
                blocked_reason=None,
                planned_task_id=planned_task_id,
                validation_endpoint_consumed=validation_endpoint_consumed,
            )
            record.completed_at = datetime.now(timezone.utc).isoformat()
            self._persist(repository_id, record)
            return record

        # --- Sandbox execution ---
        sandbox_blocked = False
        blocked_reason: Optional[str] = None
        exit_code: Optional[int] = None
        timed_out = False
        oom_killed = False
        stdout = ""
        stderr = ""
        duration: Optional[float] = None
        docker_image: Optional[str] = None

        try:
            mgr = SandboxManager()
            run_kwargs: Dict[str, Any] = {
                "workspace_path": execution_dir,
                "command": command,
                "framework": framework,
                "execution_id": execution_id,
            }
            try:
                if detected_root.resolve() != execution_dir.resolve():
                    run_kwargs["working_subdir"] = (
                        detected_root.resolve().relative_to(execution_dir.resolve()).as_posix()
                    )
            except (OSError, ValueError):
                pass
            result = mgr.run(**run_kwargs)
            exit_code = result.exit_code
            timed_out = getattr(result, "timed_out", False) is True
            oom_killed = getattr(result, "oom_killed", False) is True
            stdout = result.stdout
            stderr = result.stderr
            duration = result.duration_seconds
            docker_image = result.docker_image
        except SandboxUnavailableError as exc:
            sandbox_blocked = True
            blocked_reason = str(exc)
            logger.warning("TestRunnerAgent: sandbox unavailable: %s", exc)

        # --- Parse results (exit code 0 must remain 0, not masked to 1) ---
        analyzed_exit_code = exit_code if exit_code is not None else 1
        parsed = self._analyzer.analyze(framework, stdout, stderr, analyzed_exit_code)

        # --- Quality gate ---
        decision = self._gate.evaluate(
            parsed=parsed,
            exit_code=exit_code,
            sandbox_blocked=sandbox_blocked,
            framework=framework,
            execution_status=execution_status,
            oom_killed=oom_killed,
            timed_out=timed_out,
        )

        # --- LLM explanation (optional, post-decision, NEVER influences decision) ---
        llm_explanation: Optional[str] = None
        if not sandbox_blocked and self.settings.is_groq_configured:
            try:
                llm_explanation = self._analyzer.generate_explanation(
                    parsed, framework, self.llm_service
                )
            except Exception as exc:
                logger.warning("TestRunnerAgent: LLM explanation skipped: %s", exc)

        # --- Build and persist record ---
        record = self._build_record(
            validation_id=validation_id,
            repository_id=repository_id,
            execution_id=execution_id,
            framework=framework,
            command=command,
            exit_code=exit_code,
            timed_out=timed_out,
            oom_killed=oom_killed,
            stdout=stdout,
            stderr=stderr,
            parsed=parsed,
            decision=decision,
            execution_status=execution_status,
            execution_scope=execution_scope,
            duration=duration,
            docker_image=docker_image,
            created_at=created_at,
            notes=notes,
            blocked_reason=blocked_reason,
            planned_task_id=planned_task_id,
            validation_endpoint_consumed=validation_endpoint_consumed,
        )
        record.llm_explanation = llm_explanation
        record.completed_at = datetime.now(timezone.utc).isoformat()

        self._persist(repository_id, record)
        logger.info(
            "TestRunnerAgent: validation '%s' complete — decision=%s.",
            validation_id,
            decision.value,
        )
        return record

    def get_validation(self, repository_id: str, validation_id: str) -> ValidationRecord:
        """Load a validation record by its validation_id.

        Raises:
            ValidationError: If identifiers contain traversal characters.
            FileNotFoundError: If the record does not exist.
        """
        self._validate_identifier(repository_id, "repository_id")
        self._validate_identifier(validation_id, "validation_id")

        validations_dir = self._validations_dir(repository_id).resolve()
        path = (validations_dir / f"{validation_id}.json").resolve()

        try:
            path.relative_to(validations_dir)
        except ValueError:
            raise ValidationError(f"Path traversal detected in validation_id '{validation_id}'.")

        if not path.is_file():
            raise FileNotFoundError(
                f"Validation record '{validation_id}' not found for repository '{repository_id}'."
            )
        return self._load_record(path)

    def get_report_for_execution(
        self, repository_id: str, execution_id: str
    ) -> ValidationRecord:
        """Load the validation record for a given execution_id.

        Raises:
            ValidationError: If identifiers contain traversal characters.
            FileNotFoundError: If no validation record exists for this execution.
        """
        self._validate_identifier(repository_id, "repository_id")
        self._validate_identifier(execution_id, "execution_id")

        validations_dir = self._validations_dir(repository_id)
        if validations_dir.is_dir():
            for path in validations_dir.glob("*.json"):
                try:
                    record = self._load_record(path)
                    if record.execution_id == execution_id:
                        return record
                except Exception:
                    continue
        raise FileNotFoundError(
            f"No validation record found for execution '{execution_id}' "
            f"in repository '{repository_id}'."
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _validate_identifier(self, identifier: str, name: str) -> str:
        """Validate that an identifier contains only safe characters and no path traversal."""
        if not identifier or not isinstance(identifier, str):
            raise ValidationError(f"Invalid {name}: must be a non-empty string.")
        if not _SAFE_ID_REGEX.match(identifier):
            raise ValidationError(
                f"Invalid {name} format: '{identifier}'. Must contain only alphanumeric characters, dashes, or underscores."
            )
        if ".." in identifier or "/" in identifier or "\\" in identifier:
            raise ValidationError(
                f"Path traversal characters detected in {name}: '{identifier}'."
            )
        return identifier

    def _get_workspace_root(self, repository_id: str) -> Path:
        self._validate_identifier(repository_id, "repository_id")
        workspace_base = Path(self.settings.WORKSPACE_DIR).resolve()
        base = (workspace_base / repository_id).resolve()
        try:
            base.relative_to(workspace_base)
        except ValueError:
            raise ValidationError(f"Path traversal detected for repository_id '{repository_id}'.")
        if base == workspace_base or not base.is_dir():
            raise FileNotFoundError(
                f"Repository workspace '{repository_id}' not found."
            )
        return base

    def _load_execution_state(
        self, execution_dir: Path, execution_id: str, repository_id: Optional[str] = None
    ) -> Dict:
        state_file = execution_dir / _EXECUTION_STATE_FILENAME
        if not execution_dir.is_dir() or not state_file.is_file():
            raise FileNotFoundError(
                f"Execution '{execution_id}' workspace not found."
            )
        try:
            with state_file.open("r", encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise FileNotFoundError(
                f"Could not read execution state for '{execution_id}': {exc}"
            ) from exc

        if not isinstance(state, dict):
            raise ValidationError(f"Execution state for '{execution_id}' is malformed.")

        # Cross-validate repository_id and execution_id if recorded in state
        state_repo_id = state.get("repository_id")
        if repository_id and state_repo_id and state_repo_id != repository_id:
            raise ValidationError(
                f"Execution state repository mismatch: expected '{repository_id}', found '{state_repo_id}'."
            )
        state_exec_id = state.get("execution_id")
        if execution_id and state_exec_id and state_exec_id != execution_id:
            raise ValidationError(
                f"Execution state execution_id mismatch: expected '{execution_id}', found '{state_exec_id}'."
            )

        return state

    def _assert_eligible(self, state: Dict, execution_id: str) -> None:
        raw_status = state.get("status", "")
        try:
            status = ExecutionStatus(raw_status)
        except ValueError:
            raise ValidationError(
                f"Execution '{execution_id}' has unrecognised status '{raw_status}'."
            )
        if status not in _ELIGIBLE_STATUSES:
            raise ValidationError(
                f"Execution '{execution_id}' is not eligible for testing. "
                f"Status is '{status.value}'; expected COMPLETED or PARTIALLY_COMPLETED."
            )

    def _validations_dir(self, repository_id: str) -> Path:
        return Path(self.settings.WORKSPACE_DIR).resolve() / repository_id / _VALIDATIONS_DIR

    def _validation_path(self, repository_id: str, validation_id: str) -> Path:
        return self._validations_dir(repository_id) / f"{validation_id}.json"

    def _load_persisted_validation_for_execution(
        self, repository_id: str, execution_id: str
    ) -> Optional[Tuple[Path, ValidationRecord]]:
        """Load the persisted validation record and path for execution_id, if present."""
        validations_dir = self._validations_dir(repository_id)
        if validations_dir.is_dir():
            for path in sorted(validations_dir.glob("*.json")):
                try:
                    record = self._load_record(path)
                    if record.execution_id == execution_id:
                        return path, record
                except Exception:
                    continue
        return None

    def _has_persisted_validation(self, repository_id: str, execution_id: str) -> bool:
        """Check if a validation record for execution_id already exists on disk."""
        return self._load_persisted_validation_for_execution(repository_id, execution_id) is not None

    def _persist_at(self, path: Path, record: ValidationRecord) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(record.model_dump(), f, indent=2, default=str)

        try:
            from app.core.database import LOCAL_WORKSPACE_USER_ID, get_db_session
            from app.models.entities import RepositoryRecord, ValidationHistoryRecord

            with get_db_session(self.settings) as session:
                repo_rec = session.get(RepositoryRecord, record.repository_id)
                if repo_rec is not None:
                    existing = session.get(ValidationHistoryRecord, record.validation_id)
                    parsed = record.parsed_result
                    if existing is None:
                        session.add(
                            ValidationHistoryRecord(
                                id=record.validation_id,
                                repository_id=record.repository_id,
                                execution_id=record.execution_id,
                                owner_user_id=repo_rec.owner_user_id or LOCAL_WORKSPACE_USER_ID,
                                decision=record.quality_gate_decision.value,
                                framework=record.framework.value,
                                passed=parsed.passed if parsed else 0,
                                failed=parsed.failed if parsed else 0,
                                errors=parsed.errors if parsed else 0,
                                duration_seconds=float(record.duration_seconds or 0.0),
                                created_at=record.created_at,
                                completed_at=record.completed_at,
                            )
                        )
                    else:
                        existing.decision = record.quality_gate_decision.value
                        existing.completed_at = record.completed_at
        except Exception as db_exc:
            logger.debug("Skipping DB validation history persistence: %s", db_exc)

    def _persist(self, repository_id: str, record: ValidationRecord) -> None:
        path = self._validation_path(repository_id, record.validation_id)
        self._persist_at(path, record)
        logger.debug("TestRunnerAgent: persisted validation record '%s'.", record.validation_id)

    def _load_record(self, path: Path) -> ValidationRecord:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return ValidationRecord(**data)

    def _load_existing_validations(self) -> None:
        """Pre-populate the in-memory set from persisted records on disk."""
        workspace_base = Path(self.settings.WORKSPACE_DIR)
        if not workspace_base.is_dir():
            return
        for record_path in workspace_base.rglob(f"{_VALIDATIONS_DIR}/*.json"):
            try:
                data = json.loads(record_path.read_text(encoding="utf-8"))
                eid = data.get("execution_id")
                if eid:
                    self._validated_executions.add(eid)
            except Exception:
                continue
        logger.debug(
            "TestRunnerAgent: pre-loaded %d validated execution IDs from disk.",
            len(self._validated_executions),
        )

    @staticmethod
    def _build_record(
        *,
        validation_id: str,
        repository_id: str,
        execution_id: str,
        framework: TestFramework,
        command,
        exit_code,
        timed_out: bool,
        stdout: str,
        stderr: str,
        parsed: ParsedTestResult,
        decision: QualityGateDecision,
        duration,
        docker_image,
        created_at: str,
        notes,
        blocked_reason,
        execution_status: ExecutionStatus = ExecutionStatus.COMPLETED,
        execution_scope: str = "FULL",
        oom_killed: bool = False,
        planned_task_id: Optional[str] = None,
        validation_endpoint_consumed: bool = True,
    ) -> ValidationRecord:
        # Truncate output to 50_000 chars to stay within record size limits
        _TRUNC = 50_000
        return ValidationRecord(
            validation_id=validation_id,
            repository_id=repository_id,
            execution_id=execution_id,
            framework=framework,
            command=command,
            exit_code=exit_code,
            timed_out=timed_out,
            oom_killed=oom_killed,
            stdout=stdout[:_TRUNC],
            stderr=stderr[:_TRUNC],
            parsed_result=parsed,
            quality_gate_decision=decision,
            execution_status=execution_status,
            execution_scope=execution_scope,
            run_notes=notes,
            duration_seconds=duration,
            created_at=created_at,
            docker_image=docker_image,
            blocked_reason=blocked_reason,
            planned_task_id=planned_task_id,
            validation_endpoint_consumed=validation_endpoint_consumed,
        )


# ---------------------------------------------------------------------------
# FastAPI dependency provider
# ---------------------------------------------------------------------------

_runner_instance: Optional[TestRunnerAgent] = None
_runner_lock = threading.Lock()


def get_validation_runner() -> TestRunnerAgent:
    """Return the application-level TestRunnerAgent singleton."""
    global _runner_instance
    if _runner_instance is None:
        with _runner_lock:
            if _runner_instance is None:
                _runner_instance = TestRunnerAgent()
    return _runner_instance
