"""Test Command Detector for DevPilot AI — Day 6.

Inspects an execution workspace to identify the test framework in use and
returns the corresponding pre-validated command from an internal allowlist.

Security guarantees:
- Commands are NEVER constructed from user-supplied or repository-supplied data.
- Every returned command is taken verbatim from ALLOWED_COMMANDS.
- No shell interpolation is performed; the returned list is passed directly to
  a Docker SDK exec / run call with shell=False semantics.
- If no recognised framework is found, (TestFramework.UNKNOWN, []) is returned
  and the caller must treat this as an INCOMPLETE result — not an error that
  falls back to arbitrary shell execution.
"""

import logging
from pathlib import Path
from typing import List, Optional, Tuple

from app.schemas.validation_schema import TestFramework

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Allowlisted commands — the ONLY commands DevPilot will execute inside Docker.
# No entry may be derived from repository or user data.
# ---------------------------------------------------------------------------

ALLOWED_COMMANDS: dict[TestFramework, List[str]] = {
    TestFramework.PYTEST: ["pytest", "--tb=short", "-v", "--no-header"],
    TestFramework.UNITTEST: ["python", "-m", "unittest", "discover", "-v"],
    TestFramework.NPM_TEST: ["npm", "test", "--", "--ci"],
    TestFramework.MAVEN: ["mvn", "test", "-B"],
    TestFramework.GRADLE: ["gradle", "test", "--console=plain"],
}

# Docker image to use for each framework (pinned immutable versions)
FRAMEWORK_IMAGES: dict[TestFramework, str] = {
    TestFramework.PYTEST: "python:3.11.9-slim",
    TestFramework.UNITTEST: "python:3.11.9-slim",
    TestFramework.NPM_TEST: "node:20.15.0-slim",
    TestFramework.MAVEN: "maven:3.9.8-eclipse-temurin-21-alpine",
    TestFramework.GRADLE: "gradle:8.8-jdk21-alpine",
    TestFramework.UNKNOWN: "",
}


class TestCommandDetector:
    """Detects the test framework used in an execution workspace.

    Detection priority (first match wins):
    1. pytest — if pytest.ini, pyproject.toml (with [tool.pytest.ini_options]),
       setup.cfg (with [tool:pytest]), or conftest.py is present.
    2. unittest — fallback if any test*.py files exist under the workspace.
    3. npm test — if package.json with a "test" script key exists.
    4. Maven — if pom.xml exists.
    5. Gradle — if build.gradle or build.gradle.kts exists.
    6. UNKNOWN — none of the above match.
    """

    # Maximum directory depth to search for config files (avoid deep traversal
    # of large repos that could cause performance issues).
    _MAX_SEARCH_DEPTH: int = 5

    def detect(self, workspace_path: Path) -> Tuple[TestFramework, List[str]]:
        """Inspect *workspace_path* and return (framework, command).

        Args:
            workspace_path: Absolute path to the execution workspace directory.

        Returns:
            A tuple of (TestFramework, List[str]) where the list is the exact
            allowlisted command to pass to the Docker sandbox, or an empty list
            when TestFramework.UNKNOWN is returned.
        """
        if not workspace_path.is_dir():
            logger.warning(
                "TestCommandDetector: workspace '%s' is not a directory.", workspace_path
            )
            return TestFramework.UNKNOWN, []

        logger.debug("Detecting test framework in '%s'.", workspace_path)

        # --- Python: pytest (highest priority among Python frameworks) ---
        if self._has_pytest_config(workspace_path):
            logger.info("Detected framework: pytest (config file found).")
            return TestFramework.PYTEST, list(ALLOWED_COMMANDS[TestFramework.PYTEST])

        # --- JS/TS: npm test ---
        if self._has_npm_test(workspace_path):
            logger.info("Detected framework: npm test (package.json with test script).")
            return TestFramework.NPM_TEST, list(ALLOWED_COMMANDS[TestFramework.NPM_TEST])

        # --- Java: Maven ---
        if (workspace_path / "pom.xml").is_file():
            logger.info("Detected framework: Maven (pom.xml found).")
            return TestFramework.MAVEN, list(ALLOWED_COMMANDS[TestFramework.MAVEN])

        # --- Java: Gradle ---
        if (workspace_path / "build.gradle").is_file() or (
            workspace_path / "build.gradle.kts"
        ).is_file():
            logger.info("Detected framework: Gradle (build.gradle found).")
            return TestFramework.GRADLE, list(ALLOWED_COMMANDS[TestFramework.GRADLE])

        # --- Python: unittest (fallback — test*.py files present) ---
        if self._has_python_test_files(workspace_path):
            logger.info("Detected framework: unittest (test*.py files found).")
            return TestFramework.UNITTEST, list(ALLOWED_COMMANDS[TestFramework.UNITTEST])

        logger.info("No recognised test framework found in '%s'.", workspace_path)
        return TestFramework.UNKNOWN, []

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _has_pytest_config(self, workspace: Path) -> bool:
        """Return True if any pytest configuration indicator exists."""
        # Direct config files at workspace root
        if (workspace / "pytest.ini").is_file():
            return True
        if (workspace / "conftest.py").is_file():
            return True

        # pyproject.toml with [tool.pytest.ini_options]
        pyproject = workspace / "pyproject.toml"
        if pyproject.is_file():
            try:
                content = pyproject.read_text(encoding="utf-8", errors="replace")
                if "[tool.pytest.ini_options]" in content:
                    return True
            except OSError:
                pass

        # setup.cfg with [tool:pytest]
        setup_cfg = workspace / "setup.cfg"
        if setup_cfg.is_file():
            try:
                content = setup_cfg.read_text(encoding="utf-8", errors="replace")
                if "[tool:pytest]" in content:
                    return True
            except OSError:
                pass

        # conftest.py anywhere within the depth limit
        for conftest in self._find_files(workspace, "conftest.py", self._MAX_SEARCH_DEPTH):
            if conftest.is_file():
                return True

        return False

    def _has_npm_test(self, workspace: Path) -> bool:
        """Return True if package.json at workspace root declares a 'test' script."""
        pkg_json = workspace / "package.json"
        if not pkg_json.is_file():
            return False
        try:
            import json
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
            scripts = data.get("scripts", {})
            return isinstance(scripts, dict) and "test" in scripts
        except (OSError, ValueError):
            return False

    def _has_python_test_files(self, workspace: Path) -> bool:
        """Return True if any test*.py file exists within the depth limit."""
        for _ in self._find_files(workspace, "test*.py", self._MAX_SEARCH_DEPTH):
            return True
        return False

    @staticmethod
    def _find_files(root: Path, pattern: str, max_depth: int):
        """Yield files matching *pattern* up to *max_depth* subdirectory levels."""
        try:
            for item in root.rglob(pattern):
                # Count depth relative to root
                try:
                    relative_parts = item.relative_to(root).parts
                    if len(relative_parts) <= max_depth and item.is_file():
                        yield item
                except ValueError:
                    continue
        except OSError:
            return

