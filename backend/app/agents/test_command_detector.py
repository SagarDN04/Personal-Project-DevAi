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

import json
import logging
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from app.agents.path_safety import is_symlink_or_reparse_point
from app.schemas.validation_schema import TestFramework

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Allowlisted commands — the ONLY commands DevPilot will execute inside Docker.
# No entry may be derived from repository or user data.
# ---------------------------------------------------------------------------

ALLOWED_COMMANDS: dict[TestFramework, List[str]] = {
    TestFramework.PYTEST: ["pytest", "--tb=short", "-v", "--no-header"],
    TestFramework.UNITTEST: ["python", "-m", "unittest", "discover", "-v"],
    TestFramework.NPM_TEST: ["node", "--test"],
    TestFramework.JEST: ["jest", "--ci", "--runInBand", "--no-cache", "--watchman=false"],
    TestFramework.VITEST: [
        "vitest",
        "run",
        "--no-cache",
        "--api.host=127.0.0.1",
        "--pool=forks",
        "--poolOptions.forks.singleFork",
        "--no-file-parallelism",
    ],
    TestFramework.MAVEN: ["mvn", "test", "-B"],
    TestFramework.GRADLE: ["gradle", "test", "--no-daemon", "--console=plain", "--project-cache-dir", "/tmp/.gradle-project"],
}

# Verified linux/amd64 official base image SHA-256 digests
FRAMEWORK_BASE_DIGESTS: dict[TestFramework, str] = {
    TestFramework.PYTEST: "python:3.11.9-slim@sha256:8fb099199b9f2d70342674bd9dbccd3ed03a258f26bbd1d556822c6dfc60c317",
    TestFramework.UNITTEST: "python:3.11.9-slim@sha256:8fb099199b9f2d70342674bd9dbccd3ed03a258f26bbd1d556822c6dfc60c317",
    TestFramework.NPM_TEST: "node:20.15.0-slim@sha256:b5e567dc37677a1485cec21e2f0c0df517c7afe40c1ebc28248c41520c77b3d0",
    TestFramework.JEST: "node:20.15.0-slim@sha256:b5e567dc37677a1485cec21e2f0c0df517c7afe40c1ebc28248c41520c77b3d0",
    TestFramework.VITEST: "node:20.15.0-slim@sha256:b5e567dc37677a1485cec21e2f0c0df517c7afe40c1ebc28248c41520c77b3d0",
    TestFramework.MAVEN: "maven:3.9.8-eclipse-temurin-21-alpine@sha256:1a31b9e369cdd05d6a788858abd54e9cee3cd26863ca987e4d65d8262f43cc1d",
    TestFramework.GRADLE: "gradle:8.8-jdk21-alpine@sha256:77c9c2b3386870f175c0350b19607d488f7578d0c5efdc20d37b0f5fd1376691",
}

# Docker image to use for each framework:
# Dedicated hardened offline DevPilot runners use devpilot/* (built from pinned @sha256 bases).
FRAMEWORK_IMAGES: dict[TestFramework, str] = {
    TestFramework.PYTEST: "devpilot/python-test-runner:3.11.9",
    TestFramework.UNITTEST: "devpilot/python-test-runner:3.11.9",
    TestFramework.NPM_TEST: "devpilot/node-test-runner:20.15.0",
    TestFramework.JEST: "devpilot/node-test-runner:20.15.0",
    TestFramework.VITEST: "devpilot/node-test-runner:20.15.0",
    TestFramework.MAVEN: "devpilot/maven-test-runner:3.9.8",
    TestFramework.GRADLE: "devpilot/gradle-test-runner:8.8",
    TestFramework.UNKNOWN: "",
}

