"""Result Analyzer for DevPilot AI — Day 6.

Parses test-runner output (stdout + stderr) from Docker sandbox execution
to extract numeric test counts (passed, failed, errors, skipped).

Design principles:
- ParsedTestResult is determined ONLY by regex parsing of sandbox output.
- The LLM is called ONLY for a human-readable explanation, AFTER parsing,
  and its output is stored separately in llm_explanation.
- The LLM never influences is_complete, passed, failed, errors, or skipped.
- If parsing fails entirely, ParsedTestResult.is_complete is False and all
  counts are zero — the caller (QualityGate) must treat this as INCOMPLETE.

Limitations:
- Output parsing is regex-based and best-effort. Non-standard test runner
  output may not be parsed. Callers must treat is_complete=False gracefully.
- Coloured terminal output may contain ANSI escape sequences that could
  interfere with regex matching; basic ANSI stripping is applied.
"""

import logging
import re
from typing import Optional

from app.schemas.validation_schema import ParsedTestResult, TestFramework

logger = logging.getLogger(__name__)

# Regex to strip ANSI escape codes from terminal output
_ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

# ---------------------------------------------------------------------------
# Per-framework regex patterns
# ---------------------------------------------------------------------------

# pytest: "5 passed, 2 failed, 1 error, 1 skipped in 0.12s"
_PYTEST_SUMMARY_RE = re.compile(
    r"(?P<passed>\d+)\s+passed"
    r"(?:,\s*(?P<failed>\d+)\s+failed)?"
    r"(?:,\s*(?P<errors>\d+)\s+error(?:s)?)?"
    r"(?:,\s*(?P<skipped>\d+)\s+skipped)?",
    re.IGNORECASE,
)
_PYTEST_FAILED_ONLY_RE = re.compile(
    r"(?P<failed>\d+)\s+failed"
    r"(?:,\s*(?P<errors>\d+)\s+error(?:s)?)?"
    r"(?:,\s*(?P<skipped>\d+)\s+skipped)?",
    re.IGNORECASE,
)
_PYTEST_ERROR_ONLY_RE = re.compile(
    r"(?P<errors>\d+)\s+error(?:s)?",
    re.IGNORECASE,
)

# unittest: "Ran 5 tests in 0.001s" followed by "OK" or "FAILED (failures=2)"
_UNITTEST_RAN_RE = re.compile(r"Ran\s+(?P<total>\d+)\s+test", re.IGNORECASE)
_UNITTEST_OK_RE = re.compile(r"^\s*OK\s*$", re.MULTILINE)
_UNITTEST_FAILED_RE = re.compile(
    r"FAILED\s*\((?:failures=(?P<failures>\d+))?(?:,?\s*errors=(?P<errors>\d+))?\)",
    re.IGNORECASE,
)
_UNITTEST_SKIPPED_RE = re.compile(r"(?P<skipped>\d+)\s+skip", re.IGNORECASE)

# npm/jest: "Tests:       5 passed, 2 failed, 1 skipped, 8 total"
_JEST_SUMMARY_RE = re.compile(
    r"Tests:\s+"
    r"(?:(?P<failed>\d+)\s+failed,\s*)?"
    r"(?:(?P<skipped>\d+)\s+skipped,\s*)?"
    r"(?:(?P<passed>\d+)\s+passed,\s*)?"
    r"(?P<total>\d+)\s+total",
    re.IGNORECASE,
)
# Also handle "X passing" / "X failing" (Mocha style)
_MOCHA_PASS_RE = re.compile(r"(?P<passed>\d+)\s+passing", re.IGNORECASE)
_MOCHA_FAIL_RE = re.compile(r"(?P<failed>\d+)\s+failing", re.IGNORECASE)

# Maven: "Tests run: 5, Failures: 2, Errors: 1, Skipped: 0"
_MAVEN_SUMMARY_RE = re.compile(
    r"Tests\s+run:\s*(?P<total>\d+),\s*"
    r"Failures:\s*(?P<failures>\d+),\s*"
    r"Errors:\s*(?P<errors>\d+),\s*"
    r"Skipped:\s*(?P<skipped>\d+)",
    re.IGNORECASE,
)

