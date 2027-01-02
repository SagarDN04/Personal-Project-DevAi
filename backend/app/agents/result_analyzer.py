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

# Jest: line-anchored "Tests:       5 passed, 2 failed, 1 skipped, 8 total" (never matches "Test Suites:")
_JEST_TESTS_LINE_RE = re.compile(r"^\s*Tests:\s+(?P<body>.+)$", re.MULTILINE | re.IGNORECASE)
_JEST_SUMMARY_RE = re.compile(
    r"^\s*Tests:\s+"
    r"(?:(?P<failed>\d+)\s+failed,\s*)?"
    r"(?:(?P<skipped>\d+)\s+skipped,\s*)?"
    r"(?:(?P<passed>\d+)\s+passed,\s*)?"
    r"(?P<total>\d+)\s+total",
    re.MULTILINE | re.IGNORECASE,
)
# Vitest: line-anchored "Tests  1 failed | 1 passed | 1 skipped (3)" (never matches "Test Files")
_VITEST_TESTS_LINE_RE = re.compile(
    r"^\s*Tests\s+(?P<body>.+?)\s*(?:\((?P<total>\d+)\))?\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_VITEST_ERRORS_LINE_RE = re.compile(
    r"^\s*Errors\s+(?P<errors>\d+)\s+errors?\b",
    re.MULTILINE | re.IGNORECASE,
)
_COUNT_TOKEN_RE = re.compile(r"(?P<count>\d+)\s+(?P<label>passed|failed|skipped|pending|todo|errors?)\b", re.IGNORECASE)

# Also handle "X passing" / "X failing" (Mocha style)
_MOCHA_PASS_RE = re.compile(r"(?P<passed>\d+)\s+passing", re.IGNORECASE)
_MOCHA_FAIL_RE = re.compile(r"(?P<failed>\d+)\s+failing", re.IGNORECASE)

# Node built-in test runner TAP summary: "# tests 2", "# pass 2", "# fail 0", "# skipped 0"
_NODE_TAP_TESTS_RE = re.compile(r"^#\s+tests\s+(?P<total>\d+)", re.MULTILINE)
_NODE_TAP_PASS_RE = re.compile(r"^#\s+pass\s+(?P<passed>\d+)", re.MULTILINE)
_NODE_TAP_FAIL_RE = re.compile(r"^#\s+fail\s+(?P<failed>\d+)", re.MULTILINE)
_NODE_TAP_SKIP_RE = re.compile(r"^#\s+skipped\s+(?P<skipped>\d+)", re.MULTILINE)