_JEST_CONFIG_NAMES: Tuple[str, ...] = (
    "jest.config.js",
    "jest.config.ts",
    "jest.config.mjs",
    "jest.config.cjs",
    "jest.config.json",
)
_VITEST_CONFIG_NAMES: Tuple[str, ...] = (
    "vitest.config.ts",
    "vitest.config.js",
    "vitest.config.mts",
    "vitest.config.mjs",
    "vitest.config.cts",
    "vitest.config.cjs",
)
_VITE_CONFIG_NAMES: Tuple[str, ...] = (
    "vite.config.ts",
    "vite.config.js",
    "vite.config.mts",
    "vite.config.mjs",
)
_NODE_TEST_IMPORT_RE = re.compile(r"""['"]node:test['"]""")
_SCRIPT_VITEST_RE = re.compile(r"\bvitest\b", re.IGNORECASE)
_SCRIPT_JEST_RE = re.compile(r"\bjest\b", re.IGNORECASE)
_SCRIPT_NODE_TEST_RE = re.compile(r"\bnode\b[^;&|\n]*--test\b", re.IGNORECASE)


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

        # --- JS/TS: Vitest, Jest, or Native Node.js (deterministic precedence, no npm script shell execution) ---
        js_fw = self._detect_js_framework(workspace_path)
        if js_fw is not None:
            logger.info("Detected framework: %s.", js_fw.value)
            return js_fw, list(ALLOWED_COMMANDS[js_fw])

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

    def _safe_read_workspace_file(self, workspace: Path, rel_name: str, max_bytes: int = 131_072) -> Optional[str]:
        """Safely read a regular non-symlink file inside workspace."""
        ws_resolved = workspace.resolve()
        candidate = workspace / rel_name
        if is_symlink_or_reparse_point(workspace) or is_symlink_or_reparse_point(candidate):
            return None
        try:
            resolved = candidate.resolve()
            resolved.relative_to(ws_resolved)
        except (OSError, ValueError):
            return None
        if not resolved.is_file():
            return None
        try:
            with resolved.open("rb") as f:
                return f.read(max_bytes).decode("utf-8", errors="replace")
        except OSError:
            return None

    def _safe_has_file(self, workspace: Path, rel_name: str) -> bool:
        candidate = workspace / rel_name
        if is_symlink_or_reparse_point(candidate):
            return False
        try:
            candidate.resolve().relative_to(workspace.resolve())
        except (OSError, ValueError):
            return False
        return candidate.is_file()

    def _detect_js_framework(self, workspace: Path) -> Optional[TestFramework]:
        """Detect Vitest, Jest, or Native Node.js test runner deterministically.

        Precedence for ambiguous projects:
        1. Script-declared intent + config/dependency alignment.
        2. Dedicated config files (vitest.config.* vs jest.config.* / pkg.jest).
        3. Deterministic tie-breaker: VITEST > JEST > NPM_TEST (node --test).
        """
        has_vitest_config = any(self._safe_has_file(workspace, n) for n in _VITEST_CONFIG_NAMES)
        has_jest_config = any(self._safe_has_file(workspace, n) for n in _JEST_CONFIG_NAMES)

        if not has_vitest_config:
            for vite_cfg in _VITE_CONFIG_NAMES:
                cfg_text = self._safe_read_workspace_file(workspace, vite_cfg)
                if cfg_text and ("vitest" in cfg_text or re.search(r"\btest\s*:", cfg_text)):
                    has_vitest_config = True
                    break

        pkg_text = self._safe_read_workspace_file(workspace, "package.json")
        deps: Set[str] = set()
        script_test = ""
        has_pkg_jest_key = False
        has_any_test_script = False

        if pkg_text is not None:
            try:
                data = json.loads(pkg_text)
                if isinstance(data, dict):
                    for sec in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                        sec_val = data.get(sec)
                        if isinstance(sec_val, dict):
                            deps.update(str(k).lower() for k in sec_val.keys())
                    if isinstance(data.get("jest"), dict):
                        has_pkg_jest_key = True
                    scripts = data.get("scripts")
                    if isinstance(scripts, dict) and isinstance(scripts.get("test"), str):
                        script_test = scripts["test"].strip()
                        has_any_test_script = bool(script_test)
            except ValueError:
                pass

        has_vitest_dep = "vitest" in deps
        has_jest_dep = "jest" in deps or "ts-jest" in deps or "@jest/globals" in deps

        script_is_vitest = bool(_SCRIPT_VITEST_RE.search(script_test))
        script_is_jest = bool(_SCRIPT_JEST_RE.search(script_test))
        script_is_node_test = bool(_SCRIPT_NODE_TEST_RE.search(script_test))

        # Detect native node:test test files within bounded depth
        has_node_test_files = False
        for pattern in ("*.test.mjs", "*.test.cjs", "*.test.js", "*-test.mjs", "*-test.cjs"):
            for f in self._find_files(workspace, pattern, self._MAX_SEARCH_DEPTH):
                content = self._safe_read_workspace_file(
                    workspace, f.relative_to(workspace).as_posix(), max_bytes=4096
                )
                if content and _NODE_TEST_IMPORT_RE.search(content):
                    has_node_test_files = True
                    break
            if has_node_test_files:
                break

        vitest_detected = has_vitest_config or has_vitest_dep or script_is_vitest
        jest_detected = has_jest_config or has_pkg_jest_key or has_jest_dep or script_is_jest
        node_test_detected = script_is_node_test or has_node_test_files

        # If script explicitly chooses one runner and its dependency/config is compatible (or sole signal)
        if script_is_vitest and not (script_is_jest or script_is_node_test):
            return TestFramework.VITEST
        if script_is_jest and not (script_is_vitest or script_is_node_test):
            return TestFramework.JEST
        if script_is_node_test and not (vitest_detected or jest_detected):
            return TestFramework.NPM_TEST

        # Config files tie-break
        if has_vitest_config and not has_jest_config and not has_pkg_jest_key:
            return TestFramework.VITEST
        if (has_jest_config or has_pkg_jest_key) and not has_vitest_config:
            return TestFramework.JEST

        # Deterministic precedence: VITEST > JEST > NPM_TEST (node --test)
        if vitest_detected:
            return TestFramework.VITEST
        if jest_detected:
            return TestFramework.JEST
        if node_test_detected:
            return TestFramework.NPM_TEST

        # If package.json exists with an unsupported or unsafe scripts.test (e.g. "mocha" or "curl | sh"),
        # refuse to run npm or arbitrary scripts.
        if has_any_test_script:
            logger.warning(
                "Detected package.json scripts.test ('%s') without supported Vitest, Jest, or node:test runner; refusing shell script execution.",
                script_test[:80],
            )
        return None

    def _has_npm_test(self, workspace: Path) -> bool:
        """Legacy helper: return True if workspace resolves to native Node.js runner."""
        return self._detect_js_framework(workspace) == TestFramework.NPM_TEST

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