# Gradle: similar to Maven; also "X tests completed, Y failed"
_GRADLE_SUMMARY_RE = re.compile(
    r"(?P<total>\d+)\s+tests?\s+completed"
    r"(?:,\s*(?P<failed>\d+)\s+failed)?",
    re.IGNORECASE,
)
# Gradle also uses Maven-style lines for sub-module output
_GRADLE_RESULTS_RE = re.compile(
    r"Results\s*:\s*Tests\s+run:\s*(?P<total>\d+),\s*"
    r"Failures:\s*(?P<failures>\d+),\s*"
    r"Errors:\s*(?P<errors>\d+),\s*"
    r"Skipped:\s*(?P<skipped>\d+)",
    re.IGNORECASE,
)


class ResultAnalyzer:
    """Parses sandbox output to produce a ParsedTestResult.

    All parsing is deterministic and regex-based.  The LLM is an optional
    post-processing step that generates human-readable summaries ONLY.
    """

    def analyze(
        self,
        framework: TestFramework,
        stdout: str,
        stderr: str,
        exit_code: int,
    ) -> ParsedTestResult:
        """Parse test runner output and return structured counts.

        Args:
            framework:  The detected test framework.
            stdout:     Captured standard output from the sandbox container.
            stderr:     Captured standard error from the sandbox container.
            exit_code:  Container exit code (0 = success from runner's perspective).

        Returns:
            ParsedTestResult with numeric counts; is_complete=False if parsing failed.
        """
        combined = _ANSI_ESCAPE_RE.sub("", stdout + "\n" + stderr)

        parsers = {
            TestFramework.PYTEST: self._parse_pytest,
            TestFramework.UNITTEST: self._parse_unittest,
            TestFramework.NPM_TEST: self._parse_npm,
            TestFramework.MAVEN: self._parse_maven,
            TestFramework.GRADLE: self._parse_gradle,
        }

        parser = parsers.get(framework)
        if parser is None:
            logger.info("ResultAnalyzer: no parser for framework '%s'.", framework)
            return ParsedTestResult(is_complete=False)

        try:
            result = parser(combined, exit_code)
            logger.info(
                "ResultAnalyzer: %s — passed=%d failed=%d errors=%d skipped=%d is_complete=%s",
                framework.value,
                result.passed,
                result.failed,
                result.errors,
                result.skipped,
                result.is_complete,
            )
            return result
        except Exception as exc:
            logger.warning("ResultAnalyzer: parsing failed for %s: %s", framework, exc)
            return ParsedTestResult(is_complete=False)

    def generate_explanation(self, parsed: ParsedTestResult, framework: TestFramework, llm_service) -> str:
        """Generate a human-readable summary using the LLM.

        This method is called AFTER quality_gate_decision is determined.
        Its output is stored in llm_explanation and NEVER influences the decision.

        Args:
            parsed:      Already-parsed test result.
            framework:   Detected framework.
            llm_service: Existing LLMService instance (Groq).

        Returns:
            A human-readable string, or a fallback if LLM fails.
        """
        summary = (
            f"Test framework: {framework.value}. "
            f"Results: {parsed.passed} passed, {parsed.failed} failed, "
            f"{parsed.errors} errors, {parsed.skipped} skipped. "
            f"Output fully parsed: {parsed.is_complete}."
        )
        prompt = (
            f"Summarise the following automated test run result in one clear paragraph "
            f"for a developer. Do not add recommendations or caveats beyond what is stated. "
            f"Result: {summary}"
        )
        try:
            explanation = llm_service.generate_response(prompt, max_tokens=200)
            return explanation.strip() if explanation else summary
        except Exception as exc:
            logger.warning("ResultAnalyzer: LLM explanation failed: %s", exc)
            return summary

    # ------------------------------------------------------------------
    # Per-framework parsers
    # ------------------------------------------------------------------

    def _parse_pytest(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse pytest short test summary output."""
        # Try the full summary line first (has 'passed' in it)
        m = _PYTEST_SUMMARY_RE.search(text)
        if m:
            return ParsedTestResult(
                passed=int(m.group("passed") or 0),
                failed=int(m.group("failed") or 0),
                errors=int(m.group("errors") or 0),
                skipped=int(m.group("skipped") or 0),
                is_complete=True,
            )

        # Try failed-only line (no passed count — test session broke early)
        m = _PYTEST_FAILED_ONLY_RE.search(text)
        if m:
            return ParsedTestResult(
                passed=0,
                failed=int(m.group("failed") or 0),
                errors=int(m.group("errors") or 0),
                skipped=int(m.group("skipped") or 0),
                is_complete=True,
            )

        # Try error-only
        m = _PYTEST_ERROR_ONLY_RE.search(text)
        if m:
            return ParsedTestResult(
                passed=0,
                failed=0,
                errors=int(m.group("errors") or 0),
                is_complete=True,
            )

        return ParsedTestResult(is_complete=False)

    def _parse_unittest(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse Python unittest discover output."""
        m_ran = _UNITTEST_RAN_RE.search(text)
        if not m_ran:
            return ParsedTestResult(is_complete=False)

        total = int(m_ran.group("total"))

        # Count skipped
        m_skip = _UNITTEST_SKIPPED_RE.search(text)
        skipped = int(m_skip.group("skipped")) if m_skip else 0

        # Check for FAILED line
        m_fail = _UNITTEST_FAILED_RE.search(text)
        if m_fail:
            failures = int(m_fail.group("failures") or 0)
            errors = int(m_fail.group("errors") or 0)
            passed = max(0, total - failures - errors - skipped)
            return ParsedTestResult(
                passed=passed,
                failed=failures,
                errors=errors,
                skipped=skipped,
                is_complete=True,
            )

        # Check for OK
        if _UNITTEST_OK_RE.search(text):
            passed = max(0, total - skipped)
            return ParsedTestResult(
                passed=passed,
                failed=0,
                errors=0,
                skipped=skipped,
                is_complete=True,
            )

        # We know total but not outcome — treat as parseable with exit_code hint
        if exit_code == 0:
            return ParsedTestResult(
                passed=max(0, total - skipped),
                failed=0,
                errors=0,
                skipped=skipped,
                is_complete=True,
            )
        return ParsedTestResult(is_complete=False)

    def _parse_npm(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse Jest (default npm test) or Mocha output."""
        # Jest style
        m = _JEST_SUMMARY_RE.search(text)
        if m:
            total = int(m.group("total") or 0)
            failed = int(m.group("failed") or 0)
            skipped = int(m.group("skipped") or 0)
            passed = int(m.group("passed") or 0)
            if passed == 0 and total > 0:
                passed = max(0, total - failed - skipped)
            return ParsedTestResult(
                passed=passed,
                failed=failed,
                errors=0,
                skipped=skipped,
                is_complete=True,
            )

        # Mocha style
        m_pass = _MOCHA_PASS_RE.search(text)
        m_fail = _MOCHA_FAIL_RE.search(text)
        if m_pass or m_fail:
            return ParsedTestResult(
                passed=int(m_pass.group("passed")) if m_pass else 0,
                failed=int(m_fail.group("failed")) if m_fail else 0,
                is_complete=True,
            )

        return ParsedTestResult(is_complete=False)

    def _parse_maven(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse Maven Surefire test output."""
        # Accumulate across multiple modules
        total_passed = 0
        total_failed = 0
        total_errors = 0
        total_skipped = 0
        found = False

        for m in _MAVEN_SUMMARY_RE.finditer(text):
            found = True
            run = int(m.group("total") or 0)
            failures = int(m.group("failures") or 0)
            errors = int(m.group("errors") or 0)
            skipped = int(m.group("skipped") or 0)
            passed = max(0, run - failures - errors - skipped)
            total_passed += passed
            total_failed += failures
            total_errors += errors
            total_skipped += skipped

        if found:
            return ParsedTestResult(
                passed=total_passed,
                failed=total_failed,
                errors=total_errors,
                skipped=total_skipped,
                is_complete=True,
            )
        return ParsedTestResult(is_complete=False)

    def _parse_gradle(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse Gradle test output."""
        # Try Maven-style results lines first (Gradle emits these for sub-tests)
        total_passed = 0
        total_failed = 0
        total_errors = 0
        total_skipped = 0
        found = False

        for m in _GRADLE_RESULTS_RE.finditer(text):
            found = True
            run = int(m.group("total") or 0)
            failures = int(m.group("failures") or 0)
            errors = int(m.group("errors") or 0)
            skipped = int(m.group("skipped") or 0)
            passed = max(0, run - failures - errors - skipped)
            total_passed += passed
            total_failed += failures
            total_errors += errors
            total_skipped += skipped

        if found:
            return ParsedTestResult(
                passed=total_passed,
                failed=total_failed,
                errors=total_errors,
                skipped=total_skipped,
                is_complete=True,
            )

        # Try Gradle summary line: "5 tests completed, 2 failed"
        m = _GRADLE_SUMMARY_RE.search(text)
        if m:
            total = int(m.group("total") or 0)
            failed = int(m.group("failed") or 0) if m.group("failed") else 0
            passed = max(0, total - failed)
            return ParsedTestResult(
                passed=passed,
                failed=failed,
                errors=0,
                skipped=0,
                is_complete=True,
            )

        return ParsedTestResult(is_complete=False)

