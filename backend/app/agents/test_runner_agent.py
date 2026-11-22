"""Test Runner Agent for DevPilot AI — Day 6.

Orchestrates the full validation pipeline:
  1. Load execution state from workspace.
  2. Validate the execution is eligible for testing.
  3. Guard against duplicate validations.
  4. Detect the test framework.
  5. Run tests inside the Docker sandbox.
  6. Analyze sandbox output.
  7. Evaluate quality gate.
  8. Persist the validation record.
  9. Optionally enrich with an LLM explanation.

Security guarantees:
- Only executions in COMPLETED or PARTIALLY_COMPLETED state may be validated.
- Duplicate validation for the same execution_id is rejected (409).
- No host fallback when Docker is unavailable — BLOCKED result is returned.
- The LLM never influences quality_gate_decision; it only produces llm_explanation.
- No secrets (Groq key, host paths) are written into the validation record.
"""

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Set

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

# Execution statuses that are eligible for testing
_ELIGIBLE_STATUSES: frozenset = frozenset(
    {ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED}
)


class ValidationError(Exception):
    """Raised for validation-request-level errors (bad state, duplicate, etc.)."""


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
        # Populated on startup from disk and updated on new validations.
        self._validated_executions: Set[str] = set()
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
            ValidationError: If the execution is not eligible or already validated.
            FileNotFoundError: If the repository or execution workspace is missing.
        """
        workspace_root = self._get_workspace_root(repository_id)
        execution_dir = workspace_root / "executions" / execution_id

        # --- Load execution state ---
        state = self._load_execution_state(execution_dir, execution_id)
        self._assert_eligible(state, execution_id)
        execution_status = ExecutionStatus(state.get("status", ExecutionStatus.COMPLETED))
        execution_scope = "PARTIAL" if execution_status == ExecutionStatus.PARTIALLY_COMPLETED else "FULL"

        # --- Duplicate guard ---
        with self._lock:
            if execution_id in self._validated_executions:
                raise ValidationError(
                    f"Validation already exists for execution '{execution_id}'. "
                    "Retrieve the existing report via GET /{repository_id}/{execution_id}/report."
                )

        validation_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()

        # --- Detect framework ---
        framework, command = self._detector.detect(execution_dir)

        if framework == TestFramework.UNKNOWN:
            record = self._build_record(
                validation_id=validation_id,
                repository_id=repository_id,
                execution_id=execution_id,
                framework=framework,
                command=command,
                exit_code=None,
                timed_out=False,
                stdout="",
                stderr="No recognised test framework found in execution workspace.",
                parsed=ParsedTestResult(is_complete=False),
                decision=QualityGateDecision.INCOMPLETE,
                execution_status=execution_status,
                execution_scope=execution_scope,
                duration=None,
                docker_image=None,
                created_at=created_at,
                notes=notes,
                blocked_reason=None,
            )
            self._persist(repository_id, record)
            with self._lock:
                self._validated_executions.add(execution_id)
            return record

        # --- Sandbox execution ---
        sandbox_blocked = False
        blocked_reason: Optional[str] = None
        exit_code: Optional[int] = None
        timed_out = False
        stdout = ""
        stderr = ""
        duration: Optional[float] = None
        docker_image: Optional[str] = None

        try:
            mgr = SandboxManager()
            result = mgr.run(
                workspace_path=execution_dir,
                command=command,
                framework=framework,
            )
            exit_code = result.exit_code
            timed_out = result.timed_out
            stdout = result.stdout
            stderr = result.stderr
            duration = result.duration_seconds
            docker_image = result.docker_image
        except SandboxUnavailableError as exc:
            sandbox_blocked = True
            blocked_reason = str(exc)
            logger.warning("TestRunnerAgent: sandbox unavailable: %s", exc)

        # --- Parse results ---
        parsed = self._analyzer.analyze(framework, stdout, stderr, exit_code or 1)

        # --- Quality gate ---
        decision = self._gate.evaluate(
            parsed=parsed,
            exit_code=exit_code,
            sandbox_blocked=sandbox_blocked,
            framework=framework,
            execution_status=execution_status,
        )

        # --- LLM explanation (optional, post-decision, never influences decision) ---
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
        )
        record.llm_explanation = llm_explanation
        record.completed_at = datetime.now(timezone.utc).isoformat()

        self._persist(repository_id, record)
        with self._lock:
            self._validated_executions.add(execution_id)

        logger.info(
            "TestRunnerAgent: validation '%s' complete — decision=%s.",
            validation_id,
            decision.value,
        )
        return record

    def get_validation(self, repository_id: str, validation_id: str) -> ValidationRecord:
        """Load a validation record by its validation_id.

        Raises:
            FileNotFoundError: If the record does not exist.
        """
        path = self._validation_path(repository_id, validation_id)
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
            FileNotFoundError: If no validation record exists for this execution.
        """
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

    def _get_workspace_root(self, repository_id: str) -> Path:
        base = Path(self.settings.WORKSPACE_DIR) / repository_id
        if not base.is_dir():
            raise FileNotFoundError(
                f"Repository workspace '{repository_id}' not found."
            )
        return base

    def _load_execution_state(self, execution_dir: Path, execution_id: str) -> Dict:
        state_file = execution_dir / _EXECUTION_STATE_FILENAME
        if not execution_dir.is_dir() or not state_file.is_file():
            raise FileNotFoundError(
                f"Execution '{execution_id}' workspace not found."
            )
        try:
            with state_file.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise FileNotFoundError(
                f"Could not read execution state for '{execution_id}': {exc}"
            ) from exc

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
        return Path(self.settings.WORKSPACE_DIR) / repository_id / _VALIDATIONS_DIR

    def _validation_path(self, repository_id: str, validation_id: str) -> Path:
        return self._validations_dir(repository_id) / f"{validation_id}.json"

    def _persist(self, repository_id: str, record: ValidationRecord) -> None:
        path = self._validation_path(repository_id, record.validation_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(record.model_dump(), f, indent=2, default=str)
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

