"""Quality Gate for DevPilot AI — Day 6.

Evaluates parsed test results to produce a final, deterministic
QualityGateDecision.

Decision rules (applied in order, first match wins):
1. BLOCKED    — sandbox was unavailable or a Docker security failure occurred.
2. INCOMPLETE — output was not fully parsed (is_complete=False) or no test
                evidence at all.
3. FAILED     — non-zero exit code, or failures > 0, or errors > 0.
4. PASSED     — zero exit code AND passed > 0 AND failed == 0 AND errors == 0
                AND is_complete is True.
5. INCOMPLETE — anything that doesn't satisfy the PASSED condition exactly.

The LLM MUST NOT be called here and MUST NOT influence the decision.
Quality gate decisions are based solely on objective sandbox evidence.
"""

import logging
from typing import Optional

from app.schemas.execution_schema import ExecutionStatus
from app.schemas.validation_schema import ParsedTestResult, QualityGateDecision, TestFramework

logger = logging.getLogger(__name__)


class QualityGate:
    """Evaluates sandbox evidence to produce a final QualityGateDecision.

    This class is intentionally stateless — call evaluate() as a pure function.
    No LLM calls, no I/O, no side effects.
    """

    def evaluate(
        self,
        parsed: ParsedTestResult,
        exit_code: Optional[int],
        sandbox_blocked: bool,
        framework: TestFramework,
        execution_status: ExecutionStatus = ExecutionStatus.COMPLETED,
        oom_killed: bool = False,
        timed_out: bool = False,
    ) -> QualityGateDecision:
        """Return a QualityGateDecision based on objective evidence.

        Args:
            parsed:           Parsed numeric test result from ResultAnalyzer.
            exit_code:        Container exit code; None when sandbox was blocked.
            sandbox_blocked:  True if SandboxUnavailableError was raised.
            framework:        The detected test framework (for logging context).
            execution_status: Execution status of the target run (COMPLETED or PARTIALLY_COMPLETED).
            oom_killed:       True if the container was terminated by the kernel OOM killer.
            timed_out:        True if the container exceeded the sandbox execution deadline.

        Returns:
            QualityGateDecision — PASSED, FAILED, BLOCKED, or INCOMPLETE.
        """
        logger.info(
            "QualityGate.evaluate: framework=%s sandbox_blocked=%s exit_code=%s "
            "oom_killed=%s timed_out=%s is_complete=%s passed=%d failed=%d errors=%d execution_status=%s",
            framework.value,
            sandbox_blocked,
            exit_code,
            oom_killed,
            timed_out,
            parsed.is_complete,
            parsed.passed,
            parsed.failed,
            parsed.errors,
            execution_status.value,
        )

        # Rule 1: Sandbox unavailable / security infrastructure failure → BLOCKED (highest priority)
        if sandbox_blocked:
            logger.info("QualityGate: decision=BLOCKED (sandbox unavailable).")
            return QualityGateDecision.BLOCKED

        # Rule 2: OOM termination or sandbox timeout can NEVER pass, even if partial stdout looks green
        if oom_killed is True:
            logger.info(
                "QualityGate: decision=FAILED (oom_killed=True, exit_code=%s).",
                exit_code,
            )
            return QualityGateDecision.FAILED

        if timed_out is True:
            logger.info(
                "QualityGate: decision=FAILED (timed_out=True, exit_code=%s).",
                exit_code,
            )
            return QualityGateDecision.FAILED

        # Rule 2b: Pytest exit code 5 specifically means 0 tests were collected (not a failure) -> INCOMPLETE
        if (
            framework == TestFramework.PYTEST
            and exit_code == 5
            and parsed.passed == 0
            and parsed.failed == 0
            and parsed.errors == 0
        ):
            logger.info(
                "QualityGate: decision=INCOMPLETE (pytest collected 0 tests, exit_code=5)."
            )
            return QualityGateDecision.INCOMPLETE

        # Rule 3: Confirmed failure — non-zero exit code or any parsed failures/errors → FAILED
        # Security invariant: Never hide a confirmed test failure even if output parsing was incomplete.
        if (exit_code is not None and exit_code != 0) or parsed.failed > 0 or parsed.errors > 0:
            logger.info(
                "QualityGate: decision=FAILED (exit_code=%s, failed=%d, errors=%d).",
                exit_code,
                parsed.failed,
                parsed.errors,
            )
            return QualityGateDecision.FAILED

        # Rule 3: Partial execution guard — if the execution was only PARTIALLY_COMPLETED,
        # it can NEVER be certified as fully PASSED, even if existing tests pass.
        if execution_status == ExecutionStatus.PARTIALLY_COMPLETED:
            logger.info(
                "QualityGate: decision=INCOMPLETE (execution was PARTIALLY_COMPLETED; cannot certify full success)."
            )
            return QualityGateDecision.INCOMPLETE

        # Rule 4: Incomplete test evidence — exit code was 0, but output was not fully parsed
        # or 0 tests were discovered/passed.
        if not parsed.is_complete or parsed.passed == 0:
            logger.info(
                "QualityGate: decision=INCOMPLETE (insufficient evidence; is_complete=%s, passed=%d).",
                parsed.is_complete,
                parsed.passed,
            )
            return QualityGateDecision.INCOMPLETE

        # Rule 5: Fully verified pass — COMPLETED execution, zero exit code, parsed evidence of passing tests,
        # zero failures, zero errors.
        if (
            exit_code == 0
            and parsed.is_complete
            and parsed.passed > 0
            and parsed.failed == 0
            and parsed.errors == 0
        ):
            logger.info(
                "QualityGate: decision=PASSED (passed=%d, skipped=%d).",
                parsed.passed,
                parsed.skipped,
            )
            return QualityGateDecision.PASSED

        return QualityGateDecision.INCOMPLETE

