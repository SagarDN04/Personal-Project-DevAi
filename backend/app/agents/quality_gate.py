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
    ) -> QualityGateDecision:
        """Return a QualityGateDecision based on objective evidence.

        Args:
            parsed:          Parsed numeric test result from ResultAnalyzer.
            exit_code:       Container exit code; None when sandbox was blocked.
            sandbox_blocked: True if SandboxUnavailableError was raised.
            framework:       The detected test framework (for logging context).

        Returns:
            QualityGateDecision — PASSED, FAILED, BLOCKED, or INCOMPLETE.
        """
        logger.info(
            "QualityGate.evaluate: framework=%s sandbox_blocked=%s exit_code=%s "
            "is_complete=%s passed=%d failed=%d errors=%d",
            framework.value,
            sandbox_blocked,
            exit_code,
            parsed.is_complete,
            parsed.passed,
            parsed.failed,
            parsed.errors,
        )

        # Rule 1: Sandbox unavailable → BLOCKED (highest priority)
        if sandbox_blocked:
            logger.info("QualityGate: decision=BLOCKED (sandbox unavailable).")
            return QualityGateDecision.BLOCKED

        # Rule 2: No parseable evidence → INCOMPLETE
        if not parsed.is_complete:
            logger.info("QualityGate: decision=INCOMPLETE (output not parseable).")
            return QualityGateDecision.INCOMPLETE

        # Rule 3: Non-zero exit code or any failures/errors → FAILED
        if exit_code != 0 or parsed.failed > 0 or parsed.errors > 0:
            logger.info(
                "QualityGate: decision=FAILED (exit_code=%s, failed=%d, errors=%d).",
                exit_code,
                parsed.failed,
                parsed.errors,
            )
            return QualityGateDecision.FAILED

        # Rule 4: Zero exit, evidence of passing tests, no failures → PASSED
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

        # Rule 5: Everything else (zero exit but no parsed evidence of passing)
        logger.info(
            "QualityGate: decision=INCOMPLETE (zero exit but insufficient evidence; "
            "passed=%d, is_complete=%s).",
            parsed.passed,
            parsed.is_complete,
        )
        return QualityGateDecision.INCOMPLETE