# Maven: per-class or generic "Tests run: 5, Failures: 2, Errors: 1, Skipped: 0"
_MAVEN_SUMMARY_RE = re.compile(
    r"Tests\s+run:\s*(?P<total>\d+),\s*"
    r"Failures:\s*(?P<failures>\d+),\s*"
    r"Errors:\s*(?P<errors>\d+),\s*"
    r"Skipped:\s*(?P<skipped>\d+)",
    re.IGNORECASE,
)
# Maven Surefire module aggregate summary line (excludes per-class ", Time elapsed: ... -- in Class")
_MAVEN_AGGREGATE_SUMMARY_RE = re.compile(
    r"^\s*(?:\[(?:INFO|ERROR|WARNING)\]\s*)?"
    r"(?:Results\s*:\s*)?"
    r"Tests\s+run:\s*(?P<total>\d+),\s*"
    r"Failures:\s*(?P<failures>\d+),\s*"
    r"Errors:\s*(?P<errors>\d+),\s*"
    r"Skipped:\s*(?P<skipped>\d+)\s*$",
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
            TestFramework.DJANGO: self._parse_unittest,
            TestFramework.UNITTEST: self._parse_unittest,
            TestFramework.NPM_TEST: self._parse_npm,
            TestFramework.JEST: self._parse_jest,
            TestFramework.VITEST: self._parse_vitest,
            TestFramework.MAVEN: self._parse_maven,
            TestFramework.GRADLE: self._parse_gradle,
            TestFramework.GO_TEST: self._parse_go,
            TestFramework.DOTNET_TEST: self._parse_dotnet,
            TestFramework.PHPUNIT: self._parse_phpunit,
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
        """Parse pytest short test summary output regardless of token ordering."""
        summary_line = ""
        for line in reversed(text.splitlines()):
            if re.search(r"\b\d+\s+(?:passed|failed|error(?:s)?|skipped)\b", line, re.IGNORECASE):
                summary_line = line
                break

        if summary_line:
            passed_m = re.search(r"\b(?P<n>\d+)\s+passed\b", summary_line, re.IGNORECASE)
            failed_m = re.search(r"\b(?P<n>\d+)\s+failed\b", summary_line, re.IGNORECASE)
            errors_m = re.search(r"\b(?P<n>\d+)\s+error(?:s)?\b", summary_line, re.IGNORECASE)
            skipped_m = re.search(r"\b(?P<n>\d+)\s+skipped\b", summary_line, re.IGNORECASE)
            return ParsedTestResult(
                passed=int(passed_m.group("n")) if passed_m else 0,
                failed=int(failed_m.group("n")) if failed_m else 0,
                errors=int(errors_m.group("n")) if errors_m else 0,
                skipped=int(skipped_m.group("n")) if skipped_m else 0,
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

    @staticmethod
    def _extract_test_line_counts(body: str) -> Optional[tuple[int, int, int, int]]:
        """Extract (passed, failed, skipped, errors) tokens from a Tests summary body."""
        passed = 0
        failed = 0
        skipped = 0
        errors = 0
        matched = False
        for tok in _COUNT_TOKEN_RE.finditer(body):
            matched = True
            count = int(tok.group("count"))
            label = tok.group("label").lower()
            if label == "passed":
                passed += count
            elif label == "failed":
                failed += count
            elif label in ("skipped", "pending", "todo"):
                skipped += count
            elif label in ("error", "errors"):
                errors += count
        return (passed, failed, skipped, errors) if matched else None

    def _parse_jest(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse Jest output deterministically from the authoritative final Tests: summary line.

        Ignores 'Test Suites:' counts and avoids double-counting duplicate summaries.
        """
        matches = list(_JEST_TESTS_LINE_RE.finditer(text))
        if not matches:
            return ParsedTestResult(is_complete=False)

        # Use the last authoritative Jest 'Tests:' summary line (never sum duplicates)
        body = matches[-1].group("body")
        counts = self._extract_test_line_counts(body)
        total_match = re.search(r"(?P<total>\d+)\s+total\b", body, re.IGNORECASE)

        if counts is None and total_match is None:
            return ParsedTestResult(is_complete=False)

        passed, failed, skipped, errors = counts or (0, 0, 0, 0)
        if total_match is not None:
            total = int(total_match.group("total"))
            if passed == 0 and total > (failed + skipped + errors):
                passed = max(0, total - failed - skipped - errors)

        return ParsedTestResult(
            passed=passed,
            failed=failed,
            errors=errors,
            skipped=skipped,
            is_complete=True,
        )

    def _parse_vitest(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse Vitest output deterministically from the authoritative final Tests summary line.

        Ignores 'Test Files' counts and avoids double-counting duplicate summaries.
        """
        matches = list(_VITEST_TESTS_LINE_RE.finditer(text))
        err_matches = list(_VITEST_ERRORS_LINE_RE.finditer(text))
        unhandled_errors = int(err_matches[-1].group("errors")) if err_matches else 0

        if not matches:
            if unhandled_errors > 0:
                return ParsedTestResult(errors=unhandled_errors, is_complete=True)
            return ParsedTestResult(is_complete=False)

        # Evaluate last valid Tests line (never double-counting duplicate/repeated summaries)
        last = matches[-1]
        body = last.group("body").strip()
        if body.lower() == "no tests":
            return ParsedTestResult(
                passed=0, failed=0, errors=unhandled_errors, skipped=0, is_complete=True
            )

        counts = self._extract_test_line_counts(body)
        if counts is None:
            if unhandled_errors > 0:
                return ParsedTestResult(errors=unhandled_errors, is_complete=True)
            return ParsedTestResult(is_complete=False)

        passed, failed, skipped, line_errors = counts
        return ParsedTestResult(
            passed=passed,
            failed=failed,
            errors=line_errors + unhandled_errors,
            skipped=skipped,
            is_complete=True,
        )

    def _parse_npm(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse Native Node.js TAP output (with Jest/Vitest/Mocha compatibility)."""
        # Node built-in runner (node --test) TAP summary — take last summary block to avoid double-counting
        tap_totals = list(_NODE_TAP_TESTS_RE.finditer(text))
        if tap_totals:
            tap_passes = list(_NODE_TAP_PASS_RE.finditer(text))
            tap_fails = list(_NODE_TAP_FAIL_RE.finditer(text))
            tap_skips = list(_NODE_TAP_SKIP_RE.finditer(text))
            return ParsedTestResult(
                passed=int(tap_passes[-1].group("passed")) if tap_passes else 0,
                failed=int(tap_fails[-1].group("failed")) if tap_fails else 0,
                skipped=int(tap_skips[-1].group("skipped")) if tap_skips else 0,
                is_complete=True,
            )

        jest_res = self._parse_jest(text, exit_code)
        if jest_res.is_complete:
            return jest_res

        vitest_res = self._parse_vitest(text, exit_code)
        if vitest_res.is_complete:
            return vitest_res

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
        """Parse Maven Surefire test output without double-counting class vs aggregate lines."""
        committed_counts = [0, 0, 0, 0]  # passed, failed, errors, skipped
        pending_class_counts = [0, 0, 0, 0]
        found = False

        for line in text.splitlines():
            agg = _MAVEN_AGGREGATE_SUMMARY_RE.match(line)
            if agg:
                found = True
                run = int(agg.group("total") or 0)
                failures = int(agg.group("failures") or 0)
                errors = int(agg.group("errors") or 0)
                skipped = int(agg.group("skipped") or 0)
                passed = max(0, run - failures - errors - skipped)
                committed_counts[0] += passed
                committed_counts[1] += failures
                committed_counts[2] += errors
                committed_counts[3] += skipped
                # Aggregate Results summary supersedes preceding per-class lines in this module
                pending_class_counts = [0, 0, 0, 0]
                continue

            cls_match = _MAVEN_SUMMARY_RE.search(line)
            if cls_match:
                found = True
                run = int(cls_match.group("total") or 0)
                failures = int(cls_match.group("failures") or 0)
                errors = int(cls_match.group("errors") or 0)
                skipped = int(cls_match.group("skipped") or 0)
                passed = max(0, run - failures - errors - skipped)
                pending_class_counts[0] += passed
                pending_class_counts[1] += failures
                pending_class_counts[2] += errors
                pending_class_counts[3] += skipped

        if found:
            return ParsedTestResult(
                passed=committed_counts[0] + pending_class_counts[0],
                failed=committed_counts[1] + pending_class_counts[1],
                errors=committed_counts[2] + pending_class_counts[2],
                skipped=committed_counts[3] + pending_class_counts[3],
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

    def _parse_go(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse `go test -v ./...` output."""
        passed = len(re.findall(r"^---\s+PASS:", text, re.MULTILINE))
        failed = len(re.findall(r"^---\s+FAIL:", text, re.MULTILINE))
        skipped = len(re.findall(r"^---\s+SKIP:", text, re.MULTILINE))
        if passed + failed + skipped > 0:
            return ParsedTestResult(passed=passed, failed=failed, errors=0, skipped=skipped, is_complete=True)
        ok_pkgs = len(re.findall(r"^ok\s+\S+", text, re.MULTILINE))
        fail_pkgs = len(re.findall(r"^FAIL\s+\S+", text, re.MULTILINE))
        if ok_pkgs + fail_pkgs > 0:
            return ParsedTestResult(passed=ok_pkgs, failed=fail_pkgs, errors=0, skipped=0, is_complete=True)
        return ParsedTestResult(is_complete=False)

    def _parse_dotnet(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse `dotnet test` summary output."""
        m = re.search(
            r"(?:Failed|Passed)!.*?\bFailed:\s*(?P<failed>\d+),\s*Passed:\s*(?P<passed>\d+),\s*Skipped:\s*(?P<skipped>\d+)",
            text,
            re.IGNORECASE,
        )
        if m:
            return ParsedTestResult(
                passed=int(m.group("passed")),
                failed=int(m.group("failed")),
                errors=0,
                skipped=int(m.group("skipped")),
                is_complete=True,
            )
        return ParsedTestResult(is_complete=False)

    def _parse_phpunit(self, text: str, exit_code: int) -> ParsedTestResult:
        """Parse PHPUnit / Artisan test output."""
        m = re.search(
            r"OK\s*\((?P<passed>\d+)\s+tests?",
            text,
            re.IGNORECASE,
        )
        if m:
            return ParsedTestResult(passed=int(m.group("passed")), is_complete=True)
        m_fail = re.search(
            r"Tests:\s*(?P<total>\d+),\s*Assertions:\s*\d+(?:,\s*Errors:\s*(?P<errors>\d+))?(?:,\s*Failures:\s*(?P<failed>\d+))?(?:,\s*Skipped:\s*(?P<skipped>\d+))?",
            text,
            re.IGNORECASE,
        )
        if m_fail:
            total = int(m_fail.group("total"))
            errors = int(m_fail.group("errors") or 0)
            failed = int(m_fail.group("failed") or 0)
            skipped = int(m_fail.group("skipped") or 0)
            passed = max(0, total - errors - failed - skipped)
            return ParsedTestResult(passed=passed, failed=failed, errors=errors, skipped=skipped, is_complete=True)
        return ParsedTestResult(is_complete=False)

